"""Probe the two installed clients with local model endpoints, without a GUI."""
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import io
import tempfile
import threading
from http.server import ThreadingHTTPServer

from recovery import LocalModel, CLI

MARKER = "switch-check-4192"


class Model(LocalModel):
    def do_POST(self):
        if "responses" not in self.path:
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if "messages" in self.path:
                self.server.received |= MARKER.encode() in raw
            self.rfile = io.BytesIO(raw)
            return super().do_POST()
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        history = json.dumps(data["input"])
        self.server.prompt_seen |= f"session={self.server.sid}" in history
        self.server.return_seen |= "Continue from there" in history and MARKER in history
        item = dict(type="function_call", id="fc_switch", call_id="call_switch",
                    namespace="mcp__recall", name="handoff", status="completed",
                    arguments=json.dumps(dict(provider="claude", session=self.server.sid)))
        if self.server.called:
            item = dict(type="message", role="assistant", id="msg_complete", status="completed",
                        content=[dict(type="output_text", text="Complete", annotations=[])])
        self.server.called = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in [dict(type="response.created", response=dict(id="resp_1")),
                      dict(type="response.output_item.done", output_index=0, item=item),
                      dict(type="response.completed", response=dict(id="resp_1", output=[item]))]:
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())


def main(base):
    repo = base / "repo"
    subprocess.run(["git", "init", "-q", repo], check=True)
    http = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    http.received = False
    http.repo = repo
    http.called = http.prompt_seen = http.return_seen = False
    threading.Thread(target=http.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{http.server_port}"
    codex = shutil.which("codex")
    claude = shutil.which("claude")
    env = dict(PATH=f"{base}:" + os.environ["PATH"], HOME=str(base), CODEX_HOME=str(base / "co"),
               RECALL_HOME=str(base / "state"), CLAUDE_CONFIG_DIR=str(base / "ch"),
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", ANTHROPIC_API_KEY="test",
               ANTHROPIC_BASE_URL=url, ENABLE_TOOL_SEARCH="false")
    opts = dict(cwd=repo, env=env, stdin=subprocess.DEVNULL, check=True, timeout=40)
    subprocess.run(CLI + ["register"], **opts)
    sessions = base / "co/sessions"
    sessions.mkdir(parents=True)
    records = [("session_meta", dict(id="original", cwd=str(repo))),
               ("response_item", dict(type="message", role="user", content=MARKER))]
    (sessions / "switch.jsonl").write_text("".join(json.dumps(dict(
        type=k, payload=p, timestamp="2025-01-01T10:00:00Z")) + "\n" for k, p in records))
    # Stub only the GUI launcher. Exercise the real project hook via claude -p.
    (base / "claude").write_text('#!/bin/sh\n[ "$1" = "--desktop" ]\n')
    (base / "claude").chmod(0o700)
    subprocess.run(CLI + ["claude", "."], **opts)
    (base / "co/config.toml").write_text(
        "[mcp_servers.recall]\nrequired=true\ndefault_tools_approval_mode='approve'\ncommand=" +
        json.dumps(CLI[0]) + "\nargs=" + json.dumps(CLI[1:] + ["mcp"]) +
        "\n[mcp_servers.recall.env]\nRECALL_HOME=" + json.dumps(env["RECALL_HOME"]) + "\n")
    subprocess.run([claude, "-p", "--strict-mcp-config", "--tools", "", "--", "Continue from there"], **opts)
    subprocess.run(CLI + ["scan"], **opts)
    db = sqlite3.connect(base / "state/memory.sqlite")
    assert not db.execute("SELECT * FROM pending_switch").fetchall()
    assert http.received, "Claude's initial model request lacked the saved task"
    http.sid = db.execute("SELECT session FROM events WHERE provider='claude' AND kind='user'").fetchone()[0]
    # Convert Codex's interactive invocation to exec while preserving the launch prompt.
    args = [codex, "exec", "--sandbox", "read-only", "-c", 'model_provider="fixture"', "-c",
            'model_providers.fixture={name="Fixture",base_url="' + url + '/v1",wire_api="responses"}']
    (base / "codex").write_text('#!/bin/sh\nexec ' + shlex.join(args) + ' "$@"\n')
    (base / "codex").chmod(0o700)
    subprocess.run(CLI + ["codex", ".", "--terminal"], **opts)
    assert http.prompt_seen and http.return_seen, "Codex did not recover Claude's session"
    http.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp).resolve())
