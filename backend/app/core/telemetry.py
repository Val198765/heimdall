"""Lightweight runtime telemetry so long-running jobs expose where time and memory go.

No external dependency: wall/CPU time come from the stdlib, peak RSS is read from the OS
(`getrusage` on POSIX, `GetProcessMemoryInfo` via ctypes on Windows).  Use as::

    monitor = ResourceMonitor("backtest")
    with monitor.stage("load_data"):
        ...
    monitor.snapshot()  # JSON-serialisable dict

The simulator attaches this snapshot to its result and the API/job layer logs slow stages.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Iterator


@dataclass
class StageMetric:
    name: str
    calls: int = 0
    seconds: float = 0.0
    max_seconds: float = 0.0


def peak_rss_bytes() -> int | None:
    """Best-effort process peak resident memory; None if the OS probe fails."""
    try:
        if sys.platform != "win32":
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            # Linux reports KiB, macOS bytes.
            return int(usage * 1024) if sys.platform.startswith("linux") else int(usage)
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        handle = kernel32.GetCurrentProcess()
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        if not ok:
            return None
        return int(counters.PeakWorkingSetSize)
    except Exception:
        return None


def _reset_peak_rss() -> bool:
    """Ask the OS to reset the peak working set to the current value (Windows only)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = kernel32.GetCurrentProcess()
        return bool(ctypes.windll.psapi.SetProcessWorkingSetSize(handle, -1, -1))
    except Exception:
        return False


class ResourceMonitor:
    def __init__(self, name: str = "run", *, reset_peak: bool = False):
        self.name = name
        self.started_wall = time.perf_counter()
        self.started_cpu = time.process_time()
        self.started_at = time.time()
        self._stages: dict[str, StageMetric] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        if reset_peak:
            _reset_peak_rss()

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            elapsed = time.perf_counter() - start
            with self._lock:
                metric = self._stages.get(name)
                if metric is None:
                    metric = StageMetric(name=name)
                    self._stages[name] = metric
                    self._order.append(name)
                metric.calls += 1
                metric.seconds += elapsed
                metric.max_seconds = max(metric.max_seconds, elapsed)

    def snapshot(self) -> dict:
        wall = time.perf_counter() - self.started_wall
        cpu = time.process_time() - self.started_cpu
        rss = peak_rss_bytes()
        stages = [asdict(self._stages[n]) for n in self._order]
        # Surface the slowest stages first so callers/logs can spot hot spots immediately.
        stages.sort(key=lambda s: s["seconds"], reverse=True)
        return {
            "name": self.name,
            "pid": os.getpid(),
            "wall_seconds": round(wall, 6),
            "cpu_seconds": round(cpu, 6),
            "cpu_utilization": round(cpu / wall, 4) if wall > 0 else None,
            "peak_rss_mb": round(rss / (1024 * 1024), 2) if rss is not None else None,
            "stages": stages,
        }
