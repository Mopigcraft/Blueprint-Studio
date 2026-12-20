"""Load of the processor, the memory and the graphics card, for the bar at the top of the page."""

from __future__ import annotations

import os
import time
from typing import Any

import psutil


psutil.cpu_percent(interval=None)


_NVML_HANDLE: Any = None


_GPU_NAME: str = "No dedicated NVIDIA GPU detected"


try:
    import pynvml

    pynvml.nvmlInit()
    if pynvml.nvmlDeviceGetCount() > 0:
        _NVML_HANDLE = pynvml.nvmlDeviceGetHandleByIndex(0)
        raw_n = pynvml.nvmlDeviceGetName(_NVML_HANDLE)
        _GPU_NAME = raw_n.decode("utf-8") if isinstance(raw_n, bytes) else str(raw_n)
except Exception:
    _NVML_HANDLE = None


_APP = psutil.Process()


_app_memory = (0.0, 0.0)  # when it was measured, GB


def _memory_of_app() -> float:
    """Memory of this program and everything it has started. Looking at all processes takes a moment, so not every time."""
    global _app_memory
    if time.monotonic() - _app_memory[0] > 3.0:
        total = 0
        for p in (_APP, *_APP.children(recursive=True)):
            try:
                total += p.memory_info().rss
            except psutil.Error:
                pass  # it has just ended
        _app_memory = (time.monotonic(), total / 1024**3)
    return _app_memory[1]


def read_telemetry(active_workers: int = 0) -> dict[str, Any]:
    cpu_pct = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()
    gpu: dict[str, Any] = {
        "available": _NVML_HANDLE is not None,
        "name": _GPU_NAME,
        "util_pct": 0.0,
        "mem_used_mb": 0,
        "mem_total_mb": 0,
        "temp_c": 0,
    }
    if _NVML_HANDLE is not None:
        try:
            import pynvml

            r = pynvml.nvmlDeviceGetUtilizationRates(_NVML_HANDLE)
            m = pynvml.nvmlDeviceGetMemoryInfo(_NVML_HANDLE)
            t = pynvml.nvmlDeviceGetTemperature(_NVML_HANDLE, pynvml.NVML_TEMPERATURE_GPU)
            gpu.update(
                {
                    "util_pct": float(r.gpu),
                    "mem_used_mb": round(m.used / (1024 * 1024)),
                    "mem_total_mb": round(m.total / (1024 * 1024)),
                    "temp_c": int(t),
                }
            )
        except Exception:
            pass
    return {
        "cpu_count": os.cpu_count() or 1,
        "cpu_percent": round(cpu_pct, 1),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_percent": round(vm.percent, 1),
        "ram_app_gb": round(_memory_of_app(), 2),
        "active_workers": active_workers,
        "gpu": gpu,
    }
