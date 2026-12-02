"""A fake OpenAI-compatible chat endpoint on 127.0.0.1, so no test needs a real model (ADR-0045)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional

Reply = Callable[[List[Dict[str, str]]], str]


class FakeModelServer:
    """Answers `POST <base>/chat/completions` with `reply(messages)`. Keeps every request body it got.
    `status` makes it answer with that HTTP status instead; `redirect_to` makes it answer 307 to that URL."""

    def __init__(self, reply: Reply = lambda messages: "done", status: int = 200,
                 redirect_to: Optional[str] = None) -> None:
        self.reply, self.status, self.redirect_to = reply, status, redirect_to
        self.requests: List[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server's naming
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
                fake.requests.append({"path": self.path, "body": body})
                if fake.redirect_to is not None:
                    self.send_response(307)
                    self.send_header("Location", fake.redirect_to)
                    self.end_headers()
                    return
                if fake.status != 200:
                    self.send_response(fake.status)
                    self.end_headers()
                    return
                content = fake.reply(body["messages"])
                data = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data.encode("utf-8"))

            def log_message(self, *args):  # keep test output quiet
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def __enter__(self) -> "FakeModelServer":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()


def write_claude_session(projects, session_id, start, texts):
    """A Claude Code transcript under `projects`: a typed (human) prompt, then `texts` as
    alternating agent and user messages, one minute apart, starting with the agent."""
    from datetime import timedelta
    from pathlib import Path

    folder = Path(projects) / "-home-user-src-app"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = lambda i: (start + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    base = {"sessionId": session_id, "cwd": "/home/user/src/app", "entrypoint": "cli"}
    lines = [dict(base, type="user", timestamp=stamp(0), promptSource="typed",
                  message={"role": "user", "content": "Start the task."})]
    for i, text in enumerate(texts, 1):
        role = "assistant" if i % 2 else "user"
        line = dict(base, type=role, timestamp=stamp(i), message={"role": role, "content": text})
        if role == "assistant":
            line["message"] = {"id": f"m{i}", "role": role, "content": [{"type": "text", "text": text}]}
        else:
            line["promptSource"] = "typed"
        lines.append(line)
    (folder / f"{session_id}.jsonl").write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
