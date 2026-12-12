"""Bounded, independent live context sources. Never modify capture/analysis blocks."""
from __future__ import annotations
import csv
import hashlib
import json
import math
import re
import shutil
import subprocess as sp
import threading
import uuid
from pathlib import Path

LOCK = threading.Lock()
BLOCK = re.compile(r'local_live_([0-9a-f]{32})_(\d{5,})\Z')
ALIAS = re.compile(r'local_ctx_([0-9a-f]{32})\Z')


def probe(path, ffprobe):
    p = sp.run([ffprobe(), '-v','error','-show_entries','format=duration:stream=codec_type,width,height,avg_frame_rate','-of','json',str(path)],capture_output=True,text=True,timeout=30)
    if p.returncode: raise ValueError('Aufnahme noch nicht lesbar.')
    d=json.loads(p.stdout); duration=float(d['format']['duration'])
    if not math.isfinite(duration) or duration<=0: raise ValueError('Aufnahme noch nicht lesbar.')
    v=next(s for s in d['streams'] if s['codec_type']=='video')
    return duration,v,any(s['codec_type']=='audio' for s in d['streams'])


def read_manifest(root, token):
    if not re.fullmatch(r'[0-9a-f]{32}',token): raise ValueError('Ungültiger Kontext.')
    return json.loads((root/'live-context'/(token+'.json')).read_text(encoding='utf-8'))


def origin(root, vid):
    m=BLOCK.fullmatch(vid)
    if m:
        return m[1],int(m[2]),None
    m=ALIAS.fullmatch(vid)
    if m:
        meta=read_manifest(root,m[1]);return meta['session'],None,float(meta['global_start'])
    return None


def block_rows(folder):
    """CSV contains only finalized mux segments, including a short stopped tail."""
    out={}
    try:
        for r in csv.reader((folder/'blocks.csv').read_text(encoding='utf-8').splitlines()):
            try:
                m=re.fullmatch(r'part-(\d{5,})\.ts',r[0]);a,b=map(float,r[1:3])
                if m and math.isfinite(a) and math.isfinite(b) and b>a>=0:
                    out[int(m[1])]=(a,b,r[0])
            except (ValueError,IndexError): continue
    except (OSError,csv.Error): pass
    return out


def selection_timeline(root, row, ffprobe=None):
    """Source clock and available blocks, without generating a joined preview."""
    located = origin(root, row["video_id"])
    if located is None:
        return None
    sid, index, base = located
    folder = root / "live-recordings" / sid
    rows = block_rows(folder)
    if index is not None:
        if index not in rows:
            raise ValueError("Aufnahmeblock nicht mehr verfügbar.")
        base = rows[index][0]
    if ffprobe is not None and rows:
        last = max(rows)
        pending = folder / f"part-{last+1:05d}.ts"
        if pending.is_file() and root.resolve() in pending.resolve().parents:
            try:
                available = math.floor(probe(pending,ffprobe)[0] - 2)
                if available > 0:
                    a = rows[last][1]
                    rows[last+1] = (a, a + available, pending.name)
            except (OSError,ValueError,KeyError,StopIteration,sp.SubprocessError):
                pass
    blocks = {}
    for number, (a, b, name) in sorted(rows.items()):
        mp4 = root / "downloads" / f"local_live_{sid}_{number:05d}.mp4"
        path = mp4 if mp4.is_file() else folder / name
        if path.is_file() and root.resolve() in path.resolve().parents:
            blocks[number] = (a, b, path)
    if not blocks:
        raise ValueError("Die Originalaufnahme ist nicht verfügbar.")
    return base + float(row["start_s"]), base + float(row["end_s"]), blocks


def preview_block(root, path, ffmpeg, duration):
    """Browsers need an MP4 container for the original MPEG-TS blocks."""
    if path.suffix.casefold() == ".mp4":
        return path
    stat = path.stat()
    key = hashlib.sha256(f"{path}:{stat.st_size}:{stat.st_mtime_ns}:{duration:.3f}".encode()).hexdigest()[:32]
    cache = root / "live-context" / "previews"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{key}.mp4"
    with LOCK:
        if target.is_file():
            return target
        temp = cache / f"{key}.part.mp4"
        cmd = [ffmpeg(), "-v", "error", "-y", "-i", str(path), "-t", f"{duration:.3f}",
               "-map", "0:v:0", "-map", "0:a:0?",
               "-c", "copy", "-movflags", "+faststart", str(temp)]
        try:
            sp.run(cmd, check=True, capture_output=True, timeout=180)
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    return target


def local_time(meta, value):
    """Move a recording-clock selection onto a stitched preview's clock."""
    for piece in meta["pieces"]:
        a, b = piece["global_start"], piece["global_end"]
        if a - .06 <= value <= b + .06:
            return piece["offset"] + min(max(value - a, 0), b - a)
    raise ValueError("Der gewählte Bereich ist in der Originalaufnahme nicht mehr verfügbar.")


def plan(root,row,before,after,ffprobe):
    vid=row['video_id']; o=origin(root,vid)
    if not o:return None
    sid,index,base=o; folder=root/'live-recordings'/sid
    rows=block_rows(folder)
    if index is not None:
        if index not in rows: raise ValueError('Aufnahmeblock nicht mehr verfügbar.')
        base=rows[index][0]
    a=base+float(row['start_s']);b=base+float(row['end_s'])
    want_a=max(0,a-before);want_b=b+after
    # The next file may still be recording. Inspect only the next contiguous
    # file, not arbitrary future or different recording sessions.
    candidates=dict(rows)
    if rows:
        last=max(rows); pending=folder/f'part-{last+1:05d}.ts'
        if pending.is_file() and rows[last][1]<want_b:
            try:
                dur,_,_=probe(pending,ffprobe)
                dur=math.floor(dur-2) # avoid unreadable packets at growing EOF
                if dur>0:candidates[last+1]=(rows[last][1],rows[last][1]+dur,pending.name)
            except (OSError,ValueError,KeyError,StopIteration,sp.SubprocessError):pass
    pieces=[]
    for i,(start,end,name) in sorted(candidates.items()):
        lo=max(want_a,start);hi=min(want_b,end)
        if hi-lo<.04:continue
        block_id=f'local_live_{sid}_{i:05d}'
        source=root/'downloads'/f'{block_id}.mp4'
        if not source.is_file(): source=folder/name
        if not source.is_file():continue
        try: dur,v,audio=probe(source,ffprobe)
        except (OSError,ValueError,KeyError,StopIteration,sp.SubprocessError):continue
        hi=min(hi,start+dur)
        if hi-lo<.04:continue
        pieces.append(dict(index=i,video_id=block_id,path=str(source),start=lo-start,end=hi-start,global_start=lo,global_end=hi,video=v,audio=audio))
    # Never silently bridge a missing/deleted block or time discontinuity.
    groups=[]
    for p in pieces:
        if groups and p['index']==groups[-1][-1]['index']+1 and abs(p['global_start']-groups[-1][-1]['global_end'])<=.15:
            groups[-1].append(p)
        else:groups.append([p])
    chosen=next((g for g in groups if g[0]['global_start']<=a+.08 and g[-1]['global_end']>=b-.08),None)
    if not chosen:raise ValueError('Originalbereich fehlt oder Aufnahme hat eine Lücke.')
    start=chosen[0]['global_start']; elapsed=0.; clip_start=None;clip_end=None
    for p in chosen:
        p['offset']=elapsed
        if p['global_start']-.08<=a<=p['global_end']+.08:clip_start=elapsed+max(0,a-p['global_start'])
        if p['global_start']-.08<=b<=p['global_end']+.08:clip_end=elapsed+max(0,b-p['global_start'])
        elapsed+=p['end']-p['start']
    if clip_start is None or clip_end is None:raise ValueError('Originalbereich nicht verfügbar.')
    return dict(session=sid,original_video=vid,original_clip=int(row['id']),global_start=start,global_end=chosen[-1]['global_end'],start=clip_start,end=clip_end,duration=elapsed,pieces=chosen,live=True)


def build(root,row,before,after,ffmpeg,ffprobe):
    meta=plan(root,row,before,after,ffprobe)
    if meta is None:return None
    # Cache only identical source ranges. A growing next block gives a new key
    # once more context becomes available; a rendered clip's source is immutable.
    key=hashlib.sha256(json.dumps([meta['session'],meta['original_clip'],[(p['index'],round(p['start'],3),round(p['end'],3)) for p in meta['pieces']]]).encode()).hexdigest()[:32]
    folder=root/'live-context';folder.mkdir(exist_ok=True,parents=True)
    dest=folder/(key+'.mp4');manifest=folder/(key+'.json')
    with LOCK:
        if dest.is_file() and manifest.is_file(): return {**read_manifest(root,key),'token':key}
        tmp=folder/(key+'.'+uuid.uuid4().hex+'.mp4')
        pieces=meta['pieces'];v=pieces[0]['video'];w=int(v['width'])//2*2;h=int(v['height'])//2*2
        try:
            n,d=map(float,v['avg_frame_rate'].split('/'));fps=max(1,min(60,n/d))
        except (KeyError,ValueError,ZeroDivisionError):fps=30
        cmd=[ffmpeg(),'-y','-v','error'];filters=[];inputs=[]
        for i,p in enumerate(pieces):
            dur=p['end']-p['start'];cmd+=['-ss',f"{p['start']:.6f}",'-t',f'{dur:.6f}','-i',p['path']]
            filters.append(f'[{i}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.6f},format=yuv420p,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=0.15,trim=duration={dur:.6f}[v{i}]')
            aud=f'[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,apad' if p['audio'] else 'anullsrc=r=48000:cl=stereo'
            filters.append(f'{aud},atrim=duration={dur:.6f}[a{i}]');inputs.append(f'[v{i}][a{i}]')
        filters.append(''.join(inputs)+f'concat=n={len(pieces)}:v=1:a=1[v][a]')
        cmd+=['-filter_complex_threads','2','-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-c:v','libx264','-preset','ultrafast','-crf','20','-threads','4','-c:a','aac','-b:a','160k','-movflags','+faststart',str(tmp)]
        try:
            res=sp.run(cmd,capture_output=True,text=True,timeout=900)
            if res.returncode:raise ValueError('Kontext konnte nicht zusammengesetzt werden: '+res.stderr[-500:])
            actual,_,_=probe(tmp,ffprobe)
            if actual<meta['end']-.1 or abs(actual-meta['duration'])>.5:raise ValueError('Aufnahmegrenze konnte nicht exakt zusammengesetzt werden.')
            meta['duration']=actual;tmp.replace(dest)
            from server.localshorts_addons import atomic
            atomic(manifest,meta)
        finally:tmp.unlink(missing_ok=True)
    return {**meta,'token':key}


def persist(root,token,clip):
    meta=read_manifest(root,token)
    if meta['original_clip']!=clip['id'] or meta['original_video']!=clip['video_id']:
        raise ValueError('Kontext gehört nicht zum aktuellen Clip.')
    vid='local_ctx_'+token;source=root/'live-context'/(token+'.mp4');dest=root/'downloads'/(vid+'.mp4')
    if not source.is_file():raise ValueError('Kontextvorschau fehlt. Bitte neu laden.')
    dest.parent.mkdir(exist_ok=True,parents=True)
    if not dest.exists():
        tmp=dest.with_suffix('.part.mp4')
        try:
            try:tmp.hardlink_to(source)
            except OSError:shutil.copyfile(source,tmp)
            tmp.replace(dest)
        finally:tmp.unlink(missing_ok=True)
    return vid,meta


def slice_segments(rows,lo,hi,offset):
    """Reuse actual word times, clipping only at the source window edges."""
    result=[]
    for s in rows:
        a=max(lo,float(s['start']));b=min(hi,float(s['end']))
        if b<=a:continue
        words=[]
        for w in s.get('words') or []:
            x=max(lo,float(w['start']));y=min(hi,float(w['end']))
            if y>x:words.append({'start':round(x-lo+offset,3),'end':round(y-lo+offset,3),'word':w['word']})
        if s.get('words') and not words:continue
        result.append({'start':round(a-lo+offset,3),'end':round(b-lo+offset,3),'text':' '.join(w['word'].strip() for w in words) if words else s['text'],'words':words or None})
    return result


def prepare_transcript(root,vid,meta,config):
    """Run in Kitty's existing serial render worker; never enqueue analysis."""
    from core.binaries import ffmpeg
    from core import cancel
    from transcription.transcriber import transcribe
    from server.localshorts_addons import atomic
    folder=root/'transcripts';folder.mkdir(exist_ok=True,parents=True);target=folder/(vid+'.json')
    if target.exists():return
    segments=[];language=None
    for i,p in enumerate(meta['pieces']):
        cancel.check_active();path=folder/(p['video_id']+'.json');lo=p['start'];hi=p['end'];offset=p['offset']
        if path.is_file():
            data=json.loads(path.read_text(encoding='utf-8'));language=language or data.get('language');segments.extend(slice_segments(data['segments'],lo,hi,offset));continue
        # No transcript yet for the next block: decode only the needed piece
        # from the immutable preview, not the recording or its full interval.
        part_id=vid+f'_part{i}';wav=root/'live-context'/(part_id+'.wav')
        try:
            sp.run([ffmpeg(),'-y','-v','error','-ss',str(offset),'-i',str(root/'downloads'/(vid+'.mp4')),'-t',str(hi-lo),'-vn','-ac','1','-ar','16000',str(wav)],check=True,capture_output=True,timeout=300)
            lang=(config.get('content_language') or 'auto').lower()
            transcribe(wav,part_id,folder,model_size=config['whisper']['model'],device=config['whisper']['device'],language=None if lang=='auto' else lang)
            data=json.loads((folder/(part_id+'.json')).read_text(encoding='utf-8'));language=language or data.get('language');segments.extend(slice_segments(data['segments'],0,hi-lo,offset))
        finally:wav.unlink(missing_ok=True)
    atomic(target,{'video_id':vid,'language':language or 'en','segments':segments,'source':'live_context'})
