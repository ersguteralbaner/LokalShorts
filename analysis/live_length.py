"""Per-recording live length contract. Extend on real transcript boundaries only."""
from dataclasses import replace
from core.models import Rejection


def configure_live_length(clips, seconds):
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 10 <= seconds <= 180:
        raise ValueError('Live minimum clip length must be 10–180 seconds')
    clips['live_min_clip_seconds'] = seconds
    clips['min_duration'] = seconds
    # Leave room for the conclusion, even when the ordinary maximum is 60s.
    clips['max_duration'] = min(180, max(seconds, int(clips.get('max_duration', 60)), seconds + 30))


def _complete(s):
    return str(s.text).rstrip().rstrip('"\'”’»)]').endswith(('.', '!', '?', '…'))


def fit_live_window(c, segments, duration, minimum, maximum):
    start, end = max(0., c.start), min(duration, c.end)
    if end <= start or duration < minimum:
        return None
    if end - start > maximum + 1e-7:
        return None
    valid = [s for s in segments if 0 <= s.start < s.end <= duration + .01]
    if end - start + 1e-7 >= minimum:
        # The existing Kitty fit usually ends at a whole sentence, but some
        # visual/gaming candidates are clock windows. If the end lands inside
        # a sentence, reach to its resolution, without crossing a long pause.
        last = next((i for i in range(len(valid)-1, -1, -1)
                     if valid[i].start < end and valid[i].end >= end-.15), None)
        if last is not None and (valid[last].end > end+.15 or not _complete(valid[last])):
            previous_end = end
            for s in valid[last:]:
                if s.start > previous_end + 12 or s.end - start > maximum or s.end > duration:
                    break
                if s.end > end and _complete(s):
                    end = s.end
                    break
                previous_end = max(previous_end, s.end)
        return replace(c, start=start, end=end)
    # Keep the whole picked moment. Prefer forward resolution, then setup.
    # Never invent material beyond this source block or pad with empty video.
    starts = [(start, False)] + [(s.start, i == 0 or _complete(valid[i-1])) for i,s in enumerate(valid) if start-maximum <= s.start <= start]
    ends = [(end, False)] + [(min(s.end,duration), _complete(s)) for s in valid if end <= s.end <= start+maximum]
    best = None
    for a, good_start in starts:
        for b, good_end in ends:
            length = b-a
            if not minimum-1e-7 <= length <= maximum+1e-7:
                continue
            # Reject long silent gaps in the added portions. Speech gaps
            # within the original moment itself are not a reason to discard it.
            def continuous(lo, hi):
                cursor = lo
                for s in valid:
                    if s.end <= lo or s.start >= hi:
                        continue
                    if s.start > cursor + 12:
                        return False
                    cursor = max(cursor, min(hi, s.end))
                return hi - cursor <= 12
            if (a < start and not continuous(a,start)) or (b > end and not continuous(end,b)):
                continue
            rank = (not good_end, not good_start, (start-a)*1.25+(b-end), length)
            if best is None or rank < best[0]:
                best = (rank, a, b)
    if best is None:
        return None
    return replace(c, start=best[1], end=best[2])


def enforce_live_length(candidates, rejections, segments, duration, minimum, maximum):
    kept, dropped = [], []
    for c in sorted(candidates, key=lambda x:x.score, reverse=True):
        fitted = fit_live_window(c, segments, duration, minimum, maximum)
        if fitted is None:
            dropped.append(Rejection(c, 'live_duration_unavailable'))
            continue
        # Avoid duplicates introduced by expansion; preserve existing legitimate overlaps.
        duplicate = next((k for k in kept if fitted.overlap_ratio(k) > .65), None)
        if duplicate:
            dropped.append(Rejection(fitted, 'timestamp_overlap', duplicate))
        else:
            kept.append(fitted)
    for r in rejections:
        if r.reason == 'below_min_score':
            fitted = fit_live_window(r.candidate, segments, duration, minimum, maximum)
            dropped.append(replace(r, candidate=fitted) if fitted is not None else Rejection(r.candidate, 'live_duration_unavailable'))
        else:
            dropped.append(r)
    return kept, dropped
