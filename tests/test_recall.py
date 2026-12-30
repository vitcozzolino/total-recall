import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from recall.store import connect, scan, redact

SCRIPT = str(Path(__file__).resolve().parents[1] / "total_recall.py")
TS = "2026-03-04T10:00:00Z"


def record(kind, **payload):
    return json.dumps(dict(type=kind, timestamp=TS, payload=payload)).encode() + b"\n"


def message(text):
    return record("response_item", type="message", role="user",
                  content=[dict(type="input_text", text=text)])


class Recall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.a, self.b, self.c = [base / name / "same" for name in "abc"]
        self.state = base / "state"
        self.env = dict(RECALL_HOME=str(self.state), CODEX_HOME=str(base), CLAUDE_CONFIG_DIR=str(base))
        env = patch.dict(os.environ, self.env)
        env.start()
        self.addCleanup(env.stop)
        self.db = connect(self.state)
        self.addCleanup(lambda: self.db.close())
        for project in (self.a, self.b, self.c):
            subprocess.run(["git", "init", "-q", project], check=True)
            if project != self.c:
                self.db.execute("INSERT INTO projects VALUES(?)", (str(project),))
        self.db.commit()
        self.co = base / "sessions/rollout.jsonl"
        self.ch = base / "projects/session.jsonl"
        self.co.parent.mkdir()
        self.ch.parent.mkdir()
        self.meta = record("session_meta", cwd=str(self.a / "src"), id="s")

    def bodies(self):
        return [r[0] for r in self.db.execute("SELECT body FROM events ORDER BY id")]

    def test_partial_restart_replay_replace(self):
        self.assertEqual(self.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        partial = message("next")
        self.co.write_bytes(self.meta + message("first") + b"bad\n" + partial[:-2])
        scan(self.db)
        self.assertEqual(self.bodies(), ["session_start", "first"])
        self.db.close()
        self.db = connect(self.state)
        with self.co.open("ab") as f:
            f.write(partial[-2:])
        scan(self.db)
        scan(self.db)
        self.co.with_name("copy.jsonl").write_bytes(self.co.read_bytes())
        scan(self.db)
        self.co.write_bytes(self.meta + message("other"))
        scan(self.db)
        self.assertEqual(self.bodies(), ["session_start", "first", "next", "other"])

    def test_claude_blocks_and_redaction(self):
        row = dict(type="assistant", uuid="one", sessionId="s", cwd=str(self.a), timestamp=TS,
                   message=dict(content=[dict(type="thinking", thinking="hidden"),
                       dict(type="text", text="working"),
                       dict(type="tool_use", name="Run", id="x", input={"api_key": "sensitive"})]))
        result = dict(row, type="user", uuid="two", message=dict(content=[
            dict(type="tool_result", tool_use_id="x", content=[dict(type="text", text="ok")])]))
        self.ch.write_text("".join(json.dumps(r) + "\n" for r in [row, row, result]))
        scan(self.db)
        self.assertEqual(self.bodies(), ["working", 'Run {"api_key": [REDACTED]}', "ok"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM events WHERE call_id='x'").fetchone()[0], 2)
        for file in self.state.glob("memory.sqlite*"):
            self.assertNotIn(b"sensitive", file.read_bytes())
        for value in ["Bearer sensitive", "sk-proj-sensitive", "https://a:sensitive@host",
                      "SECRET='sensitive'", "-----BEGIN PRIVATE KEY-----\nsensitive"]:
            self.assertNotIn("sensitive", redact(value))

    def test_isolation(self):
        self.co.write_bytes(self.meta + message("alpha") +
            record("turn_context", cwd=str(self.b)) + message("bravo") +
            record("turn_context", cwd=str(self.c)) + message("charlie"))
        scan(self.db)
        self.assertNotIn("charlie", self.bodies())
        result = subprocess.run([sys.executable, SCRIPT, "mcp"], cwd=self.c,
                                stdin=subprocess.DEVNULL, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Unregistered", result.stderr)
        asyncio.run(self.read_tools())

    async def read_tools(self):
        params = StdioServerParameters(command=sys.executable, args=[SCRIPT, "mcp"],
                                       cwd=self.a, env=self.env)
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            for tool, args in [
                ("sessions", {}), ("recent_events", {}), ("search", {"query": "bravo"}),
                ("event_detail", {"event_id": 3}), ("project_context", {}),
                ("handoff", {"provider": "codex"}),
                ("session_history", {"provider": "codex", "session": "s"}),
            ]:
                result = await client.call_tool(tool, args)
                self.assertFalse(result.isError, result)
                data = result.model_dump_json()
                self.assertNotIn("bravo", data)
                if tool in ("handoff", "session_history", "recent_events"):
                    self.assertIn("alpha", data)
            with self.db:
                self.db.execute("DELETE FROM projects WHERE root=?", (str(self.a),))
            result = await client.call_tool("handoff", {})
            self.assertTrue(result.isError)
            self.assertNotIn("alpha", result.model_dump_json())
