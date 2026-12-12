"""Bridge anonymous LokalShorts live-chat bins into Kitty's original hype signal."""
import csv
import json
import re
from pathlib import Path


def recorded_curve(data_dir,video_id,duration):
    import numpy as np
    m=re.fullmatch(r'local_live_([a-f0-9]{32})_(\d{5,})',video_id)
    if not m or duration<=0:return None
    folder=Path(data_dir)/'live-recordings'/m[1]
    try:
        name='part-'+m[2]+'.ts'
        start=next(float(r[1]) for r in csv.reader((folder/'blocks.csv').read_text(encoding='utf-8').splitlines()) if r[0]==name)
        rows=json.loads((folder/'chat-activity.json').read_text(encoding='utf-8'))['bins']
        n=int(duration//10)+1;counts=np.zeros(n,dtype=np.float32)
        for at,_,unique,_ in rows:
            # Chat reactions tend to lag the recording a few seconds. Approximate, not frame-accurate.
            relative=float(at)-start-5
            if 0<=relative<duration:counts[int(relative//10)]+=max(0,int(unique))
        if counts.max()<2:return None
        # All tied values have the same rank; zero activity is zero, never a fake peak.
        values=np.sort(counts);rank=np.searchsorted(values,counts,side='left')/max(1,n-1)
        rank=np.where(counts>0,rank,0).astype(np.float32)
        return np.repeat(rank,10)[:int(duration)+1]
    except (OSError,ValueError,TypeError,KeyError,StopIteration,IndexError):return None


def fill_minimum(candidates,rejections,minimum):
    """Use already-scored unique below-threshold moments, no second AI pass."""
    kept=list(candidates); used=set()
    for r in sorted(rejections,key=lambda r:r.candidate.score,reverse=True):
        if len(kept)>=minimum:break
        c=r.candidate
        if r.reason!='below_min_score' or c.end<=c.start:continue
        if any(min(c.end,k.end)>max(c.start,k.start) for k in kept):continue
        c.subscores={**(c.subscores or {}),'hourly_reserve':True};kept.append(c);used.add(id(r))
    return kept,[r for r in rejections if id(r) not in used]
