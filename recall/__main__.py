import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import sys
import subprocess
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
            ts = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            save(db, project, provider, sid, ts,
                 uuid.uuid4().hex, ("lifecycle", event, ""))
            if provider == "claude" and event == "SessionStart" and row.get("source") == "startup":
                from .switch import startup
                return startup(db, project, sid, ts)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="recall", description="Show monitored projects and shared memory.")
    actions = parser.add_subparsers(dest="action")
    for action, help_text in (("share", "Enable both clients and index earlier sessions"),
                              ("check", "Test local MCP retrieval without a model or screen access"),
                              ("off", "Pause capture and deny access, keeping history"),
                              ("back", "Open Codex Desktop with the latest Claude handoff"),
                              ("open", "Continue the latest Codex task in Claude Desktop")):
        sub = actions.add_parser(action, help=help_text)
        if action in ("open", "back"):
            sub.add_argument("--terminal", action="store_true", help="Use the interactive CLI and submit the prompt")
        if action == "open":
            sub.add_argument("--codex", action="store_true", help="Switch back to Codex Desktop")
        sub.add_argument("projects", nargs="*", metavar="NAME", help="Project name or path (default: here)")
    actions.add_parser("status", aliases=["list"], help="List projects and saved session counts")
    remove = actions.add_parser("uninstall", help="Remove Recall and keep your saved history")
    remove.add_argument("--dry-run", action="store_true", help="Show what would change")
    for action in ("register", "scan", "watch", "mcp", "plist", "hook", "hooks"):
        sub = actions.add_parser(action)
        if action in ("hook", "hooks"):
            sub.add_argument("provider", choices=list(ADAPTERS))
    args = parser.parse_args()
    if args.action == "uninstall":
        from .uninstall import uninstall
        try:
            return uninstall(HOME, args.dry_run)
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            parser.error(str(error))
    if args.action in (None, "status", "list", "share", "off", "open", "back", "check"):
        from .projects import manage
        try:
            return manage(connect(HOME), "back" if getattr(args, "codex", False) else args.action or "status",
                          getattr(args, "projects", []), COMMAND, getattr(args, "terminal", False))
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            parser.error(str(error))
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
        print(json.dumps(marker(db, args.provider) or {}))
    elif args.action == "register":
        project = current()
        from .projects import register
        register(db, project)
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
