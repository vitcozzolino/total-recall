import json
import os
from pathlib import Path
import plistlib
import shlex
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from recall.store import connect, save
from recall.uninstall import uninstall, LABEL


class RemovalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(home))
        env.start()
        self.addCleanup(env.stop)
        self.state = home / "Library/Application Support/TotalRecall"
        self.app = home / ".local/share/total-recall"
        self.launcher = home / ".local/bin/recall"
        self.plist = home / f"Library/LaunchAgents/{LABEL}.plist"
        self.repo = home / "project"
        for folder in (self.app / ".venv", self.app / "recall", self.app / "docs",
                       self.launcher.parent, self.plist.parent, self.repo / ".codex",
                       self.repo / ".claude"):
            folder.mkdir(parents=True)
        self.launcher.write_text("#!/bin/bash\n# Total Recall launcher\n")
        (self.app / "pyproject.toml").write_text('[project]\nname="total-recall-local"')
        python = str(self.app / ".venv/bin/python")
        cmd = [python, str(self.app / "total_recall.py")]
        self.plist.write_bytes(plistlib.dumps(dict(Label=LABEL, ProgramArguments=cmd + ["watch"])))
        self.cfg = self.repo / ".codex/config.toml"
        self.cfg.write_text('# my config\nmodel = "test"\n\n[mcp_servers.recall]\ncommand = ' +
                            json.dumps(python) + '\nargs = ' + json.dumps(cmd[1:] + ["mcp"]) +
                            '\n[unrelated]\nactive=true\n')
        self.profile = home / ".claude.json"
        self.profile.write_text(json.dumps({"projects": {str(self.repo): {"mcpServers": {
            "recall": {"command": python, "args": cmd[1:] + ["mcp"]}, "another": {"command": "keep"}}}}}))
        self.hooks = self.repo / ".claude/settings.local.json"
        self.hooks.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"command": shlex.join(cmd + ["hook", "claude"])}, {"command": "keep"}]}]}}))
        db = connect(self.state)
        with db:
            db.execute("INSERT INTO projects VALUES(?)", (str(self.repo),))
            save(db, str(self.repo), "codex", "one", "now", "key", ("user", "saved", ""))
        db.close()

    @patch("recall.uninstall.subprocess.run")
    def test_preview_then_remove(self, run):
        run.return_value.returncode = 0
        uninstall(self.state, True)
        run.assert_not_called()
        self.assertTrue(self.launcher.exists())
        self.assertIn("mcp_servers.recall", self.cfg.read_text())
        uninstall(self.state, False)
        run.assert_called_with(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], check=True)
        self.assertFalse(any(p.exists() for p in (self.app, self.launcher, self.plist)))
        self.assertEqual(self.cfg.read_text(), '# my config\nmodel = "test"\n\n[unrelated]\nactive=true\n')
        self.assertEqual(json.loads(self.hooks.read_text())["hooks"]["SessionStart"][0]["hooks"],
                         [{"command": "keep"}])
        self.assertEqual(json.loads(self.profile.read_text())["projects"][str(self.repo)]["mcpServers"],
                         {"another": {"command": "keep"}})
        db = sqlite3.connect(self.state / "memory.sqlite")
        self.assertEqual(db.execute("SELECT body FROM events").fetchone()[0], "saved")
        self.assertFalse(db.execute("SELECT root FROM projects").fetchall())
        db.close()

    @patch("recall.uninstall.subprocess.run")
    def test_foreign_service(self, run):
        self.plist.write_bytes(plistlib.dumps(dict(Label="other")))
        with self.assertRaises(ValueError):
            uninstall(self.state, False)
        run.assert_not_called()
        self.assertTrue(self.launcher.exists())

    def test_missing_client_stops_before_writing(self):
        env = dict(HOME=str(self.home / "empty"), PATH="/usr/bin:/bin")
        result = subprocess.run(["/bin/bash", "install.sh"], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Install Claude Code", result.stderr)
        self.assertFalse((self.home / "empty").exists())
