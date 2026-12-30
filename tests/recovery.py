"""Opt-in real CLI integration test. Only scripted loopback model responses."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time

APP = Path(__file__).resolve().parents[1]
PYTHON = sys.executable
CLI = [PYTHON, str(APP / "total_recall.py")]
TASK = "Finish add.py by returning a + b in add(a, b). Include comment plum927."
OUTPUT = "def add(a, b):\n    return a + b  # plum927\n"


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "responses" in self.path:
            if self.server.started < 2:
                self.server.started += 1
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                patch = "*** Begin Patch\n*** Add File: test_add.py\n+from add import add\n+assert add(1, 2) == 3\n*** End Patch"
                item = dict(type="custom_tool_call", id="ctc_1", call_id="call_1",
                            name="apply_patch", input=patch, status="completed")
                if self.server.started == 1:
                    item = dict(type="function_call", id="fc_1", call_id="call_context",
                                namespace="mcp__recall", name="project_context", arguments="{}", status="completed")
                else:
                    self.server.context_ok = str(self.server.repo) in str(data["input"][-1])
                for event in [
                    dict(type="response.created", response=dict(id="resp_1")),
                    dict(type="response.output_item.done", output_index=0, item=item),
                    dict(type="response.completed", response=dict(id="resp_1", output=[item])),
                ]:
                    self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                return
            self.server.waiting.set()
            self.server.done.wait(60)
            return
        if "messages" not in self.path:
            self.send_error(404)
            return
        tools = [t["name"] for t in data.get("tools", [])]
        history = json.dumps(data.get("messages"))
        name = next((t for t in tools if t.endswith("__handoff")), None)
        print("Claude request", name, "recovered", "plum927" in history, flush=True)
        if name and "plum927" not in history and "toolu_recall" not in history:
            block = dict(type="tool_use", id="toolu_recall", name=name, input={"provider": "codex"})
        elif "plum927" in history and "toolu_write" not in history:
            block = dict(type="tool_use", id="toolu_write", name="Write",
                         input={"file_path": str(self.server.repo / "add.py"), "content": OUTPUT})
        else:
            block = dict(type="text", text="Done")
        reason = "tool_use" if block["type"] == "tool_use" else "end_turn"
        msg = dict(id="msg_" + str(time.time_ns()), type="message", role="assistant",
                   model=data["model"], content=[], stop_reason=None, stop_sequence=None,
                   usage=dict(input_tokens=20, output_tokens=1))
        self.send_response(200)
        if not data.get("stream"):
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(dict(msg, content=[block], stop_reason=reason)).encode())
            return
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(kind, **fields):
            payload = json.dumps(dict(type=kind, **fields))
            self.wfile.write(f"event: {kind}\ndata: {payload}\n\n".encode())

        event("message_start", message=msg)
        if reason == "tool_use":
            event("content_block_start", index=0, content_block=dict(block, input={}))
            event("content_block_delta", index=0, delta=dict(type="input_json_delta",
                                                             partial_json=json.dumps(block["input"])))
        else:
            event("content_block_start", index=0, content_block=dict(type="text", text=""))
            event("content_block_delta", index=0, delta=block)
        event("content_block_stop", index=0)
        event("message_delta", delta=dict(stop_reason=reason, stop_sequence=None), usage=dict(output_tokens=20))
        event("message_stop")


def run(base):
    repo = base / "repo"
    subprocess.run(["git", "init", "-q", repo], check=True)
    http = ThreadingHTTPServer(("127.0.0.1", 0), LocalModel)
    http.started = 0
    http.repo = repo
    http.waiting = threading.Event()
    http.done = threading.Event()
    threading.Thread(target=http.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{http.server_port}"
    env = dict(PATH=os.environ["PATH"], HOME=str(base), CODEX_HOME=str(base / "co"),
               RECALL_HOME=str(base / "state"), CLAUDE_CONFIG_DIR=str(base / "ch"),
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", ANTHROPIC_API_KEY="test",
               ANTHROPIC_BASE_URL=url, ENABLE_TOOL_SEARCH="false", RECALL_INTERVAL="0.25")
    opts = dict(cwd=repo, env=env, stdin=subprocess.DEVNULL)
    subprocess.run(CLI + ["register"], **opts, check=True)
    for provider, folder, file in [("codex", "co", "hooks.json"), ("claude", "ch", "settings.json")]:
        (base / folder).mkdir()
        (base / folder / file).write_bytes(subprocess.check_output(CLI + ["hooks", provider], **opts))
    watcher = subprocess.Popen(CLI + ["watch"], **opts)
    try:
        # Trust applies only to our generated hooks in these fresh temporary directories.
        (base / "co/config.toml").write_text(
            "[mcp_servers.recall]\nrequired = true\ndefault_tools_approval_mode = 'approve'\ncommand = " + json.dumps(PYTHON) +
            "\nargs = " + json.dumps(CLI[1:] + ["mcp"]) + "\n[mcp_servers.recall.env]\nRECALL_HOME = " +
            json.dumps(env["RECALL_HOME"]) + "\n")
        agent = subprocess.Popen(["codex", "exec", "--disable", "mcp_lazy_stdio_startup", "--sandbox", "workspace-write", "--dangerously-bypass-hook-trust",
            "-c", 'model_provider="fixture"', "-c",
            'model_providers.fixture={name="Fixture",base_url="' + url + '/v1",wire_api="responses"}',
            TASK], **opts, start_new_session=True)
        try:
            assert http.waiting.wait(45), "Codex did not reach local endpoint"
            time.sleep(1)
        finally:
            if agent.poll() is None:
                os.killpg(agent.pid, signal.SIGKILL)
            agent.wait()
            http.done.set()
        assert agent.returncode == -signal.SIGKILL
        time.sleep(1)
    finally:
        watcher.terminate()
        watcher.wait()
    import sqlite3
    db = sqlite3.connect(base / "state/memory.sqlite")
    assert db.execute("SELECT count(*) FROM events WHERE body=?", (TASK,)).fetchone()[0] == 1
    assert http.context_ok, "Codex could not read project_context"
    assert (repo / "test_add.py").is_file()
    assert db.execute("SELECT count(*) FROM events WHERE kind='tool' AND body LIKE '%test_add.py%'").fetchone()[0]
    config = {"mcpServers": {"recall": {"command": PYTHON, "args": CLI[1:] + ["mcp"],
                                         "env": {"RECALL_HOME": env["RECALL_HOME"]}}}}
    subprocess.run(["claude", "-p", "--strict-mcp-config", "--mcp-config", json.dumps(config),
                    "--allowedTools", "mcp__recall__handoff", "Write", "--",
                    "Resume the last Codex task using recall."], **opts, timeout=50, check=True)
    subprocess.run(CLI + ["scan"], **opts, check=True)
    for provider in ("codex", "claude"):
        markers = {r[0] for r in db.execute("SELECT body FROM events WHERE provider=? AND kind='lifecycle'", (provider,))}
        print(provider, sorted(markers))
        assert {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"} <= markers
    assert (repo / "add.py").read_text() == OUTPUT
    assert db.execute("SELECT count(*) FROM events WHERE provider='claude' AND kind='result' AND body LIKE '%plum927%'").fetchone()[0]
    subprocess.run([PYTHON, "test_add.py"], **opts, check=True)
    http.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp).resolve())
