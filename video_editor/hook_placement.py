"""Choose one fixed hook position on the composed output, not the source crop.
The local face detectors and sampled texture/motion scores are heuristics, not
semantic object recognition. No network or new model downloads are required.
"""
import re
import subprocess
import uuid
from functools import cache
from pathlib import Path

from video_editor.overlay import _rounded_events, ensure_hook

PERMANENT = 86400
TOP_MARGIN = .085
PREFERRED_TOP = .135


def hook_extent(hook, canvas):
    """Conservative full block extent from the same ASS drawings used to burn."""
    lines = _rounded_events({**hook, 'x': .5, 'y': .5, 'align': 'center'}, canvas, 'Arial').splitlines()
    xs, ys = [], []
    for line in lines:
        if r'\p1}' not in line:
            continue
        coords = list(map(int, re.findall(r'-?\d+', line.split(r'\p1}', 1)[1].split('{', 1)[0])))
        xs.extend(coords[::2]); ys.extend(coords[1::2])
    return ((max(xs)-min(xs))/canvas[0], (max(ys)-min(ys))/canvas[1]) if xs and ys else (.76, .12)


def overlap(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def _same_head(a,b):
    smaller = min((a[2]-a[0])*(a[3]-a[1]), (b[2]-b[0])*(b[3]-b[1]))
    return smaller > 0 and overlap(a,b) >= .65*smaller


def _pose_heads(frame, weights):
    from gaming.detect import _head_of
    from video.tracker import _detect, _get_model

    h,w = frame.shape[:2]
    boxes = []
    for person in _detect(_get_model(weights), frame, .35):
        if person[5] is None:
            continue
        x,top,chin = _head_of(person)
        half = max(person[5][2]*.74, (chin-top)*.48)
        boxes.append((max(0,(x-half)/w),max(0,(top-.14*half)/h),
                      min(1,(x+half)/w),min(1,(chin+.17*half)/h)))
    return boxes


def choose_position(extent, faces_by_frame, activity=None, seams=(), reserved=()):
    """Choose a clear seam or upper position. Never accept a detected face hit."""
    w, h = extent
    w, h = w+.016, h+.010
    xs = tuple(i/100 for i in range(20,81,3)) + (.5,)
    ys = tuple(i/100 for i in range(9,81)) + (PREFERRED_TOP, TOP_MARGIN+h/2)
    faces = [f for frame in faces_by_frame for f in frame]
    scores = []
    for y in (*seams, *ys):
        distance = min((abs(y-s) for s in seams), default=1.0)
        for x in xs:
            box = (x-w/2,y-h/2,x+w/2,y+h/2)
            if box[0]<.02 or box[2]>.98 or box[1]<TOP_MARGIN-1e-8 or box[3]>.81:
                continue
            if any(overlap(box,f)>0 for f in faces):
                continue
            above = all(box[3] <= f[1] for f in faces if box[0]<f[2] and box[2]>f[0])
            # Try the exact divider first, then its immediate neighborhood.
            tier = (0 if distance < 1e-6 else 1 if distance <= .055 else
                    2 if y <= .34 and above else 3 if y <= .34 else 4)
            blocked = sum(overlap(box,r) for r in reserved) + overlap(box,(.87,.35,1,1))
            detail = 0 if activity is None else activity(box)
            anchor = distance if tier <= 1 else abs(y-PREFERRED_TOP)
            scores.append(((blocked>1e-8,tier,round(blocked,8),round(anchor,6),
                            abs(x-.5),y,detail), (x,y)))
    return min(scores)[1] if scores else None


def _sample(path, seconds=PERMANENT):
    import cv2
    import numpy as np
    cap = cv2.VideoCapture(str(path))
    frames, faces = [], []
    try:
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        if count <= 0:
            return frames, faces
        n = max(1,min(48, int(count/fps/1.5)+2))
        from core.binaries import haar_cascade, yolo_weights
        detectors = []
        for name, profile in (('haarcascade_frontalface_default.xml',False),
                              ('haarcascade_frontalface_alt2.xml',False),
                              ('haarcascade_profileface.xml',True)):
            cascade = haar_cascade(name)
            if cascade:
                detector = cv2.CascadeClassifier(cascade)
                if not detector.empty():
                    detectors.append((detector,profile))
        if not detectors:
            raise RuntimeError("No face detector available for automatic hook placement")
        count = min(count, max(1, int(seconds*fps)))
        n = min(n,count)
        weights = yolo_weights("yolov8n-pose.pt")
        use_pose = Path(weights).is_file()
        for sample_index,i in enumerate(np.linspace(0,count-1,n,dtype=int)):
            cap.set(cv2.CAP_PROP_POS_FRAMES,int(i))
            ok, frame = cap.read()
            if not ok: continue
            ih,iw = frame.shape[:2]
            gray = cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(360, max(1,round(360*ih/iw))))
            gh,gw = gray.shape
            norm = cv2.equalizeHist(gray)
            found=[]
            for detector, profile in detectors:
                for flip in ((False,True) if profile else (False,)):
                    img = cv2.flip(norm,1) if flip else norm
                    for x,y,w,h in detector.detectMultiScale(img,scaleFactor=1.12,minNeighbors=4,minSize=(20,20)):
                        if flip: x=gw-x-w
                        # Include hair, ears and chin, not just face rectangle.
                        box = (max(0,(x-.22*w)/gw),max(0,(y-.48*h)/gh),
                               min(1,(x+1.22*w)/gw),min(1,(y+1.2*h)/gh))
                        # The frontal detector runs first. Do not let an
                        # overlapping profile hit expand the same head again.
                        if not any(_same_head(box, other) for other in found):
                            found.append(box)
            if not found and use_pose and (n<=12 or sample_index%4==0):
                # Profiles and partly hidden faces can miss all Haar passes.
                # Reuse the bundled pose detector on those frames.
                try:
                    found = _pose_heads(frame,weights)
                except Exception as exc:
                    print(f"      (Hook pose fallback unavailable: {exc})")
                    use_pose = False
            frames.append(gray); faces.append(found)
    finally:
        cap.release()
    return frames,faces


def _seams(frames, gaming):
    import numpy as np
    if gaming is not None:
        seam = gaming.get('hook_seam')
        return (seam,) if isinstance(seam,(float,int)) and .12<seam<.84 else ()
    if len(frames) < 2:
        return ()
    # Precomposed reactions have no layout metadata. A seam must survive
    # across time and across most of the picture, unlike a local wall edge.
    h,w=frames[0].shape
    edges = [np.abs(np.diff(f.astype('float32')[:,w//12:w-w//12],axis=0)) for f in frames]
    strength = np.percentile([d.mean(axis=1) for d in edges],25,axis=0)
    width = np.percentile([(d>=15).mean(axis=1) for d in edges],25,axis=0)
    outer = max(1, edges[0].shape[1]//4)
    sides = np.percentile([np.minimum((d[:,:outer]>=15).mean(axis=1),
                                     (d[:,-outer:]>=15).mean(axis=1)) for d in edges],25,axis=0)
    lo,hi=int(h*.23),int(h*.74)
    threshold = max(14,3*float(np.median(strength)))
    hits = [i for i in range(lo,hi) if width[i]>=.60 and sides[i]>=.48 and strength[i]>=threshold]
    seams = []
    for i in sorted(hits,key=lambda n:strength[n],reverse=True):
        y = (i+1)/h
        if all(abs(y-s)>.045 for s in seams):
            seams.append(y)
    return tuple(seams[:3])


@cache
def _cta_box(canvas):
    from PIL import Image
    from video_editor.c2a import ASSET
    with Image.open(ASSET) as image:
        bounds = image.convert("RGBA").getchannel("A").getbbox()
        if not bounds:
            return None
        iw,ih = image.size
    w,h = canvas
    ww,hh = min(w,h*9/16),min(h,w*16/9)
    a,b,c,d = bounds
    return ((w-ww)/(2*w)+a/iw*ww/w, (h-hh)/(2*h)+b/ih*hh/h,
            (w-ww)/(2*w)+c/iw*ww/w, (h-hh)/(2*h)+d/ih*hh/h)


def smart_position(path, hook, canvas, *, gaming=None, captions=None, c2a=True, watermark=None):
    import numpy as np
    import cv2
    extent=hook_extent(hook,canvas)
    frames,faces=_sample(path, float(hook.get("seconds",PERMANENT)))
    if not frames:
        return None
    reserved=[]
    if captions is not None:
        position=(captions or {}).get('position','bottom')
        if position == 'custom':
            from video.captions import custom_caption_center
            x, y = custom_caption_center(captions)
            reserved.append((max(0,x-.46),max(0,y-.09),min(1,x+.46),min(1,y+.09)))
        else:
            reserved.append({'top':(.04,.04,.96,.20),'middle':(.04,.41,.96,.59),'bottom':(.04,.69,.96,.88)}.get(position,(.04,.69,.96,.88)))
    if c2a and (box := _cta_box(canvas)):
        reserved.append(box)
    if watermark:
        pos=watermark.get('position','bottom_right')
        if pos=='moving': reserved.extend(((0,.43,.35,.57),(.65,.43,1,.57)))
        elif pos=='custom':
            x,y=float(watermark.get('x',.5)),float(watermark.get('y',.5)); reserved.append((x-.15,y-.05,x+.15,y+.05))
        elif pos in ('top_left','top_right','bottom_left','bottom_right','center'):
            x=.15 if pos.endswith('left') else .85 if pos.endswith('right') else .5
            y=.08 if pos.startswith('top') else .92 if pos.startswith('bottom') else .5
            reserved.append((x-.15,y-.05,x+.15,y+.05))
    activity=None
    if frames:
        stack=np.stack(frames).astype('float32')/255
        edges=np.stack([cv2.Laplacian(f,cv2.CV_32F) for f in stack])
        detail=np.mean(np.abs(edges),axis=0)
        motion=np.mean(np.abs(np.diff(stack,axis=0)),axis=0) if len(stack)>1 else np.zeros_like(detail)
        heat=np.clip(detail*1.6+motion*.8,0,1)
        h,w=heat.shape
        def activity(box):
            x1,y1,x2,y2=box
            patch=heat[int(y1*h):max(int(y1*h)+1,int(y2*h)),int(x1*w):max(int(x1*w)+1,int(x2*w))]
            return float(patch.mean()) if patch.size else 1
    return choose_position(extent,faces,activity,_seams(frames,gaming),reserved)


def burn_hook(path: Path, hook, canvas, config):
    """One final video encode, preserve audio and use atomic replacement helper."""
    from core.binaries import ffmpeg
    from core.paths import discard
    from video.encoding import CPU_ARGS, final_movflags, video_encoder_args
    from video.file_replace import _replace_with_retry
    stem='ls_hook_'+uuid.uuid4().hex
    ass=path.parent/(stem+'.ass'); tmp=path.parent/(stem+'.mp4')
    try:
        ensure_hook(None,ass,hook,canvas=canvas)
        enc=video_encoder_args(config)
        for args in (enc,CPU_ARGS):
            cmd=[ffmpeg(),'-y','-i',str(path.resolve()),'-vf',f'subtitles={ass.name}', '-map','0:v:0','-map','0:a?', '-c:a','copy',*args,*final_movflags(),str(tmp.resolve())]
            result=subprocess.run(cmd,cwd=ass.parent,capture_output=True,text=True)
            if result.returncode==0: break
        else: raise RuntimeError('Hook render failed: '+result.stderr[-1500:])
        if not _replace_with_retry(tmp,path,label='Hook Title'): raise RuntimeError('Hook video could not be replaced')
    finally:
        discard(ass); discard(tmp)
