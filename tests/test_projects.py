import os
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from recall.projects import discover, manage, resolve
from recall.store import connect, save

CMD = ["/opt/local/python", "/app/total_recall.py"]


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"),
                         CLAUDE_CONFIG_DIR=str(home / ".claude"))
        env.start()
        self.addCleanup(env.stop)
        (home / "Applications/Claude.app").mkdir(parents=True)
        client = patch("recall.switch.shutil.which", return_value="/test/client")
        client.start()
        self.addCleanup(client.stop)
        self.db = connect(home / "state")
        self.addCleanup(self.db.close)
        self.repo = home / "story project"
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        (home / ".codex").mkdir()
        (home / ".codex/.codex-global-state.json").write_text(json.dumps(
            {"local-projects": {"one": {"rootPaths": [str(self.repo)]}}}))
        (home / ".claude.json").write_text(json.dumps({"projects": {str(self.repo): {
            "mcpServers": {"recall": {"command": CMD[0], "args": CMD[1:] + ["mcp"]}}}}}))
        self.cfg = self.repo / ".codex/config.toml"
        self.cfg.parent.mkdir()

    def test_share_open_off(self):
        self.cfg.write_text('# original\nmodel = "test"\n')
        for _ in range(2):
            manage(self.db, "share", ["story"], CMD)
        self.assertTrue(self.cfg.read_text().startswith("# original"))
        self.assertEqual(self.cfg.read_text().count("[mcp_servers.recall]"), 1)
        self.assertEqual(subprocess.check_output(["git", "status", "--short"], cwd=self.repo), b"")
        with patch("recall.projects.subprocess.run") as run:
            manage(self.db, "claude", ["story"], CMD)
            run.assert_called_once_with(["claude", "--desktop"], cwd=self.repo, check=True)
        manage(self.db, "off", ["story"], CMD)
        save(self.db, str(self.repo), "claude", "s", "now", "key", ("user", "hidden", ""))
        self.assertFalse(self.db.execute("SELECT * FROM events").fetchall())
        with self.assertRaises(ValueError):
            manage(self.db, "claude", ["story"], CMD)

    def test_conflicts_and_ambiguity(self):
        known = discover(self.db)
        self.assertEqual(known, [self.repo])
        with self.assertRaises(ValueError):
            resolve("story", known + [self.repo.parent / "story-two"])
        original = '[mcp_servers.recall]\ncommand="other"'
        self.cfg.write_text(original)
        with self.assertRaises(ValueError):
            manage(self.db, "share", ["story"], CMD)
        self.assertEqual(self.cfg.read_text(), original)
        self.assertFalse(self.db.execute("SELECT * FROM projects").fetchall())

    def seed(self, provider, sid, kind="user", body="private task"):
        with self.db:
            save(self.db, str(self.repo), provider, sid, "2026-01-01", sid, (kind, body, ""))

    def test_one_shot(self):
        from recall.switch import install_startup, startup
        from recall.__main__ import marker
        from io import StringIO
        manage(self.db, "share", ["story"], CMD)
        self.seed("codex", "one")
        self.seed("codex", "two", body="unique request")
        self.seed("codex", "empty", kind="tool")
        cfg = self.repo / ".claude/settings.local.json"
        cfg.parent.mkdir()
        cfg.write_text('{"permissions":{"allow":[]},"hooks":{"SessionStart":[]}}')
        install_startup(self.repo, CMD)
        with patch("recall.switch.subprocess.run"):
            manage(self.db, "claude", ["story"], CMD)
        config = json.loads(cfg.read_text())
        self.assertIn("permissions", config)
        self.assertEqual(len(config["hooks"]["SessionStart"]), 1)
        self.assertEqual(startup(self.db, str(self.repo.parent), "dest", "now"), {})
        event = dict(session_id="dest", hook_event_name="SessionStart", cwd=str(self.repo))
        def fire(source):
            with patch("sys.stdin", StringIO(json.dumps(dict(event, source=source)))):
                return marker(self.db, "claude")
        self.assertIsNone(fire("resume"))
        context = fire("startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("unique request", context)
        self.assertIn("session=two", context)
        self.assertNotIn("private task", context)
        self.assertEqual(fire("startup"), {})
        for reason in ("expired", "failed", "off"):
            with patch("recall.switch.subprocess.run") as run:
                if reason == "failed":
                    run.side_effect = OSError("no launcher")
                    with self.assertRaises(OSError):
                        manage(self.db, "claude", ["story"], CMD)
                else:
                    manage(self.db, "claude", ["story"], CMD)
                    if reason == "off":
                        manage(self.db, "off", ["story"], CMD)
                    else:
                        self.db.execute("UPDATE pending_switch SET expires=0")
            self.assertFalse(startup(self.db, str(self.repo), "dest", "now"))

    def test_terminal_switches(self):
        manage(self.db, "share", ["story"], CMD)
        self.seed("codex", "from-codex")
        self.seed("claude", "from-claude")
        for action, source in [("claude", "codex"), ("codex", "claude")]:
            with patch("recall.switch.subprocess.run") as run:
                manage(self.db, action, ["story"], CMD, terminal=True)
                args = run.call_args.args[0]
                self.assertIn("session=from-" + source, args[1])
                self.assertNotIn("private task", str(args))
                self.assertEqual(run.call_args.kwargs["cwd"], self.repo)

    def test_codex_desktop(self):
        from urllib.parse import parse_qs, urlsplit
        from recall.switch import prompt
        manage(self.db, "share", ["story"], CMD)

        def open_chat():
            with patch("recall.switch.subprocess.run") as run:
                manage(self.db, "codex", ["story"], CMD)
            run.assert_called_once()
            args = run.call_args.args[0]
            self.assertEqual(args[:-1], ["/usr/bin/open", "-b", "com.openai.codex"])
            url = urlsplit(args[-1])
            self.assertEqual((url.scheme, url.netloc), ("codex", "new"))
            self.assertNotIn(" ", args[-1])
            return parse_qs(url.query)

        self.seed("codex", "wrong-provider")
        self.assertEqual(open_chat(), {"path": [str(self.repo)]})
        self.seed("claude", "older")
        self.seed("claude", "latest")
        self.seed("claude", "empty", kind="lifecycle")
        with self.db:
            save(self.db, "/other", "claude", "unshared", "later", "id", ("user", "private", ""))
        self.assertEqual(open_chat(), {"path": [str(self.repo)], "prompt": [prompt("claude", "latest")]})
        manage(self.db, "off", ["story"], CMD)
        with patch("recall.switch.subprocess.run") as run, self.assertRaises(ValueError):
            manage(self.db, "codex", ["story"], CMD)
        run.assert_not_called()
