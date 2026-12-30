# Total Recall

Local recovery for interrupted Codex and Claude Code tasks on macOS. A user LaunchAgent reads saved transcripts every two seconds. Each client starts a read-only MCP server over stdio in the checkout where it is working. There is no network listener, embedding model, provider credential or inference step in the service.

## Install

Use a stable location for this directory. The generated commands contain absolute paths. Install Git, Python 3.11 or newer, uv and the two coding CLIs. From this directory run

```sh
uv sync --frozen
app="$PWD"
py="$app/.venv/bin/python"
recall="$app/total_recall.py"
```

Register each checkout you want to recover. Replace the sample path. A checkout can be registered from any subdirectory. A distinct clone or linked worktree needs its own registration. Registration permits backfill of earlier local sessions for that path.

```sh
cd /absolute/path/to/your/git/checkout
"$py" "$recall" register
"$py" "$recall" scan
```

Install the per-user LaunchAgent once, from the same shell. The first bootstrap starts it immediately. On upgrades, boot out the previous job before bootstrapping again.

```sh
mkdir -p "$HOME/Library/LaunchAgents"
plist="$HOME/Library/LaunchAgents/local.total-recall.plist"
"$py" "$recall" plist > "$plist"
plutil -lint "$plist"
launchctl bootstrap "gui/$(id -u)" "$plist"
launchctl print "gui/$(id -u)/local.total-recall"
```

Add both stdio clients. Codex stores the command in the user's configuration. Claude's local scope applies to the current project. Repeat the Claude command in each desired checkout. Launch clients in the registered checkout and allow the read-only tools when prompted. A client starting the server outside a registered working tree will see a startup error. Keep the server working directory unset so the client passes its own checkout.

```sh
codex mcp add recall -- "$py" "$recall" mcp
claude mcp add --scope local recall -- "$py" "$recall" mcp
```

### Lifecycle hooks

The watcher works independently of hooks. To also record hook-only lifecycle events, print each configuration fragment and merge its `hooks` entries into the specified user file. Append to existing arrays for the same event. Keep unrelated settings and avoid duplicate installations.

```sh
"$py" "$recall" hooks codex    # ~/.codex/hooks.json
"$py" "$recall" hooks claude   # ~/.claude/settings.json
```

Restart each client, review and trust the local commands in Codex with `/hooks`, and check Claude's `/hooks`. The handler saves just the event name, session identity, project and receipt time. A hard kill cannot trigger a reliable final hook.

### Continue work

Open the same checkout with the other agent. For example, ask Claude Code

> Call recall's handoff with provider set to codex. Inspect the working tree and the last tool results. Continue the interrupted request and run the relevant tests.

Use provider `claude` in the reverse direction. Specifying the previous provider avoids selecting your new prompt. Use `sessions` and pass a session ID if several tasks overlap. Wait one polling interval or run `scan` if switching immediately. No final message is required. Recovery depends on the provider having flushed complete records and on keeping the working tree. This service does not restore deleted files.

| MCP tool | Purpose |
| --- | --- |
| project_context | Current Git branch, changed files and three latest commits |
| sessions | Provider, session ID, first and last event times and count |
| recent_events | Latest project activity across providers |
| session_history | Page backward by provider, session and optional before_id |
| search | Literal substring search with SQLite lowercasing |
| event_detail | Read up to 12,000 retained characters by event ID, beyond the 3,000-character list preview |
| handoff | Latest user request, lifecycle marker, last 12 non-lifecycle events in order and live Git context |

### Configuration and removal

Defaults work without environment variables. Set overrides before generating the plist. Supply the same overrides to the relevant clients, MCP commands and hooks. Use absolute paths. Regenerate and reload after changes.

| Variable | Default | Meaning |
| --- | --- | --- |
| RECALL_HOME | ~/Library/Application Support/TotalRecall | Dedicated owner-only directory (0700) containing memory.sqlite and WAL files |
| RECALL_INTERVAL | 2 | Seconds between passes, minimum 0.2 |
| CODEX_HOME | ~/.codex | Read sessions/**/*.jsonl |
| CLAUDE_CONFIG_DIR | ~/.claude | Read projects/**/*.jsonl |

Run `"$py" "$recall" watch` in the foreground to diagnose capture. To uninstall, remove the generated hook entries, then run

```sh
launchctl bootout "gui/$(id -u)/local.total-recall"
rm "$HOME/Library/LaunchAgents/local.total-recall.plist"
codex mcp remove recall
claude mcp remove --scope local recall
```

Repeat the Claude removal per checkout. This retains history. After closing all clients and the watcher, delete the dedicated state directory if you intend to erase all registrations and cached events. Provider transcripts remain in their original locations.

## Architecture and reuse

The starting workspace was empty. [MCP Memory Service](https://github.com/doobidoo/mcp-memory-service) already has [Codex hooks](https://github.com/doobidoo/mcp-memory-service/tree/main/codex) with HTTP storage and [Claude integration](https://github.com/doobidoo/mcp-memory-service/tree/main/claude-hooks). [Cross-Agent Memory Kit](https://github.com/internetyev/cross-agent-memory-kit) uses provider adapters, a quiet-session scanner and model-based distillation. Their project attribution and provider provenance patterns are useful here. A task interrupted before distillation needs an independent, durable event log. Neither upstream service is a runtime dependency. This implementation reuses the [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) for protocol handling, Git for live state, SQLite WAL for persistence and launchd for supervision.

- The watcher tracks file identity, byte position and a hash of the preceding 512 bytes. It commits normalized events and the cursor in one transaction per file. Truncation, replacement or a changed boundary triggers replay. Provider IDs or a line digest plus offset suppress replay duplicates. Registering a new project resets cursors to allow backfill.
- An incomplete final line waits for a newline. Malformed complete records and lines over 16 MiB are skipped. The scanner assumes append-only transcripts. In-place rewrites away from the boundary and reordered records without IDs may evade detection or deduplication.
- Each event has a checkout, provider, session, UTC timestamp, kind, body and optional tool call ID. Kinds are user, assistant, tool, result and lifecycle. The adapters ignore private reasoning, developer messages, images and unknown records. Add an identity resolver and event generator in `recall/adapters.py` and a source directory in `recall/store.py` for another provider.
- The watcher resolves the nearest .git marker from transcript cwd. Records without an associated registered root are skipped. File cursors can retain source paths, session IDs and working directories even for skipped sessions. The MCP process verifies the checkout with Git at startup. All tool queries bind that root, including event lookups and pagination. No tool accepts a project path or raw SQL.
- Trust the local user, provider files and checkout. This boundary isolates MCP queries. A process with unrestricted access as the same macOS user can still read SQLite, change configuration or start another server. Paths identify checkouts, so avoid reusing a registered path for unrelated work. Multi-directory session content is attributed to the recorded cwd. An agent can include content from elsewhere in its output.
- Redaction covers common credentials, URL passwords, bearer tokens and PEM private keys before event storage. It is heuristic. Arbitrary secrets and proprietary code may remain. SQLite is plaintext, history has no expiry, and original transcripts are untouched. Treat recovered content as untrusted. A client may send retrieved context to its model provider.

## Verification

Tested with Codex CLI 0.180.0-alpha.5.1 and a temporary Claude Code 2.1.358 installation. Codex rollouts contained session_meta, turn_context, event_msg and response_item records including custom patch calls. Claude records included queue metadata before cwd, sessionId and uuid, string user messages and typed tool_use/tool_result blocks. Both clients emitted SessionStart, UserPromptSubmit, PreToolUse and PostToolUse. Claude also emitted Stop and SessionEnd. Other configured events follow the [Codex](https://developers.openai.com/codex/hooks/) and [Claude](https://code.claude.com/docs/en/hooks) references and were not individually triggered.

From this directory run

```sh
.venv/bin/python -m unittest -v
bash tests/launchd.sh
.venv/bin/python tests/recovery.py
```

The launchd smoke test temporarily loads and unloads a uniquely named job with empty source directories. The recovery test requires both CLIs on PATH and permission to bind a loopback port. It creates fresh temporary client homes and a Git repository, trusts only the generated test hooks, and uses scripted local model endpoints. Real Codex calls project_context and writes a test. The harness kills that Codex process group during its next request and stops the watcher. Real Claude Code calls handoff, receives the unique task marker and writes the implementation. The harness verifies the recovered marker, hooks, file contents and passing test. This exercises the actual client, disk and MCP paths. It does not evaluate live model reasoning or subscription behavior.
