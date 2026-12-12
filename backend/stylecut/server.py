"""Local job server for the Premiere panel (and the Bridge).

Transport: HTTP/JSON on 127.0.0.1 only, bearer token required. The port and
token are written to <stylecutRoot>/.backend/server.json (0600) so the panel can
read them with its filesystem permission. A file-queue fallback is provided for
environments where the panel cannot reach localhost:
  <root>/.backend/queue/inbox/<jobId>.json  ->  <root>/.backend/queue/outbox/<jobId>.json

Endpoints:
  GET  /health                      -> {"ok": true, "version": ...}
  GET  /jobs/types                  -> list of job types
  POST /jobs  {"type", "params"}    -> {"jobId"}
  GET  /jobs/<id>                   -> job status (state, progress, result|error)
  POST /jobs/<id>/cancel            -> cooperative cancellation
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from .util import atomic_write_json, new_id, now_iso, read_json
from .workflows import REGISTRY, Cancelled

log = logging.getLogger("stylecut.server")


class JobManager:
    def __init__(self, workers: int = 2, registry=None):
        self.registry = registry or REGISTRY
        self.jobs: dict[str, dict] = {}
        self.cancels: dict[str, threading.Event] = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="stylecut-job")

    def submit(self, job_type: str, params: dict, job_id: str | None = None) -> str:
        if job_type not in self.registry:
            raise KeyError(f"Unknown job type {job_type!r}")
        jid = job_id or new_id()
        ev = threading.Event()
        with self.lock:
            self.jobs[jid] = {"jobId": jid, "type": job_type, "state": "queued", "progress": 0.0,
                              "createdAt": now_iso(), "result": None, "error": None}
            self.cancels[jid] = ev
        self.pool.submit(self._run, jid, job_type, params, ev)
        return jid

    def _run(self, jid, job_type, params, ev):
        def progress(v):
            with self.lock:
                self.jobs[jid]["progress"] = round(float(v), 4)
        with self.lock:
            if ev.is_set():
                self.jobs[jid]["state"] = "cancelled"
                return
            self.jobs[jid]["state"] = "running"
            self.jobs[jid]["startedAt"] = now_iso()
        try:
            result = self.registry[job_type](params, progress=progress, cancel=ev)
            with self.lock:
                self.jobs[jid].update(state="succeeded", progress=1.0, result=result, finishedAt=now_iso())
        except Cancelled:
            with self.lock:
                self.jobs[jid].update(state="cancelled", finishedAt=now_iso())
        except Exception as e:  # report every failure to the caller
            log.exception("job %s failed", jid)
            with self.lock:
                self.jobs[jid].update(state="failed", error={"message": str(e), "kind": type(e).__name__,
                                                             "trace": traceback.format_exc(limit=5)},
                                      finishedAt=now_iso())

    def get(self, jid: str) -> dict | None:
        with self.lock:
            j = self.jobs.get(jid)
            return dict(j) if j else None

    def cancel(self, jid: str) -> bool:
        ev = self.cancels.get(jid)
        if not ev:
            return False
        ev.set()
        return True

    def wait(self, jid: str, timeout: float = 600) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            j = self.get(jid)
            if j and j["state"] in ("succeeded", "failed", "cancelled"):
                return j
            time.sleep(0.05)
        raise TimeoutError(jid)


def make_handler(manager: JobManager, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"StyleCutBackend/{__version__}"

        def log_message(self, fmt, *args):
            log.info("%s - %s", self.address_string(), fmt % args)

        def _send(self, code: int, body: dict):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authed(self) -> bool:
            if self.path == "/health":
                return True
            got = self.headers.get("Authorization", "")
            if secrets.compare_digest(got, f"Bearer {token}"):
                return True
            self._send(401, {"error": "unauthorized"})
            return False

        def do_GET(self):
            if not self._authed():
                return
            if self.path == "/health":
                return self._send(200, {"ok": True, "version": __version__})
            if self.path == "/jobs/types":
                return self._send(200, {"types": sorted(manager.registry)})
            if self.path.startswith("/jobs/"):
                j = manager.get(self.path.split("/")[2])
                return self._send(200, j) if j else self._send(404, {"error": "no such job"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authed():
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > 50 * 1024 * 1024:
                return self._send(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "invalid JSON"})
            if self.path == "/jobs":
                try:
                    jid = manager.submit(body["type"], body.get("params") or {})
                except KeyError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(202, {"jobId": jid})
            parts = self.path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "cancel":
                return self._send(200, {"cancelled": manager.cancel(parts[1])})
            self._send(404, {"error": "not found"})

    return Handler


def default_root() -> Path:
    return Path(os.environ.get("STYLECUT_ROOT", Path.home() / "StyleCut"))


def write_server_info(root: Path, port: int, token: str) -> Path:
    path = root / ".backend" / "server.json"
    atomic_write_json(path, {"host": "127.0.0.1", "port": port, "token": token, "pid": os.getpid(),
                             "startedAt": now_iso(), "version": __version__})
    os.chmod(path, 0o600)
    return path


class FileQueue(threading.Thread):
    """Polls inbox/ for job files; writes final job state to outbox/."""

    def __init__(self, root: Path, manager: JobManager, interval: float = 0.1):
        super().__init__(daemon=True, name="stylecut-filequeue")
        self.inbox = root / ".backend" / "queue" / "inbox"
        self.outbox = root / ".backend" / "queue" / "outbox"
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.outbox.mkdir(parents=True, exist_ok=True)
        self.manager = manager
        self.interval = interval
        self.pending: set[str] = set()
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            for f in sorted(self.inbox.glob("*.json")):
                try:
                    req = read_json(f)
                except (json.JSONDecodeError, OSError):
                    continue  # still being written
                jid = req.get("jobId") or f.stem
                f.unlink(missing_ok=True)
                try:
                    if req.get("cancel"):
                        self.manager.cancel(jid)
                        continue
                    self.manager.submit(req["type"], req.get("params") or {}, job_id=jid)
                    self.pending.add(jid)
                except KeyError as e:
                    atomic_write_json(self.outbox / f"{jid}.json", {"jobId": jid, "state": "failed",
                                                                     "error": {"message": str(e)}})
            for jid in list(self.pending):
                j = self.manager.get(jid)
                if j:
                    atomic_write_json(self.outbox / f"{jid}.json", j)
                    if j["state"] in ("succeeded", "failed", "cancelled"):
                        self.pending.discard(jid)
            self.stop.wait(self.interval)


def serve(root: Path | None = None, port: int = 47820, workers: int = 2, file_queue: bool = True,
          supervise: bool = True):
    root = root or default_root()
    token = secrets.token_urlsafe(32)
    manager = JobManager(workers=workers)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(manager, token))
    actual = httpd.server_address[1]
    info = write_server_info(root, actual, token)
    fq = None
    if file_queue:
        fq = FileQueue(root, manager)
        fq.start()
    if supervise and os.environ.get("STYLECUT_SUPERVISOR", "1") != "0":
        from .supervisor import Supervisor
        Supervisor(root).start()   # watches every UI Assist run (docs/SUPERVISOR.md)
    if os.environ.get("STYLECUT_HANDS", "1") != "0":
        from .stepagent import StepAgent
        StepAgent(root).start()    # Claude does every UI Assist step (stepagent.py)
    log.info("StyleCut backend listening on 127.0.0.1:%s (info: %s)", actual, info)
    return httpd, manager, fq
