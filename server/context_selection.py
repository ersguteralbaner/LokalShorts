"""Translate picked source ranges into Kitty's clip-relative edit list."""
from copy import deepcopy
from math import isfinite

from video_editor.timeline import MIN_SEGMENT, _clean_ranges


def validate_ranges(ranges, duration):
    cleaned = []
    for start, end in ranges:
        if not (isfinite(start) and isfinite(end) and 0 <= start < end <= duration + .005):
            raise ValueError("Schnittbereich liegt außerhalb des verfügbaren Originals.")
        start, end = round(start, 2), round(min(duration, end), 2)
        if end - start + 1e-8 < MIN_SEGMENT:
            raise ValueError("Ein Schnittbereich muss mindestens 0,25 Sekunden lang sein.")
        cleaned.append((start, end))
    return cleaned


def selected_edit(edit, old_start, old_end, ranges):
    """Keep the saved edit and union it with the explicitly added source ranges."""
    start = round(min(old_start, *(a for a, _ in ranges)), 2)
    end = round(max(old_end, *(b for _, b in ranges)), 2)
    duration = end - start
    old_duration = old_end - old_start
    shift = old_start - start
    out = deepcopy(edit) if isinstance(edit, dict) else {}
    existing = _clean_ranges(out.get("keep") or [(0, old_duration)], old_duration)
    existing = [(a + shift, b + shift) for a, b in existing]
    keep = _clean_ranges([*existing, *((a - start, b - start) for a, b in ranges)], duration)
    if keep == _clean_ranges(existing, duration):
        raise ValueError("Die Auswahl enthält kein zusätzliches Material.")
    out["keep"] = [[round(a, 2), round(b, 2)] for a, b in keep]
    if out.get("mutes"):
        out["mutes"] = [[round(a + shift, 2), round(b + shift, 2)]
                       for a, b in _clean_ranges(out["mutes"], old_duration)]
    for word in out.get("muted_words") or []:
        if isinstance(word, dict):
            for key in ("start", "end"):
                if key in word:
                    word[key] = round(float(word[key]) + shift, 2)
    return start, end, out


def check_clip_collision(db, clip_id, video_id, start, end):
    clash = db.conn.execute(
        "SELECT id FROM clips WHERE video_id=? AND start_s=? AND end_s=? AND id<>?",
        (video_id, round(start, 2), round(end, 2), clip_id),
    ).fetchone()
    if clash:
        raise ValueError("Der neue Arbeitsbereich gehört bereits zu einem anderen Clip.")
