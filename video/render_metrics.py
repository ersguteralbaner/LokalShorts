"""Best-effort system-wide telemetry during a local render batch.

No dependency on telemetry for rendering. NVML reports the whole device,
including other applications; CPU is system-wide too, not per worker.
"""
from contextlib import contextmanager
import threading
import time


@contextmanager
def render_metrics(label: str):
    stop = threading.Event()
    samples = {}
    lock = threading.Lock()
    started = time.monotonic()

    def record(key, value):
        with lock:
            samples.setdefault(key, []).append(float(value))

    def sample():
        cpu = nvml = handle = None
        initialized = False
        try:
            try:
                import psutil
                cpu = psutil
                cpu.cpu_percent(interval=None)  # prime the reading in this thread
            except Exception:
                cpu = None
            try:
                import pynvml
                nvml = pynvml
                nvml.nvmlInit()
                initialized = True
                # Do not silently attribute other devices' loads to this render.
                if nvml.nvmlDeviceGetCount() == 1:
                    handle = nvml.nvmlDeviceGetHandleByIndex(0)
            except Exception:
                handle = None
            while not stop.wait(1):
                if cpu is not None:
                    try:
                        record("CPU", cpu.cpu_percent(interval=None))
                    except Exception:
                        pass
                if handle is not None:
                    for key, getter in (
                        ("GPU", lambda: nvml.nvmlDeviceGetUtilizationRates(handle).gpu),
                        ("VRAM MiB", lambda: nvml.nvmlDeviceGetMemoryInfo(handle).used / 1048576),
                        ("NVENC", lambda: nvml.nvmlDeviceGetEncoderUtilization(handle)[0]),
                        ("NVDEC", lambda: nvml.nvmlDeviceGetDecoderUtilization(handle)[0]),
                    ):
                        try:
                            record(key, getter())
                        except Exception:
                            pass
        finally:
            if initialized:
                try:
                    nvml.nvmlShutdown()
                except Exception:
                    pass

    thread = threading.Thread(target=sample, daemon=True, name="render-metrics")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=3)
        elapsed = time.monotonic() - started
        # No sample is not zero utilization. Report only known numbers.
        with lock:
            fields = [f"{k} avg {sum(v)/len(v):.0f} / peak {max(v):.0f}" + ("%" if k != "VRAM MiB" else " MiB")
                      for k,v in samples.items() if v]
        print(f"      {label}: {elapsed:.1f}s wall time | system-wide samples: " + ("; ".join(fields) or "unavailable"), flush=True)
