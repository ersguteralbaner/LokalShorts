"""LokalShorts 2.49 caption parsing adapted to Kitty's transcript cache."""

from html import unescape
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

LANGUAGE = re.compile(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*")
WHISPER_LABEL = "Whisper Large v3"


def language_family(code):
    return code.lower().split("-")[0]


def original_language(info, automatic):
    formats = [fmt for fmt in info.get("formats", []) if fmt.get("acodec") not in (None, "none")
               and LANGUAGE.fullmatch(fmt.get("language") or "")
               and not fmt["language"].lower().endswith("-desc")]
    languages = {fmt["language"] for fmt in formats}
    originals = {fmt["language"] for fmt in formats if
                 fmt.get("language_preference") == 10 or "(original)" in (fmt.get("format_note") or "").lower()}
    if len(originals) == 1:
        return next(iter(originals)), len(languages) > 1
    if len(languages) == 1:
        return next(iter(languages)), False
    if len(languages) > 1:
        return None, True

    declared = info.get("language") or ""
    if LANGUAGE.fullmatch(declared):
        return declared, False
    tagged = {code[:-5] for code in automatic if code.endswith("-orig") and LANGUAGE.fullmatch(code[:-5])}
    if len(tagged) == 1:
        return next(iter(tagged)), False
    return None, False


def caption_choices(info):
    def usable(tracks):
        return {
            code: formats for code, formats in tracks.items()
            if isinstance(code, str) and LANGUAGE.fullmatch(code) and code != "live_chat"
            and any(fmt.get("ext") in {"json3", "vtt"} and fmt.get("url")
                    and not parse_qs(urlsplit(fmt["url"]).query).get("tlang") for fmt in formats)
        }

    manual = usable(info.get("subtitles") or {})
    automatic = usable(info.get("automatic_captions") or {})
    original, multiple_audio = original_language(info, automatic)
    if not original:
        return []
    exact = original.lower()
    family = language_family(original)
    manuals = sorted((code for code in manual if language_family(code) == family),
                     key=lambda code: (code.lower() != exact, len(code), code))
    autos = sorted((code for code in automatic if language_family(code) == family),
                   key=lambda code: (code.lower().removesuffix("-orig") != exact,
                                     not code.endswith("-orig"), len(code), code))
    audio_language = original if multiple_audio else None
    return [(kind, code, audio_language) for kind, choices in (("manual", manuals), ("auto", autos))
            for code in choices[:1]]


def caption_text(text):
    text = re.sub(r"<[^>]*>", "", text)
    text = " ".join(unescape(text).replace("\u200b", "").split()).strip()
    if re.fullmatch(r"(?:\[[^\]]+\]|\([^)]*\)|[♪♫🎵\s]+)", text):
        return ""
    return text


def json_cues(data):
    for event in data.get("events", []):
        base = event.get("tStartMs")
        length = event.get("dDurationMs")
        if type(base) not in (int, float) or type(length) not in (int, float) or length <= 0:
            continue
        chunks = event.get("segs") or []
        text = caption_text("".join(chunk.get("utf8", "") for chunk in chunks))
        if not text:
            continue
        groups = {}
        stamp = base
        for chunk in chunks:
            offset = chunk.get("tOffsetMs")
            if type(offset) in (int, float):
                stamp = base + offset
            if base <= stamp < base + length:
                groups[stamp] = groups.get(stamp, "") + chunk.get("utf8", "")
        marks = sorted(groups)
        words = []
        for index, mark in enumerate(marks):
            word = caption_text(groups[mark])
            end = marks[index + 1] if index + 1 < len(marks) else base + length
            if word and end > mark:
                words.append([mark / 1000, end / 1000, word])
        yield base / 1000, (base + length) / 1000, text, words


def vtt_seconds(value):
    time = value.replace(",", ".").split(":")
    if len(time) not in (2, 3):
        raise ValueError("Ungültiger VTT-Zeitstempel")
    return sum(float(part) * 60 ** i for i, part in enumerate(reversed(time)))


def vtt_cues(text):
    for block in re.split(r"\n[ \t]*\n", text.strip()):
        lines = block.splitlines()
        for index, line in enumerate(lines):
            if " --> " in line:
                first, last = line.strip().split(" --> ", 1)
                fields = last.split()
                if not fields:
                    break
                start, end = vtt_seconds(first), vtt_seconds(fields[0])
                caption = caption_text(" ".join(lines[index + 1:]))
                if caption and end > start:
                    yield start, end, caption, []
                break


def tokens(text):
    return [re.sub(r"^\W+|\W+$", "", word.casefold()) for word in text.split()]


def normalize(cues, duration):
    rows = []
    for start, end, text, spans in sorted(cues, key=lambda cue: (cue[0], -cue[1], -len(cue[2]))):
        if not math.isfinite(start) or not math.isfinite(end):
            continue
        start, end = max(0, start), min(duration, end)
        if end - start < 0.06:
            continue
        previous = rows[-1] if rows else None
        if previous and start <= previous["end"] + 0.06:
            old, new = tokens(previous["text"]), tokens(text)
            if old == new and start < previous["end"] - 0.1:
                continue
            overlap = next((count for count in range(min(len(old), len(new)), 1, -1)
                            if old[-count:] == new[:count]), 0)
            if overlap:
                text = " ".join(text.split()[overlap:])
                start = max(start, previous["end"])
                # Rolling subtitles can repeat timed words; keep the new text as a phrase.
                spans = []
            elif start < previous["end"]:
                if start - previous["start"] >= 0.06:
                    previous["end"] = start
                    previous["words"] = [[a, min(b, start), word] for a, b, word in previous["words"]
                                         if a < start]
                else:
                    start = previous["end"]
        if not text or end - start < 0.06:
            continue
        words = [[max(a, start), min(b, end), word] for a, b, word in spans
                 if min(b, end) > max(a, start)]
        rows.append({"start": start, "end": end, "text": text,
                     "words": words or [[start, end, text]], "caption_cue": True})
    return rows


def enough_captions(rows, duration):
    if not rows or sum(len(row["text"].split()) for row in rows) < min(16, max(3, duration / 4)):
        return False
    covered = sum(row["end"] - row["start"] for row in rows)
    return covered >= min(6, duration * 0.35) and (
        duration <= 30 or (rows[-1]["end"] >= duration * 0.72 and covered >= duration * 0.12)
    )



def kitty_segments(rows):
    """Kitty Segment.words uses dicts, not LokalShorts' triples. Split cue-level
    timings proportionally when the platform does not supply individual words."""
    out=[]
    for row in rows:
        words=[]
        for a,b,text in row['words']:
            parts=text.split()
            if not parts or b<=a: continue
            weights=[max(1,len(x)) for x in parts]; total=sum(weights); at=a
            for i,(word,weight) in enumerate(zip(parts,weights)):
                end=b if i==len(parts)-1 else at+(b-a)*weight/total
                words.append({'start':round(at,3),'end':round(end,3),'word':word}); at=end
        out.append({'start':row['start'],'end':row['end'],'text':row['text'],'words':words or None})
    return out

def seed(video_id, transcript_dir, language='auto'):
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}',video_id):
        return False
    folder=Path(transcript_dir); target=folder/f'{video_id}.json'
    if target.exists():
        return False
    # Preference lives with the independent checkout's data, not installed Kitty.
    if (folder.parent/'prefer-whisper').exists():
        return False
    from sources.ytdlp_common import extract_info
    from core import cancel
    url='https://www.youtube.com/watch?v='+video_id
    try:
        cancel.check_active()
        opts={'quiet':True,'no_warnings':True,'skip_download':True,'noplaylist':True,'socket_timeout':15,'retries':1}
        info=extract_info(url,opts)
        duration=float(info.get('duration') or 0)
        if not math.isfinite(duration) or duration<3 or info.get('is_live'):
            return False
        segments=[]
        for kind,key,audio_language in caption_choices(info):
            # Kitty may have downloaded a different dub: never mix unrelated
            # audio and captions. Do not change its download selector.
            if audio_language or (language and language!='auto' and language_family(key)!=language_family(language)):
                continue
            try:
                with TemporaryDirectory() as td:
                    extract_info(url,{**opts,'writesubtitles':kind=='manual','writeautomaticsub':kind=='auto','subtitleslangs':['^'+re.escape(key)+'$'],'subtitlesformat':'json3/vtt','outtmpl':str(Path(td)/'caption.%(ext)s')},download=True)
                    files=[f for f in Path(td).iterdir() if f.suffix in ('.json3','.vtt')]
                    if not files: continue
                    f=files[0]; text=f.read_text(encoding='utf-8-sig')
                    rows=normalize(json_cues(json.loads(text)) if f.suffix=='.json3' else vtt_cues(text),duration)
                if enough_captions(rows,duration):
                    segments=kitty_segments(rows)
                    break
            except Exception as e:
                cancel.check_active()
                print(f'  YouTube {kind} captions unavailable: {e}')
        if not segments: return False
        cancel.check_active()
        folder.mkdir(parents=True,exist_ok=True)
        tmp=target.with_suffix('.youtube.tmp')
        tmp.write_text(json.dumps({'video_id':video_id,'language':key.removesuffix('-orig'),'source':'youtube_'+kind,'segments':segments},ensure_ascii=False),encoding='utf-8')
        tmp.replace(target)
        print(f'  YouTube {kind} captions: {len(segments)} segments; using existing timestamps')
        return True
    except Exception as exc:
        # Cancellation is rechecked outside the optional-network failure path.
        cancel.check_active()
        print(f'  YouTube captions unavailable ({exc}); using original Whisper path')
        return False
