import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import sys
import time
import uuid

from .store import ADAPTERS, connect, current, save, scan

APP = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("RECALL_HOME", "~/Library/Application Support/TotalRecall")).expanduser().absolute()
COMMAND = [sys.executable, str(APP / "total_recall.py")]
HOOKS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd",
         "PreCompact", "PostCompact", "SubagentStart", "SubagentStop"]


def hooks(provider):
    names = HOOKS + (["StopFailure", "PostToolUseFailure"]
                     if provider == "claude" else ["Interrupt"])
    command = shlex.join(COMMAND + ["hook", provider])
    return {"hooks": {name: [{"hooks": [{"type": "command", "command": command}]}]
                      for name in names}}


def marker(db, provider):
    row = json.load(sys.stdin)
    sid, event = row["session_id"], row["hook_event_name"]
    from .store import root
    project = root(row["cwd"])
    if event not in hooks(provider)["hooks"] or not re.fullmatch(r"[\w.-]{1,160}", sid):
        return
    if db.execute("SELECT 1 FROM projects WHERE root=?", (project,)).fetchone():
        with db:
            save(db, project, provider, sid, datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                 uuid.uuid4().hex, ("lifecycle", event, ""))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["register", "scan", "watch", "mcp", "hook", "hooks", "plist"])
    parser.add_argument("provider", nargs="?", choices=list(ADAPTERS))
    args = parser.parse_args()
    if args.action in ("hook", "hooks") and not args.provider:
        parser.error("specify a provider")
    if args.action == "hooks":
        print(json.dumps(hooks(args.provider), indent=2))
        return
    if args.action == "plist":
        env = {k: os.environ[k] for k in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "RECALL_HOME",
                                           "RECALL_INTERVAL") if k in os.environ}
        sys.stdout.buffer.write(plistlib.dumps(dict(Label="local.total-recall",
            ProgramArguments=COMMAND + ["watch"], RunAtLoad=True, KeepAlive=True,
            EnvironmentVariables=env, ProcessType="Background", ThrottleInterval=10)))
        return
    db = connect(HOME)
    if args.action == "hook":
        marker(db, args.provider)
        print("{}")
    elif args.action == "register":
        project = current()
        with db:
            if db.execute("INSERT OR IGNORE INTO projects VALUES(?)", (project,)).rowcount:
                db.execute("DELETE FROM cursors")
        print(project)
    elif args.action == "mcp":
        project = current()
        if not db.execute("SELECT 1 FROM projects WHERE root=?", (project,)).fetchone():
            raise SystemExit("Unregistered checkout")
        from .server import server
        server(db, project).run()
    else:
        cache = {}
        while True:
            scan(db, cache)
            if args.action == "scan":
                break
            time.sleep(max(0.2, float(os.getenv("RECALL_INTERVAL", "2"))))


if __name__ == "__main__":
    main()
