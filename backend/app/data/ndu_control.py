"""Start/health-check the Norgate Data Updater (NDU) when needed.

NDU is a Windows-only desktop app that serves a loopback HTTP API (:38889).  Heimdall can
launch it in two ways:

- **direct** (backend running natively on Windows, or a Windows path visible to WSL): spawn
  `HEIMDALL_NDU_EXE_PATH` detached, then poll the NDU status endpoint until it answers.
- **supervisor** (backend running in a Linux Docker container on Windows): POST to a small
  Windows-host helper (`scripts/setup/ndu_supervisor.py`) exposed via
  `HEIMDALL_NDU_SUPERVISOR_URL` (e.g. http://host.docker.internal:38890).  The helper launches
  NDU on the host and the backend polls host.docker.internal:38889.

The launcher is safe to call repeatedly: if NDU is already reachable it returns immediately.
No shell is used and the executable path comes only from configuration (never from a request).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from app.core.config import settings

logger = logging.getLogger(__name__)

_start_lock = threading.Lock()


@dataclass
class NduStartResult:
    ok: bool
    already_running: bool
    launched: bool
    connected: bool
    mode: str
    message: str
    elapsed_seconds: float = 0.0

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "already_running": self.already_running,
            "launched": self.launched,
            "connected": self.connected,
            "mode": self.mode,
            "message": self.message,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
        }


def _status_url() -> str:
    return settings.norgate_api_url.rstrip("/") + "/status"


def ndu_connected(timeout: float = 1.0) -> bool:
    """Direct loopback HTTP probe of NDU's /status endpoint (returns True only for 'OK')."""
    try:
        req = urllib.request.Request(_status_url(), headers={"User-Agent": "heimdall-ndu-probe"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - configured loopback URL
            body = resp.read().decode(errors="replace").strip()
            return resp.status == 200 and body == "OK"
    except Exception:
        return False


def _resolve_exe_path() -> str | None:
    candidates: list[str] = []
    configured = os.environ.get("HEIMDALL_NDU_EXE_PATH") or settings.ndu_exe_path
    if configured:
        candidates.append(configured)
    candidates.append(r"C:\Program Files\Norgate Data Updater\bin\dataupdater.norgate.exe")
    if os.name == "posix":
        # WSL / Git-Bash style view of the Windows install.
        candidates.append("/mnt/c/Program Files/Norgate Data Updater/bin/dataupdater.norgate.exe")
    for path in candidates:
        if path and os.path.exists(path):
            return path
        # Map a Windows path to its WSL mount equivalent when running on POSIX.
        if os.name == "posix" and len(path) >= 3 and path[1] == ":" and path[2] in ("\\", "/"):
            drive = path[0].lower()
            rest = path[3:].replace("\\", "/")
            mapped = f"/mnt/{drive}/{rest}"
            if os.path.exists(mapped):
                return mapped
    return None


def launch_mode() -> str:
    if settings.ndu_supervisor_url:
        return "supervisor"
    if _resolve_exe_path():
        return "direct"
    return "unavailable"


def _launch_direct(exe_path: str) -> None:
    kwargs: dict = {
        "cwd": os.path.dirname(exe_path) or None,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    subprocess.Popen([exe_path], **kwargs)


def _launch_via_supervisor(timeout: float = 15.0) -> str:
    url = settings.ndu_supervisor_url.rstrip("/") + "/start"
    headers = {"Content-Type": "application/json", "User-Agent": "heimdall-ndu-control"}
    if settings.ndu_supervisor_token:
        headers["X-Heimdall-Token"] = settings.ndu_supervisor_token
    req = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - configured host URL
        body = resp.read().decode(errors="replace")
    try:
        parsed = json.loads(body or "{}")
    except json.JSONDecodeError:
        parsed = {}
    return str(parsed.get("message") or "supervisor accepted start request")


def start_ndu(
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> NduStartResult:
    """Ensure NDU is running, launching it through the configured mechanism if necessary."""
    timeout = float(timeout if timeout is not None else settings.ndu_start_timeout_seconds)
    poll_interval = float(
        poll_interval if poll_interval is not None else settings.ndu_poll_interval_seconds
    )
    t0 = time.monotonic()
    mode = launch_mode()
    if ndu_connected():
        return NduStartResult(True, True, False, True, mode, "NDU is already running")

    if not _start_lock.acquire(blocking=False):
        return NduStartResult(
            False, False, False, ndu_connected(), mode,
            "another NDU start request is already in progress",
            time.monotonic() - t0,
        )
    try:
        # Re-check after taking the lock (the other caller may have just finished starting it).
        if ndu_connected():
            return NduStartResult(True, True, False, True, mode, "NDU is already running")

        if mode == "unavailable":
            return NduStartResult(
                False, False, False, False, mode,
                "NDU is not running and no launch method is available. On native Windows the "
                "default install path is tried automatically; in Docker set "
                "HEIMDALL_NDU_SUPERVISOR_URL and run scripts/setup/ndu_supervisor.py on the "
                "Windows host (or set HEIMDALL_NDU_EXE_PATH).",
                time.monotonic() - t0,
            )

        try:
            if mode == "direct":
                exe = _resolve_exe_path()
                if not exe:
                    raise FileNotFoundError("NDU executable path could not be resolved")
                _launch_direct(exe)
                detail = f"launched {exe}"
            else:
                detail = _launch_via_supervisor()
        except Exception as exc:  # noqa: BLE001 - report launch failure cleanly to caller
            return NduStartResult(
                False, False, False, False, mode,
                f"failed to launch NDU ({type(exc).__name__}): {exc}",
                time.monotonic() - t0,
            )

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if ndu_connected(timeout=1.0):
                return NduStartResult(
                    True, False, True, True, mode, detail, time.monotonic() - t0
                )
            time.sleep(poll_interval)
        return NduStartResult(
            False, False, True, False, mode,
            f"launched but NDU did not become reachable within {timeout:.0f}s ({detail})",
            time.monotonic() - t0,
        )
    finally:
        _start_lock.release()


def auto_start_ndu_if_needed() -> NduStartResult | None:
    """Called from the app lifespan in a background thread; never raises."""
    try:
        if not settings.ndu_auto_start or ndu_connected():
            return None
        result = start_ndu()
        if result.ok:
            logger.info("NDU auto-start: %s", result.message)
        else:
            logger.warning("NDU auto-start failed: %s", result.message)
        return result
    except Exception as exc:  # noqa: BLE001 - startup must never crash on this
        logger.warning("NDU auto-start error: %s", exc)
        return None
