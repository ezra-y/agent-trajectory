#!/usr/bin/env python3
"""Live trajectory server: watch a session log, serve the viewer, answer Ask-AI.

Usage:
  python3 serve.py [--session <path>] [--host claude|codex|auto] [--cwd <dir>]
                   [--annotations <path>] [--port 7469] [--open]

Endpoints (all bound to 127.0.0.1 only):
  GET  /                → viewer with current data embedded (live mode on)
  GET  /api/trajectory  → {mtime, data, annotations} or {unchanged: true}
  POST /api/ask         → streams a local AI CLI's answer to a question
  GET  /export          → self-contained static HTML snapshot (download)

Ask-AI runs a CLI already installed on this machine — `claude -p` or
`codex exec` — so answers never require an API key of their own. Override with
$AGENT_TRAJECTORY_ASK_CMD (a shell template, `{q}` is replaced by the shell-
quoted question), e.g.:  AGENT_TRAJECTORY_ASK_CMD='ollama run llama3 {q}'

Zero dependencies: stdlib only, same as the parser.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import parse_trajectory as pt
from render import embed

HERE = Path(__file__).parent
ASK_TIMEOUT = 240


def detect_ask_cmd():
    """Return (argv-template builder, display name) or (None, None)."""
    custom = os.environ.get("AGENT_TRAJECTORY_ASK_CMD")
    if custom:
        return (lambda q: ["/bin/sh", "-c", custom.replace("{q}", shlex.quote(q))]), custom.split()[0]
    if shutil.which("claude"):
        return (lambda q: ["claude", "-p", q]), "claude"
    if shutil.which("codex"):
        return (lambda q: ["codex", "exec", q]), "codex"
    return None, None


class State:
    """Parsed-data cache keyed on log/annotation file mtimes."""

    def __init__(self, host, session_path, ann_path):
        self.host = host
        self.session_path = Path(session_path)
        self.ann_path = Path(ann_path) if ann_path else None
        self.lock = threading.Lock()
        self.mtime = 0
        self.data = None
        self.annotations = None

    def current_mtime(self):
        m = int(self.session_path.stat().st_mtime * 1000)
        if self.ann_path and self.ann_path.is_file():
            m = max(m, int(self.ann_path.stat().st_mtime * 1000))
        return m

    def snapshot(self):
        """Re-parse only when a source file changed."""
        with self.lock:
            m = self.current_mtime()
            if m != self.mtime or self.data is None:
                parse = pt.parse_claude if self.host == "claude" else pt.parse_codex
                self.data = pt.finalize(parse(self.session_path))
                self.annotations = None
                if self.ann_path and self.ann_path.is_file():
                    try:
                        self.annotations = json.loads(self.ann_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        self.annotations = None
                self.mtime = m
            return self.mtime, self.data, self.annotations


def build_page(state, live_cfg):
    html = (HERE / "template.html").read_text(encoding="utf-8")
    mtime, data, ann = state.snapshot()
    html = embed(html, "trajectory-data", data)
    html = embed(html, "annotations-data", ann)
    html = embed(html, "live-config", {**live_cfg, "mtime": mtime})
    return html


def make_handler(state, ask_builder, ask_name):
    live_cfg = {"live": True, "poll": 1500, "ask": ask_builder is not None, "ask_cli": ask_name}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quiet: one line, no per-poll spam
            if "/api/trajectory" not in (args[0] if args else ""):
                super().log_message(fmt, *args)

        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
            payload = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path == "/":
                page = build_page(state, live_cfg)
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path == "/api/trajectory":
                params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                known = int(params.get("mtime", 0) or 0)
                if state.current_mtime() == known:
                    self._send(200, {"unchanged": True})
                else:
                    mtime, data, ann = state.snapshot()
                    self._send(200, {"mtime": mtime, "data": data, "annotations": ann})
            elif path == "/export":
                html = (HERE / "template.html").read_text(encoding="utf-8")
                _, data, ann = state.snapshot()
                html = embed(html, "trajectory-data", data)
                html = embed(html, "annotations-data", ann)
                self._send(200, html.encode(), "text/html; charset=utf-8",
                           {"Content-Disposition": 'attachment; filename="agent-trajectory.html"'})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/api/ask":
                self._send(404, {"error": "not found"})
                return
            if ask_builder is None:
                self._send(503, {"error": "no AI CLI found (claude/codex) and no AGENT_TRAJECTORY_ASK_CMD"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                question = json.loads(self.rfile.read(length)).get("question", "").strip()
            except (json.JSONDecodeError, ValueError):
                question = ""
            if not question or len(question) > 8000:
                self._send(400, {"error": "bad question"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def chunk(b):
                self.wfile.write(f"{len(b):x}\r\n".encode() + b + b"\r\n")

            try:
                proc = subprocess.Popen(
                    ask_builder(question), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    cwd=str(state.session_path.parent),
                )
                try:
                    for line in iter(proc.stdout.readline, b""):
                        chunk(line)
                    proc.wait(timeout=ASK_TIMEOUT)
                finally:
                    if proc.poll() is None:
                        proc.kill()
            except (OSError, subprocess.TimeoutExpired) as err:
                chunk(f"\n(ask error: {err})\n".encode())
            self.wfile.write(b"0\r\n\r\n")

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", choices=["auto", "claude", "codex"], default="auto")
    ap.add_argument("--session", help="explicit session log path")
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--annotations", help="annotations JSON to serve alongside (re-read on change)")
    ap.add_argument("--port", type=int, default=7469)
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    args = ap.parse_args()

    session = args.session or os.environ.get("AGENT_TRAJECTORY_SESSION")
    if session:
        path = Path(session).expanduser()
        host = args.host
        if host == "auto":
            host = "codex" if path.name.startswith("rollout-") else "claude"
    else:
        host, path = pt.discover(args.host, args.cwd)
    if not path.is_file():
        raise SystemExit(f"Session log not found: {path}")

    state = State(host, path, args.annotations)
    ask_builder, ask_name = detect_ask_cmd()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state, ask_builder, ask_name))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"agent-trajectory live: {url}")
    print(f"  session: {path}")
    print(f"  ask-AI:  {ask_name or 'unavailable (install claude/codex CLI or set AGENT_TRAJECTORY_ASK_CMD)'}")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
