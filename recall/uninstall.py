"""Remove the per-user installation without deleting transcripts or saved events."""
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import tomllib

from .projects import matches

LABEL = "local.total-recall"


def strip_server(text, command):
    """Only remove the exact block written by share, preserving comments and other tables."""
    settings = tomllib.loads(text)
    servers = settings.get("mcp_servers", {})
    if not matches(servers.get("recall"), command):
        return text
    del servers["recall"]
    if not servers:
        del settings["mcp_servers"]
    result, count = re.subn(
        r"(?m)^\[mcp_servers\.recall\][ \t]*\r?\ncommand = [^\n]*\nargs = [^\n]*(?:\n|$)",
        "", text, count=1)
    if not count or tomllib.loads(result) != settings:
        raise ValueError("The Recall entry was edited. Remove [mcp_servers.recall] manually.")
    return result if result.strip() else ""


def strip_hooks(text, command, provider):
    settings = json.loads(text)
    hooks = settings.get("hooks", {})
    handler = shlex.join(command + ["hook", provider])
    changed = False
    for event, groups in list(hooks.items()):
        before = len(groups)
        for group in groups[:]:
            entries = group.get("hooks", [])
            remaining = [h for h in entries if h.get("command") != handler]
            if len(entries) == len(remaining):
                continue
            changed = True
            if remaining:
                group["hooks"] = remaining
            else:
                groups.remove(group)
        if before and not groups:
            del hooks[event]
    if not changed:
        return text
    if not hooks:
        del settings["hooks"]
    return json.dumps(settings, indent=2) + "\n" if settings else ""


def update(path, original, replacement):
    if path.read_text() != original:
        raise ValueError(f"{path} changed during uninstall. Please try again.")
    if not replacement:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        out.write(replacement)
    Path(out.name).replace(path)


def uninstall(state, dry_run):
    home = Path.home()
    app = home / ".local/share/total-recall"
    launcher = home / ".local/bin/recall"
    plist = home / f"Library/LaunchAgents/{LABEL}.plist"
    command = [str(app / ".venv/bin/python"), str(app / "total_recall.py")]
    if any(p.is_symlink() for p in (launcher, app, plist, app / "recall", app / ".venv", app / "docs")):
        raise ValueError("Unexpected symlink in the Recall installation. Nothing removed.")
    if not launcher.exists() or "# Total Recall launcher" not in launcher.read_text().splitlines():
        raise ValueError("No matching Recall launcher found. Nothing removed.")
    if (app / ".git").exists() or (app / "pyproject.toml").is_symlink():
        raise ValueError(f"Refusing to remove a source checkout or linked project at {app}")
    if app.exists():
        project = tomllib.loads((app / "pyproject.toml").read_text())
        if project.get("project", {}).get("name") != "total-recall-local":
            raise ValueError(f"Unknown installation at {app}. Nothing removed.")
    if plist.exists():
        job = plistlib.loads(plist.read_bytes())
        if job.get("Label") != LABEL or job.get("ProgramArguments") != command + ["watch"]:
            raise ValueError(f"Another service owns {plist}. Nothing removed.")
        env = job.get("EnvironmentVariables", {})
        state = Path(env.get("RECALL_HOME", home / "Library/Application Support/TotalRecall")).expanduser()
    else:
        env = os.environ
    codex = Path(env.get("CODEX_HOME", home / ".codex")).expanduser()
    claude = Path(env.get("CLAUDE_CONFIG_DIR", home / ".claude")).expanduser()
    profile = claude.parent / (claude.name + ".json")
    changes = {}
    roots = set()
    database = state / "memory.sqlite"
    if database.exists():
        with sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True) as db:
            roots.update(Path(p) for p, in db.execute("SELECT root FROM projects UNION SELECT project FROM events"))
        db.close()

    def plan(path, transform):
        if not path.is_file():
            return
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"Refusing to edit a symlink at {path}")
        original = path.read_text()
        try:
            replacement = transform(original)
        except ValueError as exc:
            raise ValueError(f"Check {path}. {exc}") from exc
        if original != replacement:
            changes[path] = (original, replacement)

    def remove_local_servers(text):
        config = json.loads(text)
        changed = False
        for path, project in config.get("projects", {}).items():
            servers = project.get("mcpServers", {})
            if matches(servers.get("recall"), command):
                roots.add(Path(path))
                del servers["recall"]
                changed = True
        return json.dumps(config, indent=2) + "\n" if changed else text

    plan(profile, remove_local_servers)
    plan(codex / "hooks.json", lambda s: strip_hooks(s, command, "codex"))
    plan(claude / "settings.json", lambda s: strip_hooks(s, command, "claude"))
    for root in sorted(roots):
        if not root.is_absolute() or root.resolve() != root or not root.is_dir():
            print(f"Skipped unavailable project {root}")
            continue
        plan(root / ".codex/config.toml", lambda s: strip_server(s, command))
        plan(root / ".codex/hooks.json", lambda s: strip_hooks(s, command, "codex"))
        plan(root / ".claude/settings.local.json", lambda s: strip_hooks(s, command, "claude"))

    print("This will stop the watcher and remove the Recall command and installed files.")
    for path in changes:
        print(f"Remove Recall settings from {path}")
    print(f"Your history stays in {state}. Codex and Claude stay installed.")
    if dry_run:
        print("Preview only. Nothing changed.")
        return

    target = f"gui/{os.getuid()}/{LABEL}"
    if subprocess.run(["launchctl", "print", target], capture_output=True).returncode == 0:
        if not plist.exists():
            raise ValueError("Cannot verify the running service without its plist.")
        subprocess.run(["launchctl", "bootout", target], check=True)
    for path, (original, replacement) in changes.items():
        update(path, original, replacement)
    if database.exists():
        with sqlite3.connect(database) as db:
            db.execute("DELETE FROM projects")
        db.close()
    plist.unlink(missing_ok=True)
    # Leave unrelated files in place, including a possible source checkout.
    for name in ("total_recall.py", "pyproject.toml", "uv.lock", "README.md", "LICENSE", "docs/reference.md"):
        (app / name).unlink(missing_ok=True)
    for name in ("__init__", "__main__", "adapters", "projects", "server", "store", "switch", "uninstall"):
        (app / "recall" / (name + ".py")).unlink(missing_ok=True)
    for folder in (app / "recall/__pycache__", app / ".venv"):
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder)
    for folder in (app / "recall", app / "docs", app):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    launcher.unlink()
    print("Recall uninstalled.")
