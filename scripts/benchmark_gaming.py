"""Optional controlled benchmark of the gaming composition (not AI or full pipeline).

Use a short representative source; repeat the exact same footage/layout and
same task count with each worker setting. Outputs live in a temporary directory.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import time

from core.binaries import ffmpeg
from gaming import compose, layout
from video.encoding import source_probe, video_encoder_args
from video.render_metrics import render_metrics


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("--seconds", type=int, default=15, choices=range(5,61), metavar="5-60")
    p.add_argument("--workers", type=int, nargs="+", default=[3,4,5,6], choices=range(1,7))
    p.add_argument("--tasks", type=int, default=12, choices=range(6,25), metavar="6-24")
    p.add_argument("--cam", type=float, nargs=4, default=[0,0,.25,.33], metavar=("X","Y","W","H"))
    p.add_argument("--fit", choices=["fit","fill"], default="fit")
    p.add_argument("--compare-cpu", action="store_true", help="compare original CPU filters with CUDA, both with selected encoder")
    args = p.parse_args()
    if not args.source.is_file():
        p.error("source video not found")
    if any(v < 0 or v > 1 for v in args.cam) or min(args.cam[2:]) <= 0 or args.cam[0]+args.cam[2]>1 or args.cam[1]+args.cam[3]>1:
        p.error("cam must be a normalized box inside the source")
    enc = video_encoder_args()
    if "h264_nvenc" not in enc:
        p.error("NVENC not available; this benchmark is intended for NVIDIA GPUs")
    with tempfile.TemporaryDirectory(prefix="ls-gaming-bench-") as temp:
        root = Path(temp)
        source = root / "sample.mp4"
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-i", str(args.source.resolve()), "-t", str(args.seconds),
                        *enc, "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
        info = source_probe(source)
        plan = layout.plan(int(info["source_width"]), int(info["source_height"]),
                           {"preset":"split","cam":args.cam,"game_fit":args.fit})
        print("Benchmark: same sample, same layout and task count. Check logs for CUDA fallback.", flush=True)
        # Warm the path so first-run driver initialization is not included.
        compose.render(source,root/"warmup.mp4",plan)
        results=[]
        for gpu in ([False,True] if args.compare_cpu else [True]):
            for workers in args.workers:
                start=time.monotonic()
                label=f"Gaming benchmark: {'CUDA preferred' if gpu else 'CPU filters'} / {workers} workers"
                def run(i):
                    out=root/f"out-{i}.mp4"
                    compose.render(source,out,plan,cuda=gpu)
                    out.unlink()
                with render_metrics(label), ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(run,range(args.tasks)))
                elapsed=time.monotonic()-start
                results.append((label,elapsed,args.tasks*60/elapsed))
        for label,elapsed,rate in results:
            print(f"{label}: {elapsed:.1f}s | {rate:.2f} test clips/min",flush=True)


if __name__ == '__main__':
    main()
