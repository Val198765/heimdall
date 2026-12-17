"""Small Windows-host helper so Heimdall (running in Docker/Linux) can start the Norgate Data
Updater (NDU) on the Windows host.

Run this on Windows (the backend venv's python works, or any Python 3.9+):

    backend\\.venv\\Scripts\\python.exe scripts\\setup\\ndu_supervisor.py

It listens on 127.0.0.1:38890 (not exposed to the LAN) and offers:
    GET  /health  -> {"ok": true, "ndu_connected": bool, "exe_exists": bool}
    POST /start   -> launches NDU if not already running, waits for its /status to answer

If you set HEIMDALL_NDU_SUPERVISOR_TOKEN on both this helper and the backend, POST /start
requires a matching X-Heimdall-Token header.  No shell is used; the executable path is fixed
from the --exe argument/default.

If the Docker container cannot reach the loopback-bound helper via host.docker.internal, pass
`--host 0.0.0.0` (only on a trusted network / with a token and firewall rules).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_EXE = r"C:\Program Files\Norgate Data Updater\bin\dataupdater.norgate.exe"
DEFAULT_NDU_STATUS_URL = "http://localhost:38889/api/v1/status"


def ndu_connected(url: str, timeout: float = 1.0) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "heimdall-ndu-supervisor"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200 and resp.read().decode(errors="replace").strip() == "OK"
    except Exception:
        return False


def launch_ndu(exe: str) -> None:
    kwargs = {
        "cwd": os.path.dirname(exe) or None,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    subprocess.Popen([exe], **kwargs)


def make_handler(config: dict):
    token = config.get("token") or ""

    class Handler(BaseHTTPRequestHandler):
        server_version = "HeimdallNduSupervisor/1.0"

        def _json(self, status: int, body: dict) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, fmt: str, *args) -> None:  # noqa: A003
            print(f"[ndu-supervisor] {self.address_string()} {fmt % args}", flush=True)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") != "/health":
                self._json(404, {"ok": False, "message": "not found"})
                return
            exe = config["exe"]
            self._json(
                200,
                {
                    "ok": True,
                    "ndu_connected": ndu_connected(config["status_url"]),
                    "exe": exe,
                    "exe_exists": os.path.exists(exe),
                },
            )

        def do_POST(self) -> None:  # noqa: N802
            if self.path.rstrip("/") != "/start":
                self._json(404, {"ok": False, "message": "not found"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if token and self.headers.get("X-Heimdall-Token") != token:
                self._json(401, {"ok": False, "message": "invalid supervisor token"})
                return
            exe = config["exe"]
            if ndu_connected(config["status_url"]):
                self._json(
                    200,
                    {"ok": True, "launched": False, "already_running": True,
                     "ndu_connected": True, "message": "NDU is already running"},
                )
                return
            if not os.path.exists(exe):
                self._json(
                    200,
                    {"ok": False, "launched": False, "already_running": False,
                     "ndu_connected": False, "message": f"NDU executable not found: {exe}"},
                )
                return
            try:
                launch_ndu(exe)
            except Exception as exc:  # noqa: BLE001
                self._json(
                    200,
                    {"ok": False, "launched": False, "already_running": False,
                     "ndu_connected": False, "message": f"launch failed: {type(exc).__name__}: {exc}"},
                )
                return
            wait = float(config["wait_seconds"])
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                if ndu_connected(config["status_url"]):
                    self._json(
                        200,
                        {"ok": True, "launched": True, "already_running": False,
                         "ndu_connected": True, "message": f"launched {exe}"},
                    )
                    return
                time.sleep(0.5)
            self._json(
                200,
                {"ok": False, "launched": True, "already_running": False,
                 "ndu_connected": False,
                 "message": f"launched {exe} but NDU did not answer within {wait:.0f}s"},
            )

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=38890)
    parser.add_argument("--exe", default=os.environ.get("HEIMDALL_NDU_EXE_PATH", DEFAULT_EXE))
    parser.add_argument(
        "--status-url",
        default=os.environ.get("HEIMDALL_NDU_STATUS_URL", DEFAULT_NDU_STATUS_URL),
    )
    parser.add_argument("--wait-seconds", type=float, default=45.0)
    parser.add_argument(
        "--token", default=os.environ.get("HEIMDALL_NDU_SUPERVISOR_TOKEN", "")
    )
    args = parser.parse_args()
    config = {
        "exe": args.exe,
        "status_url": args.status_url,
        "token": args.token,
        "wait_seconds": args.wait_seconds,
    }
    server = ThreadingHTTPServer((args.host, args.port), make_handler(config))
    print(
        f"[ndu-supervisor] listening on http://{args.host}:{args.port} "
        f"(exe={args.exe}, token={'set' if args.token else 'off'})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
