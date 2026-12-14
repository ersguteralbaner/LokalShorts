"""Compose the vertical picture on the edited timeline, one camera angle at a time."""
from dataclasses import dataclass

import numpy as np


@dataclass
class Take:
    start: int
    stop: int  # exclusive
    faces: list  # (frame, (left, top, right, bottom)) for the chosen person
    hard_cut: bool = True
    insert: bool = False


def speech_edges(segments, candidate, edit):
    """Word onsets and deliberate joins, in output seconds after trims and speed."""
    starts = [word["start"] - candidate.start
              for segment in segments if segment.end > candidate.start and segment.start < candidate.end
              for word in segment.words or ()
              if isinstance(word.get("start"), (int, float))
              and candidate.start <= word["start"] < candidate.end]
    keep = (edit.keep if edit else None) or [(0, candidate.duration)]
    speed = edit.speed if edit else 1
    offset = 0
    joins, words = [], []
    for a, b in keep:
        if offset:
            joins.append(offset / speed)
        words.extend((offset + t - a) / speed for t in starts if a <= t < b)
        offset += b - a
    return words, joins


def join_frame(joins, previous, current, fps):
    """A deliberate edit may cut between visually similar shots."""
    for seconds in joins:
        frame = round(seconds * fps)
        if previous < frame <= current:
            return frame
    return None


def _compose_face(take, width, height, fps, podcast):
    frames, boxes = zip(*take.faces)
    left, top, right, bottom = np.asarray(boxes, dtype=float).T
    x = (left + right) / (2 * width)
    face = (right - left) / width
    base = min(1., height * 9 / (16 * width))
    # One scale for the entire take. Allow space beside a close-up and above
    # high faces. Never pump the zoom in response to nodding or a single outlier.
    size = float(np.percentile(face, 85))
    head_y = float(np.percentile((top + bottom) / (2 * height), 20))
    scale = max(1., size / (.76 * base))
    if head_y < .235:
        scale = max(scale, (.5 - head_y) / .265)
    crop = min(1., base * min(1.48, scale))
    room = max(.01, .43 * crop - .5 * size)
    # Lock the composition when all normal positions fit. A podcast can
    # tolerate more movement inside a stationary frame than handheld footage.
    center = float(np.median(x))
    radius = min(room, crop * (.18 if podcast else .115))
    if len(x) < 4 or max(abs(x - center)) <= radius:
        return [(take.start, center), (take.stop - 1, center)], crop

    # Symmetric look-ahead: start moving before the subject hits the edge.
    # Median rejects isolated detector jumps. Limit lag using the measured
    # head width, even on a quick lean or a walk across the picture.
    times = np.asarray(frames)
    clean = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(x, 1, mode="edge"), 3), axis=1)
    span = fps * (.65 if podcast else .38)
    keys = []
    parked = None
    for frame, target in zip(frames, clean):
        lo, hi = np.searchsorted(times, (frame - span, frame + span))
        weight = 1 - np.abs(times[lo:hi] - frame) / span
        aim = float(np.average(clean[lo:hi], weights=weight))
        if parked is None or abs(aim - parked) > radius * .25:
            parked = aim
        parked = float(np.clip(parked, target - room, target + room))
        if take.start <= frame < take.stop:
            keys.append((frame, parked))
    if not keys:
        return [(take.start, center), (take.stop - 1, center)], crop
    return [(take.start, keys[0][1]), *keys, (take.stop - 1, keys[-1][1])], crop


def compose(takes, width, height, fps, words, fallback, *, podcast=False):
    """Return crop and width keys. Original picture cuts always win over speech."""
    from video.cropper import _interpolate

    # A track id can change during a head turn. Avoid a tiny jump and a
    # second zoom decision when both targets occupy the same screen area.
    grouped = []
    for take in takes:
        prev = grouped[-1] if grouped else None
        if (prev and not take.hard_cut and prev.stop == take.start
                and len(prev.faces) >= 3 and len(take.faces) >= 3):
            def center(samples):
                return np.median([(b[0] + b[2]) / 2 for _, b in samples])
            if abs(center(prev.faces[-4:]) - center(take.faces[:4])) < .05 * width:
                prev.stop = take.stop
                prev.faces.extend(take.faces)
                continue
        grouped.append(Take(take.start, take.stop, list(take.faces), take.hard_cut, take.insert))
    takes = grouped
    for before, after in zip(takes, takes[1:]):
        if after.hard_cut or not words or len(before.faces) < 3 or len(after.faces) < 3:
            continue
        nearest = min(words, key=lambda t: abs(t * fps - after.start))
        boundary = round(nearest * fps)
        if (abs(boundary - after.start) <= .16 * fps
                and before.start + .7 * fps <= boundary <= after.stop - .7 * fps):
            before.stop = after.start = boundary

    base = min(1., height * 9 / (16 * width))
    path, zoom = {}, {}
    for take in takes:
        if take.stop <= take.start:
            continue
        if take.insert:
            # A cut to a slide, object or establishing shot needs its edges.
            keys, crop = [(take.start, .5), (take.stop - 1, .5)], 1.
        elif len(take.faces) >= 3:
            keys, crop = _compose_face(take, width, height, fps, podcast)
        else:
            # For action without reliable head landmarks retain body tracking.
            a, b = take.start / fps, (take.stop - 1) / fps
            keys = [(take.start, _interpolate(fallback, a))]
            keys.extend((round(t * fps), x) for t, x in fallback if a < t < b)
            keys.append((take.stop - 1, _interpolate(fallback, b)))
            crop = base
        for frame, x in keys:
            path[frame / fps] = float(np.clip(x, crop / 2, 1 - crop / 2))
        zoom[take.start / fps] = zoom[(take.stop - 1) / fps] = crop
    return {"mode": "track", "path": sorted(path.items()) or fallback, "zoom": sorted(zoom.items())}
