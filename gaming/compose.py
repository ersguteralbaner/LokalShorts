"""The FFmpeg render for a gaming layout. One encode, no frames through Python.

Every layout is the same few steps (gaming/layout.py makes the Plan): each
element is cut from the source, made the size of its region, and laid on the
1080x1920 canvas in order.

- cover:   scaled to fill its region (the plan already cut it to that shape).
- contain: shown whole, as big as fits, at the region's anchor (top, bottom
           or centre), on a blurred copy of itself that fills the rest of that
           region only: the bars are the picture's own colours, never black.
- shift:   a camera picture moved down within its region so the streamer's
           head clears the platform's top bar (gaming/framing.py), with the
           same blur above it.
- circle:  a round alpha mask, for the Circle facecam layout.

video/cropper.py is not modified; this is its own graph, with the same
encoder, audio and captions handling as the standard renderer.
"""

import os
import subprocess
import time
import threading
import tempfile
from pathlib import Path

from core.binaries import ffmpeg
from gaming.layout import OUT_H, OUT_W, Element, Plan
from video.encoding import CPU_ARGS, audio_filter_args, final_movflags, source_probe, video_encoder_args


def _blur_fill(label: str, w: int, h: int) -> str:
    """The picture on [label] blown up to cover w x h, then downscaled hard,
    blurred and scaled back: a wash of its colours (the standard Letterbox
    layout's recipe, video/cropper.py _render_fit_blur)."""
    return (f"[{label}]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
            f"scale={max(2, w // 8)}:{max(2, h // 8)},gblur=sigma=12,scale={w}:{h}:flags=bilinear,setsar=1")


def _element(i: int, e: Element) -> tuple[str, str]:
    """(filter chain, output label) making element `i` the size of its region."""
    name = f"e{i}"
    sx, sy, sw, sh = e.src
    _dx, _dy, dw, dh = e.dest
    cut = f"[0:v]crop={sw}:{sh}:{sx}:{sy}"
    if e.fit == "blur":
        return f"{cut}[{name}s];{_blur_fill(name + 's', dw, dh)}[{name}]", name
    if e.fit == "contain" or e.shift:
        if e.fit == "contain":
            fg = f"scale={dw}:{dh}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos"
            y = {"top": "0", "bottom": "H-h"}.get(e.anchor, "(H-h)/2")
            at = f"(W-w)/2:{y}"
        else:
            fg = f"scale={dw}:{dh}:flags=lanczos"
            at = f"0:{e.shift}"
        chain = (f"{cut},split=2[{name}b][{name}f];"
                 f"{_blur_fill(name + 'b', dw, dh)}[{name}bg];"
                 f"[{name}f]{fg},setsar=1[{name}fg];"
                 f"[{name}bg][{name}fg]overlay={at}[{name}]")
    else:
        chain = f"{cut},scale={dw}:{dh}:flags=lanczos,setsar=1[{name}]"
    if e.shape == "circle":
        chain += (f";[{name}]format=yuva444p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
                  f"a='if(lte(hypot(X-W/2,Y-H/2),W/2),255,0)'[{name}c]")
        return chain, f"{name}c"
    return chain, name


def filter_graph(p: Plan, vf_extra: str = "", ass_name: str | None = None) -> str:
    """The -filter_complex for one plan; the output pad is [v]."""
    parts = [f"[0:v]crop=2:2:0:0,scale={OUT_W}:{OUT_H},setsar=1,"
             f"drawbox=x=0:y=0:w={OUT_W}:h={OUT_H}:color=black:t=fill[base]"]
    below = "base"
    for i, e in enumerate(p.elements):
        chain, label = _element(i, e)
        parts.append(chain)
        out = f"l{i}"
        parts.append(f"[{below}][{label}]overlay={e.dest[0]}:{e.dest[1]}[{out}]")
        below = out
    parts.append(f"[{below}]format=yuv420p[v]")
    graph = ";".join(parts)
    if vf_extra:
        graph += f";[v]{vf_extra}[v]"
    if ass_name:
        graph += f";[v]subtitles={ass_name}[v]"
    return graph


def cuda_filter_graph(p: Plan, vf_extra: str = "", ass_name: str | None = None, *, gpu_overlay: bool = True) -> str | None:
    """Hybrid graph: CPU crop/blur, CUDA scaling and rectangular composition.

    NVDEC returns software frames for crop; use planar yuv420p throughout
    the upload/scale/overlay stages. A second mode uses CUDA scaling but
    downloads each scaled layer for the original CPU composition. Do not
    approximate circular masks, odd coordinates or unknown layouts.
    """
    if not p.elements or any(
        e.shape != "rect" or e.fit not in ("cover", "contain", "blur")
        or any(v % 2 for v in (*e.src, *e.dest))
        or min(*e.src[2:], *e.dest[2:]) < 2
        for e in p.elements
    ):
        return None
    parts = ["[0:v]format=yuv420p[src]"]
    first_full = p.elements[0].dest == (0, 0, OUT_W, OUT_H)
    # scale_cuda allocates surfaces in multiples of 32. A writable copy
    # made by overlay_cuda can expose that padding on affected FFmpeg builds
    # (#25647). Keep the entire canvas chain at its aligned size and crop
    # after download. A single full-frame layer needs no canvas overlays.
    aligned_canvas = gpu_overlay and (not first_full or len(p.elements) > 1)
    canvas_w = (OUT_W + 31) // 32 * 32 if aligned_canvas else OUT_W
    canvas_h = (OUT_H + 31) // 32 * 32 if aligned_canvas else OUT_H
    if aligned_canvas:
        first_full = False
    names = [f"s{i}" for i in range(len(p.elements))] + ([] if first_full else ["sb"])
    if len(names) == 1:
        parts.append(f"[src]null[{names[0]}]")
    else:
        parts.append(f"[src]split={len(names)}" + "".join(f"[{n}]" for n in names))

    def upload_scale(w, h, fit=False, algo="lanczos"):
        return (f"format=yuv420p,hwupload,scale_cuda={w}:{h}:format=yuv420p:interp_algo={algo}:passthrough=0"
                + (":force_original_aspect_ratio=decrease:force_divisible_by=2" if fit else "")
                + ("" if gpu_overlay else ",hwdownload,format=yuv420p,setsar=1"))

    def blur(label, name, w, h, *, overlay_base=False):
        # Preserve the existing cover/crop and Gaussian blur recipe, but move
        # the final enlargement of the tiny blurred image to CUDA.
        # A local overlay has to keep its actual bounding box. Re-upload
        # an exact-sized planar frame on the same device if the pool is padded.
        exact = ",hwdownload,format=yuv420p,hwupload" if (
            gpu_overlay and overlay_base and (w % 32 or h % 32)
        ) else ""
        parts.append(f"[{label}]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                     f"scale={max(2,w//8)}:{max(2,h//8)},gblur=sigma=12,"
                     f"{upload_scale(w,h,algo='bilinear')}{exact}[{name}]")

    def overlay(a,b,out,x,y):
        name = "overlay_cuda" if gpu_overlay else "overlay"
        parts.append(f"[{a}][{b}]{name}=x={x}:y={y}[{out}]")

    if not first_full:
        parts.append(f"[sb]crop=2:2:0:0,drawbox=x=0:y=0:w=2:h=2:color=black:t=fill,"
                     f"{upload_scale(canvas_w,canvas_h,algo='nearest')}[base]")
    below = None if first_full else "base"
    for i,e in enumerate(p.elements):
        n = f"e{i}"
        sx,sy,sw,sh = e.src
        dx,dy,dw,dh = e.dest
        crop = f"[s{i}]crop={sw}:{sh}:{sx}:{sy}"
        if e.fit == "blur":
            parts.append(f"{crop}[{n}b]")
            blur(n+"b",n,dw,dh)
        elif e.fit == "contain" or e.shift:
            parts.append(f"{crop},split=2[{n}b][{n}f]")
            blur(n+"b",n+"bg",dw,dh,overlay_base=True)
            parts.append(f"[{n}f]{upload_scale(dw,dh,fit=e.fit=='contain')}[{n}fg]")
            if e.fit == "contain":
                x = "2*floor((W-w)/4)"
                y = {"top":"0", "bottom":"H-h"}.get(e.anchor,"2*floor((H-h)/4)")
            else:
                x,y = "0", str(e.shift//2*2)
            overlay(n+"bg",n+"fg",n,x,y)
        else:
            parts.append(f"{crop},{upload_scale(dw,dh)}[{n}]")
        if below is None:
            below = n  # full-canvas first layer needs no black base
        else:
            out = f"l{i}"
            overlay(below,n,out,dx,dy)
            below = out
    crop_canvas = f"crop={OUT_W}:{OUT_H}:0:0" if aligned_canvas else ""
    tail = [v for v in (crop_canvas, vf_extra, f"subtitles={ass_name}" if ass_name else "") if v]
    # Avoid a software-only SAR or subtitle filter receiving a CUDA frame.
    prefix = "hwdownload,format=yuv420p," if gpu_overlay else "format=yuv420p,"
    parts.append(f"[{below}]" + prefix + ",".join(["setsar=1", *tail]) + "[v]")
    return ";".join(parts)


def _cuda_command(cmd: list[str], p: Plan, vf_extra: str, ass_name: str | None,
                  info: dict, *, gpu_overlay: bool = True) -> list[str] | None:
    if info.get("source_codec_name") not in ("h264", "hevc", "av1", "vp9") or info.get("source_pix_fmt") != "yuv420p":
        return None
    graph = cuda_filter_graph(p, vf_extra, ass_name, gpu_overlay=gpu_overlay)
    if graph is None:
        return None
    gpu = list(cmd)
    gpu[gpu.index("-filter_complex")+1] = graph
    i = gpu.index("-i")
    gpu[i:i] = ["-init_hw_device", "cuda=ls", "-filter_hw_device", "ls",
                "-hwaccel", "cuda", "-hwaccel_device", "ls", "-hwaccel_output_format", "nv12"]
    return gpu


# Serialize short real-input probes so three workers do not all discover the
# same incompatible graph independently. A failed runtime graph is disabled
# for this process; restart after changing FFmpeg/driver to retry.
_cuda_lock = threading.Lock()
_cuda_status = {}


def _graph_key(gpu, info, ass_name):
    graph = gpu[gpu.index("-filter_complex") + 1]
    if ass_name:
        graph = graph.replace("subtitles=" + ass_name, "subtitles=<file>")
    # Include source shape and format; keep different crop/layout plans separate.
    return (gpu[0], graph, info.get("source_codec_name"), info.get("source_pix_fmt"),
            info.get("source_width"), info.get("source_height"))


def _cuda_failure(reason, gpu, result):
    # Keep full stderr and exact arguments for diagnosing Windows GPU failures.
    message = result.stderr or "(no FFmpeg stderr)"
    print(f"      {reason}\n{message}", flush=True)
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="lokalshorts-cuda-", suffix=".log", delete=False) as report:
            report.write(subprocess.list2cmdline(gpu) + "\n\n" + message)
        print(f"      CUDA diagnostic: {report.name}", flush=True)
    except OSError:
        pass


def _cuda_environment():
    # Each clip starts a separate FFmpeg process. Share the driver's compiled
    # kernels between those processes even if its default cache is unwritable.
    if "CUDA_CACHE_PATH" in os.environ or os.environ.get("CUDA_CACHE_DISABLE") == "1":
        return None
    cache_dir = Path(tempfile.gettempdir()) / "lokalshorts-cuda-cache"
    try:
        cache_dir.mkdir(exist_ok=True)
    except OSError:
        return None
    return {**os.environ, "CUDA_CACHE_PATH": str(cache_dir)}


def _cuda_preflight(gpu, key, enc, cwd):
    with _cuda_lock:
        if key in _cuda_status:
            return _cuda_status[key]
        # Same input, actual filters and actual encoder; no output file or audio.
        probe = [*gpu[:gpu.index("-map")], "-map", "[v]", *enc,
                 "-frames:v", "3", "-an", "-abort_on", "empty_output", "-f", "null", "-"]
        probe[1:1] = ["-hide_banner", "-loglevel", "warning", "-nostats"]
        try:
            result = subprocess.run(probe, capture_output=True, text=True, cwd=cwd, timeout=75,
                                    env=_cuda_environment())
        except (OSError, subprocess.TimeoutExpired) as exc:
            result = type("ProbeFailure", (), {"returncode": 1, "stderr": str(exc)})()
        ok = result.returncode == 0
        _cuda_status[key] = ok
        if not ok:
            _cuda_failure("Gaming CUDA preflight failed — switching path", probe, result)
        else:
            print("      Gaming CUDA preflight passed", flush=True)
        return ok


def render(clip_path: Path, output_path: Path, p: Plan, ass_path: Path | None = None,
           vf_extra: str = "", normalize: bool = True, *, cuda: bool | None = None) -> Path:
    started = time.perf_counter()
    enc = video_encoder_args()
    cmd = [
        ffmpeg(), "-y",
        "-i", str(clip_path.resolve()),
        "-filter_complex", filter_graph(p, vf_extra, ass_path.name if ass_path is not None else None),
        "-map", "[v]", "-map", "0:a:0?",
        *enc,
        "-c:a", "aac", "-b:a", "128k",
        *audio_filter_args(normalize),
        "-fps_mode", "cfr",
        # The clip itself: its first frame at 0 with or without the edit list.
        *final_movflags(),
        "-shortest",
        str(output_path.resolve()),
    ]
    # cwd is the captions' folder so the subtitles filter gets a bare name,
    # the same way the standard renderer avoids Windows path escaping.
    cwd = ass_path.parent if ass_path is not None else None
    prefer_cuda = cuda if cuda is not None else os.environ.get("LOKALSHORTS_GAMING_CUDA", "1") != "0"
    if prefer_cuda and "h264_nvenc" in enc:
        info = source_probe(clip_path)
        ass_name = ass_path.name if ass_path is not None else None
        for gpu_overlay in (True, False):
            gpu = _cuda_command(cmd, p, vf_extra, ass_name, info, gpu_overlay=gpu_overlay)
            if gpu is None:
                break
            key = _graph_key(gpu, info, ass_name)
            if not _cuda_preflight(gpu, key, enc, cwd):
                continue
            gpu[1:1] = ["-hide_banner", "-loglevel", "warning", "-nostats", "-abort_on", "empty_output"]
            result = subprocess.run(gpu, capture_output=True, text=True, cwd=cwd, env=_cuda_environment())
            if result.returncode == 0:
                mode = "CUDA scale + overlay" if gpu_overlay else "CUDA scale + CPU overlay"
                print(f"      {output_path.name}: gaming composition (NVDEC / {mode} / CPU crop & optional filters) / h264_nvenc | {time.perf_counter()-started:.1f}s", flush=True)
                return output_path
            with _cuda_lock:
                _cuda_status[key] = False
            _cuda_failure("Gaming CUDA composition failed — switching path", gpu, result)
        print("      Gaming CUDA unavailable for this layout — original CPU filters / NVENC", flush=True)
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    actual = enc[1]
    if result.returncode and enc != CPU_ARGS:
        from video.cutter import _swap_encoder
        print("      Gaming GPU encode failed — retrying on CPU", flush=True)
        result = subprocess.run(_swap_encoder(cmd, enc, CPU_ARGS), capture_output=True, text=True,
                                cwd=ass_path.parent if ass_path is not None else None)
        actual = CPU_ARGS[1]
    if result.returncode != 0:
        raise RuntimeError(f"gaming render failed:\n{result.stderr[-2000:]}")
    print(f"      {output_path.name}: gaming composition (CPU filters) / {actual} | {time.perf_counter()-started:.1f}s", flush=True)
    return output_path
