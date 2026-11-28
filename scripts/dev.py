"""Start the ClaimGraph API and web UI together; press Ctrl+C to stop both.

    python scripts/dev.py
    python scripts/dev.py --api-port 8001 --ui-port 5174

The API runs without auto-reload by default because uvicorn's reloader can stop
restarting its worker on some Windows setups; restart this script after
backend changes, or pass --reload to try it. The UI reloads on its own.
"""
import argparse
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def relay(name: str, process: subprocess.Popen) -> None:
    """Copy a server's output to this console. It must never stop reading: a full pipe
    would block the server mid-investigation."""
    for line in iter(process.stdout.readline, ""):
        try:
            sys.stdout.write(f"[{name}] {line}")
            sys.stdout.flush()
        except (UnicodeError, OSError, ValueError):
            pass


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        # npm starts Vite as a child process; stop the whole tree.
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
    else:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--ui-port", type=int, default=5173)
    parser.add_argument("--reload", action="store_true", help="auto-reload the API on code changes")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    busy = [port for port in (args.api_port, args.ui_port) if port_in_use(port)]
    if busy:
        print(f"Port {', '.join(map(str, busy))} is already in use. Stop the running server first, or pick other "
              "ports with --api-port and --ui-port.")
        return 1

    origins = f"http://127.0.0.1:{args.ui_port},http://localhost:{args.ui_port}"
    api_env = {**os.environ, "CLAIMGRAPH_CORS_ORIGINS": os.environ.get("CLAIMGRAPH_CORS_ORIGINS", origins),
               "PYTHONIOENCODING": "utf-8"}
    ui_env = {**os.environ, "VITE_CLAIMGRAPH_API_URL": f"http://127.0.0.1:{args.api_port}"}
    api_cmd = [sys.executable, "-m", "uvicorn", "claimgraph.api:app", "--host", "127.0.0.1", "--port", str(args.api_port)]
    if args.reload:
        api_cmd += ["--reload", "--reload-dir", "claimgraph"]
    npm = "npm.cmd" if os.name == "nt" else "npm"
    ui_cmd = [npm, "run", "dev", "--", "--port", str(args.ui_port)]

    options = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, "bufsize": 1,
               "encoding": "utf-8", "errors": "replace"}
    api = subprocess.Popen(api_cmd, cwd=ROOT, env=api_env, **options)
    ui = subprocess.Popen(ui_cmd, cwd=ROOT / "frontend", env=ui_env, **options)
    for name, process in (("api", api), ("ui", ui)):
        threading.Thread(target=relay, args=(name, process), daemon=True).start()
    print(f"ClaimGraph API on http://127.0.0.1:{args.api_port}, UI on http://127.0.0.1:{args.ui_port}. Ctrl+C stops both.")
    try:
        while api.poll() is None and ui.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop(ui)
        stop(api)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
