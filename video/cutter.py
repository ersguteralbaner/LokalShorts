"""FFmpeg clip extraction (accurate re-encoded cut, source aspect ratio).

Vertical 9:16 conversion is NOT done here — that's video/cropper.py,
driven by the tracker's crop path.
"""

import subprocess
import re
import time
from pathlib import Path

from core.binaries import ffmpeg
from core.models import ClipCandidate
from video.encoding import (
    CPU_ARGS,
    audio_filter_args,
    final_movflags,
    hwaccel_input_args,
    source_probe,
    using_hardware_encoder,
    video_encoder_args,
)


def cut_clip(
    source: Path,
    candidate: ClipCandidate,
    output_path: Path,
    ass_path: Path | None = None,
    vf_extra: str = "",
    normalize: bool = False,
    final: bool = False,
) -> Path:
    """normalize: loudness-normalise the audio. Only for a FINAL clip — this
    also cuts the staging file the tracked path crops from, and normalising
    that would just be undone (and doubled) by the real encode.

    final: this cut IS the clip (horizontal and Vertical Live clips, which
    take one encode): written with final_movflags(), so its first frame is at
    0 in every app. Not tied to `normalize`, which a clip can switch off."""
    started = time.perf_counter()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Absolute paths: cwd may be changed for the subtitles filter, which
    # would silently break relative input/output paths.
    enc = video_encoder_args()
    cmd = [
        ffmpeg(), "-y",
        *hwaccel_input_args(),             # GPU decode when the codec allows
        "-ss", f"{candidate.start:.2f}",   # before -i: fast seek
        "-i", str(source.resolve()),
        "-t", f"{candidate.duration:.2f}",
        # Force CONSTANT frame rate. Twitch/Kick VODs are often variable frame
        # rate; the tracked crop rewrites video at a constant fps in OpenCV, so
        # without this the video duration drifts from the audio -> A/V desync.
        "-fps_mode", "cfr",
        *audio_filter_args(normalize),     # sync, and loudness for a final clip
        *enc,  # NVENC when available, libx264 otherwise
        "-c:a", "aac", "-b:a", "128k",
        *(final_movflags() if final else ["-movflags", "+faststart"]),
    ]
    vf_parts = [p for p in (vf_extra,) if p]
    if ass_path is not None:
        # Bare filename + cwd avoids Windows path escaping in filter args.
        vf_parts.append(f"subtitles={ass_path.name}")
    if vf_parts:
        cmd.extend(["-vf", ",".join(vf_parts)])
    cmd.append(str(output_path.resolve()))
    workdir = ass_path.parent if ass_path is not None else None
    # For 8-bit 4:2:0 sources, keep frames on CUDA through the staging cut.
    # Simple fit-to-canvas paths also scale on CUDA before downloading once
    # for padding/captions. Other graphs keep their established CPU filters.
    gpu_cmd = None
    if "h264_nvenc" in enc and source.is_file():
        gpu_cmd = _cuda_cut_command(cmd, vf_parts, source_probe(source))
    if gpu_cmd is not None:
        # Bound only the optional fast path. On a timeout, subprocess.run
        # reaps FFmpeg before the next attempt opens the same staging file.
        limit = max(90, round(2 * candidate.duration))
        try:
            result = subprocess.run(gpu_cmd, capture_output=True, text=True, cwd=workdir, timeout=limit)
        except subprocess.TimeoutExpired:
            print(f"      {output_path.name}: CUDA cut timed out after {limit}s, retrying with CPU decode", flush=True)
            i = cmd.index("-hwaccel")
            del cmd[i:i+2]
        else:
            if result.returncode == 0:
                print(f"      {output_path.name}: NVDEC / {'CUDA scale + CPU filters' if vf_parts else 'GPU frames'} / NVENC | {time.perf_counter()-started:.1f}s", flush=True)
                return output_path
            print("      CUDA cut failed — retrying standard decode/filter path", flush=True)
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=workdir)
    actual = enc[1]

    # A GPU encoder that passed its start-up probe can still refuse the actual
    # footage — h264_nvenc rejects 10-bit input, and the probe only ever sees a
    # synthetic 8-bit black frame. That failure is per-source, so it hits every
    # clip identically and a whole job finishes with nothing rendered.
    #
    # Retrying once on the CPU turns that into a slower job instead of an empty
    # one, whatever the cause: pixel format, driver, or a card the probe
    # flattered. Same shape as the CPU fallbacks in core/gpu.py and
    # transcription/transcriber.py.
    if result.returncode != 0 and using_hardware_encoder():
        # An invalid command affects both encoders; retrying it cannot help.
        stderr = result.stderr or ""
        if "Error splitting the argument list" in stderr or "Unrecognized option" in stderr:
            raise RuntimeError(f"ffmpeg cut failed:\n{stderr[-4000:]}")
        print("      GPU encode failed — retrying on the CPU")
        retry = _swap_encoder(cmd, enc, CPU_ARGS)
        # Do not keep a potentially failing hardware decoder on CPU fallback.
        if "-hwaccel" in retry:
            i = retry.index("-hwaccel")
            del retry[i:i+2]
        result = subprocess.run(retry, capture_output=True, text=True, cwd=workdir)
        actual = CPU_ARGS[1]

    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg cut failed:\n{result.stderr[-4000:]}")
    print(f"      {output_path.name}: standard cut / {actual} | {time.perf_counter()-started:.1f}s", flush=True)
    return output_path


def _cuda_cut_command(cmd: list[str], vf_parts: list[str], info: dict) -> list[str] | None:
    """Only opt into CUDA frames for known-compatible SDR sources and graphs.

    NVENC accepts CUDA frames directly; CPU-only filters need a single explicit
    download. Do not silently change the crop, timestamps, or seek behavior.
    """
    if info.get("source_codec_name") not in ("h264", "hevc", "av1", "vp9") or info.get("source_pix_fmt") != "yuv420p":
        return None
    if not vf_parts:
        vf = None
    else:
        original = ",".join(vf_parts)
        match = re.match(r"^scale=(\d+):(\d+):force_original_aspect_ratio=decrease:flags=lanczos,", original)
        if not match:
            return None
        w, h = match.groups()
        vf = (f"scale_cuda={w}:{h}:force_original_aspect_ratio=decrease:interp_algo=lanczos:format=nv12,"
              f"hwdownload,format=nv12,format=yuv420p,{original[match.end():]}")
    gpu = list(cmd)
    i = gpu.index("-hwaccel")
    gpu[i:i+2] = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    if vf is not None:
        gpu[gpu.index("-vf")+1] = vf
    return gpu


def _swap_encoder(cmd: list[str], old: list[str], new: list[str]) -> list[str]:
    """Replace the encoder argument block in an already-built command.

    Rebuilding the whole command would mean duplicating every filter, path and
    subtitle decision made above, which is how the two paths drift apart.
    """
    i = cmd.index(old[0])
    return cmd[:i] + list(new) + cmd[i + len(old):]
