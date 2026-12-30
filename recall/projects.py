"""Local project discovery and explicit, checkout-scoped sharing."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

from .store import root


def read(path):
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {}
    return tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)


def discover(db):
    codex = Path(os.getenv("CODEX_HOME", "~/.codex")).expanduser()
    paths = set(read(codex / "config.toml").get("projects", {}))
    # Desktop's optional local cache is only a source of suggestions.
    try:
        cache = read(codex / ".codex-global-state.json")
        for entry in cache.get("local-projects", {}).values():
            paths.update(entry.get("rootPaths", []))
    except (ValueError, AttributeError, TypeError):
        pass
    known = {Path(p).resolve() for p in paths if isinstance(p, str)
             and Path(p).is_absolute() and Path(p).is_dir()}
    known.update(Path(row[0]) for row in db.execute("SELECT root FROM projects"))
    return sorted(known, key=lambda p: (p.name.casefold(), str(p)))


def resolve(name, known):
    if "/" in name or name in (".", "..", "~"):
        path = Path(name).expanduser().resolve()
        return Path(root(path) or path)
    matches = [p for p in known if p.name.casefold() == name.casefold()]
    if not matches:
        matches = [p for p in known if p.name.casefold().startswith(name.casefold())]
    if len(matches) != 1:
        raise ValueError(f"{name}: use a full path or a unique name from 'recall'")
    return matches[0]


def clients(path):
    config = Path(os.getenv("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
    settings = read(config.parent / (config.name + ".json"))
    local = settings.get("projects", {}).get(str(path), {})
    return (read(path / ".codex/config.toml").get("mcp_servers", {}).get("recall"),
            local.get("mcpServers", {}).get("recall"))


def matches(entry, command):
    return bool(entry and entry.get("enabled", True) and entry.get("command") == command[0]
                and entry.get("args") == command[1:] + ["mcp"] and not entry.get("cwd"))


def status(db, command):
    service = "unknown"
    if shutil.which("launchctl"):
        job = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/local.total-recall"],
                             capture_output=True, text=True)
        service = "running" if "state = running" in job.stdout else "stopped"
    active = {r[0] for r in db.execute("SELECT root FROM projects")}
    counts = {(p, k): n for p, k, n in db.execute(
        "SELECT project,provider,count(DISTINCT session) FROM events "
        "WHERE kind!='lifecycle' GROUP BY project,provider")}
    paths = discover(db)
    width = max([len(p.name) for p in paths] + [10])
    print(f"Total Recall   •   Watcher {service}   •   {len(active)} monitored\n")
    print(f"{'PROJECT':<{width}}  {'MONITOR':8}  {'MCP CONFIG':15}  {'CODEX':>5}  {'CLAUDE':>6}")
    for path in paths:
        key = str(path)
        monitor, setup = "off", "—"
        if key in active:
            monitor = "on"
            try:
                enabled = [name for name, cfg in zip(("Codex", "Claude"), clients(path))
                           if matches(cfg, command)]
                setup = "both" if len(enabled) == 2 else ", ".join(enabled) or "missing"
            except (OSError, ValueError):
                setup = "check settings"
        if not path.is_dir():
            monitor, setup = "missing", "—"
        elif not (path / ".git").exists():
            monitor, setup = "—", "no Git root"
        a, b = [counts.get((key, provider), 0) for provider in ("codex", "claude")]
        print(f"{path.name:<{width}}  {monitor:8}  {setup:15}  {a:5}  {b:6}")
    print("\nCounts are saved sessions. MCP config shows configured clients, not live connections.")
    print("recall share NAME    recall open NAME    recall back NAME    recall off NAME    recall check")


def register(db, project):
    with db:
        if db.execute("INSERT OR IGNORE INTO projects VALUES(?)", (str(project),)).rowcount:
            db.execute("DELETE FROM cursors")


def share(db, path, command):
    if not (path / ".git").exists() or root(path) != str(path):
        raise ValueError(f"{path} is not a Git checkout. Nothing changed.")
    cfg = path / ".codex/config.toml"
    if cfg.parent.is_symlink() or cfg.is_symlink():
        raise ValueError(f"Refusing to edit a symlink at {cfg}")
    codex, claude = clients(path)
    for entry in (codex, claude):
        if entry is not None and not matches(entry, command):
            raise ValueError(f"{path}: conflicting recall entry. Existing settings preserved.")
    if claude is None and not shutil.which("claude"):
        raise ValueError("Install Claude Code before sharing.")
    if codex is None:
        def git(*args):
            return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()
        if git("ls-files", "--", ".codex/config.toml"):
            raise ValueError(f"{cfg} is tracked. Refusing to add machine-specific paths.")
        fragment = ("\n[mcp_servers.recall]\ncommand = " + json.dumps(command[0]) +
                    "\nargs = " + json.dumps(command[1:] + ["mcp"]) + "\n")
        original = cfg.read_text() if cfg.exists() else ""
        tomllib.loads(original + fragment)
        exclude = Path(git("rev-parse", "--path-format=absolute", "--git-path", "info/exclude"))
        if exclude.is_symlink():
            raise ValueError(f"Refusing to edit symlink {exclude}")
        exclude.parent.mkdir(exist_ok=True, parents=True)
        if not exclude.exists() or "/.codex/config.toml" not in exclude.read_text().splitlines():
            with exclude.open("a") as f:
                f.write("\n/.codex/config.toml\n")
        cfg.parent.mkdir(exist_ok=True)
        with cfg.open("a") as f:
            f.write(fragment)
    if claude is None:
        subprocess.run(["claude", "mcp", "add", "--scope", "local", "recall", "--",
                        *command, "mcp"], cwd=path, check=True, stdout=subprocess.DEVNULL)
    register(db, path)
    print(f"Sharing {path} with Codex and Claude Code. Reopen existing sessions to load MCP.")


def manage(db, action, names, command, terminal=False):
    if action in ("status", "list"):
        return status(db, command)
    known = discover(db)
    paths = [resolve(name, known) for name in (names or ["."])]
    if action == "check":
        if not names:
            paths = [Path(row[0]) for row in db.execute("SELECT root FROM projects ORDER BY root")]
        if not paths:
            print("No monitored projects. Use recall share NAME.")
        return check(db, paths, command)
    if action in ("open", "back") and len(paths) != 1:
        raise ValueError("Choose one project to open.")
    for path in paths:
        if action == "share":
            share(db, path, command)
        elif action == "off":
            with db:
                db.execute("DELETE FROM projects WHERE root=?", (str(path),))
            print(f"Off for {path}. Saved history and client settings retained.")
        elif action in ("open", "back"):
            if not db.execute("SELECT 1 FROM projects WHERE root=?", (str(path),)).fetchone():
                raise ValueError(f"Sharing is off. Run 'recall share {path.name}' first.")
            from .switch import launch
            launch(db, path, command, "codex" if action == "back" else "claude", terminal)


def check(db, paths, command):
    """Probe each installed stdio server without sending history to a provider."""
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def probe(path):
        params = StdioServerParameters(command=command[0], args=command[1:] + ["mcp"], cwd=path)
        async with asyncio.timeout(15), stdio_client(params) as io, ClientSession(*io) as client:
            await client.initialize()
            tools = {t.name for t in (await client.list_tools()).tools}
            if not {"project_context", "handoff", "sessions", "search"} <= tools:
                raise ValueError("Missing Recall tools")
            result = await client.call_tool("handoff", {})
            if result.isError:
                raise ValueError("Handoff failed")
            data = json.loads(result.content[0].text) if result.content else {}
            if data and data.get("project", {}).get("root") != str(path):
                raise ValueError("Unexpected project")
            return "handoff OK" if data else "ready, no messages yet"

    failures = []
    for path in paths:
        try:
            if not all(matches(entry, command) for entry in clients(path)):
                raise ValueError("Check client settings")
            print(f"{path.name}  •  both clients configured  •  {asyncio.run(probe(path))}")
        except Exception as error:
            failures.append(path.name)
            print(f"{path.name}  •  check failed ({error})")
    if failures:
        raise SystemExit(1)
