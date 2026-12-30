import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone

from .adapters import ADAPTERS


def root(cwd):
    if not isinstance(cwd, (str, Path)) or not Path(cwd).is_absolute():
        return None
    try:
        # Never run git in arbitrary directories named by a transcript.
        path = Path(cwd).resolve()
        for directory in (path, *path.parents):
            if (directory / ".git").exists():
                return str(directory)
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def current():
    directory = root(Path.cwd())
    if not directory or subprocess.check_output(
        ["git", "-C", directory, "rev-parse", "--show-toplevel"], text=True
    ).strip() != directory:
        raise SystemExit("Run inside a Git working tree")
    return directory


def connect(home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.is_symlink() or home.stat().st_uid != os.getuid():
        raise PermissionError("Unsafe state directory")
    if home.stat().st_mode & 0o077 or (home / "memory.sqlite").is_symlink():
        raise PermissionError("Use a private state directory (mode 0700)")
    db = sqlite3.connect(home / "memory.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS projects(root TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS pending_switch(
            project TEXT PRIMARY KEY, session TEXT, expires REAL, token TEXT);
        CREATE TRIGGER IF NOT EXISTS forget_switch AFTER DELETE ON projects
            BEGIN DELETE FROM pending_switch WHERE project=OLD.root; END;
        CREATE TABLE IF NOT EXISTS cursors(
            path TEXT PRIMARY KEY, inode INTEGER, pos INTEGER, tail BLOB, session TEXT, cwd TEXT);
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, project TEXT NOT NULL, provider TEXT NOT NULL,
            session TEXT NOT NULL, ts TEXT NOT NULL, kind TEXT, body TEXT, call_id TEXT,
            fingerprint TEXT, UNIQUE(project,provider,session,fingerprint));
        CREATE TRIGGER IF NOT EXISTS registered_only BEFORE INSERT ON events
            WHEN NOT EXISTS (SELECT 1 FROM projects WHERE root=NEW.project)
            BEGIN SELECT RAISE(IGNORE); END;
        CREATE INDEX IF NOT EXISTS timeline ON events(project,ts,id);
        CREATE INDEX IF NOT EXISTS history ON events(project,provider,session,ts,id);
    """)
    return db


def redact(s):
    s = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\Z)",
               "[REDACTED]", s, flags=re.S)
    s = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1[REDACTED]@", s)
    s = re.sub(r"(?i)\b(?:bearer|basic)\s+[\w.+/=-]+", "[REDACTED]", s)
    s = re.sub(r"(?i)(?:sk-[\w-]{10,}|gh[pousr]_[\w-]{10,}|github_pat_\w+|AKIA[A-Z0-9]{16}|xox[baprs]-[\w-]+)",
               "[REDACTED]", s)
    s = s.replace('\\"', '"')
    s = re.sub(r"""(?ix)((?<![\w.-])[\w.-]*(?:password|passwd|secret|token|api[_-]?key|authorization|cookie)
                   ["']?\s*(?:[:=]\s*|\s+))(?:"[^"]*"|'[^']*'|[^\s,;&}]+)""",
               r"\1[REDACTED]", s)
    return s[:12000] + (" …[truncated]" if len(s) > 12000 else "")


def digest(data):
    return hashlib.sha256(data).digest()


def timestamp(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec="microseconds")


def save(db, project, provider, session, ts, key, event):
    kind, body, call = event
    if body:
        db.execute("""INSERT OR IGNORE INTO events
            (project,provider,session,ts,kind,body,call_id,fingerprint) VALUES(?,?,?,?,?,?,?,?)""",
            (project, provider, session, ts, kind, redact(body), redact(call or ""), key))


def anchor(f, pos):
    f.seek(max(0, pos - 512))
    return digest(f.read(min(pos, 512)))


def ingest(db, provider, path, projects):
    identify, parse = ADAPTERS[provider]
    with path.open("rb") as f, db:
        stat = os.fstat(f.fileno())
        old = db.execute("SELECT * FROM cursors WHERE path=?", (str(path),)).fetchone()
        pos, sid, cwd = 0, None, None
        if old and old["inode"] == stat.st_ino and old["pos"] <= stat.st_size and (
                anchor(f, old["pos"]) == old["tail"]):
            pos, sid, cwd = old["pos"], old["session"], old["cwd"]
            if pos == stat.st_size:
                return
        f.seek(pos)
        project = root(cwd)
        while pos < stat.st_size:
            line = f.readline(16 * 1024 * 1024)
            if not line.endswith(b"\n"):
                if f.tell() >= stat.st_size:
                    break
                while line and not line.endswith(b"\n"):
                    line = f.readline(65536)
                if not line:
                    break
                pos = f.tell()
                continue
            start, pos = pos, f.tell()
            try:
                row = json.loads(line)
                new_sid, new_cwd = identify(row, sid, cwd)
                if new_cwd != cwd:
                    project = root(new_cwd)
                if not isinstance(new_sid, str) or not isinstance(new_cwd, str):
                    sid, cwd, project = None, None, None
                    continue
                sid, cwd = new_sid, new_cwd
                if project not in projects or not sid or not re.fullmatch(r"[\w.-]{1,160}", sid):
                    continue
                events = list(parse(row))
                if not events:
                    continue
                ts = timestamp(row["timestamp"])
                uid = row.get("uuid") or (row.get("payload") or {}).get("id")
                identity = str(uid) if uid else str(start) + digest(line).hex()
                for index, event in enumerate(events):
                    save(db, project, provider, sid, ts, digest(f"{identity}:{index}".encode()), event)
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
                print(f"{provider}: invalid record at byte {start}", file=sys.stderr)
        db.execute("INSERT OR REPLACE INTO cursors VALUES(?,?,?,?,?,?)",
                   (str(path), stat.st_ino, pos, anchor(f, pos), sid, cwd))


def scan(db, cache=None):
    projects = frozenset(r[0] for r in db.execute("SELECT root FROM projects"))
    if not projects:
        return
    sources = {
        "codex": Path(os.getenv("CODEX_HOME", "~/.codex")).expanduser() / "sessions",
        "claude": Path(os.getenv("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser() / "projects",
    }
    for provider, directory in sources.items():
        for path in directory.rglob("*.jsonl"):
            try:
                if not path.is_symlink() and path.is_file():
                    stat = path.stat()
                    signature = (projects, stat.st_ino, stat.st_size, stat.st_mtime_ns)
                    if cache is not None and cache.get(path) == signature:
                        continue
                    ingest(db, provider, path, projects)
                    if cache is not None:
                        cache[path] = signature
            except OSError as exc:
                print(provider, type(exc).__name__, file=sys.stderr)
