# Total Recall reference

See the [README](../README.md) for installation and everyday commands.

## When a handoff looks wrong

- **No history yet?** Run `recall` and check that the watcher is running and the project is on. The first scan can take a while. Run `recall scan` to check for new entries now.
- **Wrong task?** Recall picks the most recently active session from the other agent that contains a user request. Ask the agent to list Recall sessions, then give it the session ID you want.
- **Missing tools?** Run `recall check` and reopen the project. Check that you trust the folder and have approved the MCP tools. The check runs locally without contacting either model.
- **Different files?** Use the same Git folder in both apps. Each clone and worktree has its own history. Recall can show what happened, but it can’t restore deleted files.

You can also ask an agent directly. For example, in Claude Code, try

> Use Recall’s handoff for Codex. Check the files and continue the last unfinished task.

## Desktop handoffs

Both commands check for new messages before switching. If there’s no matching session, the app opens a fresh chat.

```mermaid
sequenceDiagram
    participant R as Recall CLI
    participant D as SQLite
    participant A as Claude Code
    participant C as Codex Desktop
    participant M as Recall MCP

    alt recall claude (Codex to Claude)
        R->>D: Save the Codex session ID for 10 minutes
        R->>A: Open the project
        Note over A: Start a new local session in the same folder
        A->>D: SessionStart hook requests the handoff
        D-->>A: Previous request and recent activity
    else recall codex (Claude to Codex)
        R->>C: Open a draft with the Claude session ID
        Note over C: Press Enter to send
        C->>M: Request the Claude handoff
        M->>D: Read this project's history
        D-->>M: Previous request and recent activity
        M->>M: Check Git status and recent commits
        M-->>C: Return the handoff
    end
```

**Claude** loads the handoff once, in the next new session in that folder. Starting Claude Code in Terminal can use it too. Resuming an existing chat won’t. The [desktop launcher](https://code.claude.com/docs/en/cli-reference) opens the folder and waits for you to start a session.

**Codex** receives a [desktop link](https://learn.chatgpt.com/docs/reference/commands) with the folder path, session ID and a short instruction. It fetches the saved messages after you send the draft.

## MCP tools

| Tool | What you get |
| --- | --- |
| `project_context` | Current branch, changed files and three recent commits |
| `sessions` | Session IDs, agents, dates and event counts |
| `recent_events` | Latest activity across both agents |
| `session_history` | One session, newest first. Use `before_id` for older entries |
| `search` | Messages and tool activity containing the search text |
| `event_detail` | Up to 12,000 characters, beyond the 3,000-character preview |
| `handoff` | Last request, original handoff if available, latest lifecycle event, up to 12 recent actions and current Git status |

## Settings

Most people can leave these alone. To change one, set it in Terminal before running `./install.sh`. Use absolute paths and make sure the watcher, hooks and MCP servers all use the same directories.

| Variable | Default | What it controls |
| --- | --- | --- |
| `RECALL_HOME` | `~/Library/Application Support/TotalRecall` | Private directory for the database, with permissions set to 0700 |
| `RECALL_INTERVAL` | `2` | Seconds between scans, with a minimum of 0.2 |
| `CODEX_HOME` | `~/.codex` | Codex configuration and the `sessions` folder |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Claude configuration and the `projects` folder |

### Optional hooks

The watcher reads transcripts without hooks. The first time you switch to Claude Desktop, Recall adds a startup hook to `.claude/settings.local.json` in that project. Git ignores this file.

If you also want a record of events such as tool starts and session ends, print the settings for each client.

```sh
recall hooks codex
recall hooks claude
```

Merge the entries into `~/.codex/hooks.json` and `~/.claude/settings.json` respectively. Keep your other hooks and avoid adding the same command twice. Restart the clients and review the commands in `/hooks`.

### Removing Recall

Run `recall uninstall --dry-run` to see which files will change. Close your coding sessions before running `recall uninstall`. You can uninstall even if you already removed the agents.

Recall unloads its LaunchAgent, removes the launcher and installed files, and clears project registrations. It removes its own MCP entries and hooks from the settings it can find. Git ignore rules stay in place to keep local settings private. If a folder is unavailable, you may need to remove its Recall entries later.

Saved events remain in `RECALL_HOME` without an expiry date. If you want to erase them too, check the directory for anything else you want to keep before deleting it. Each agent keeps its own original transcripts, so sharing a project again can bring back earlier sessions.

## Storage and privacy

- The watcher matches each transcript’s working directory to the nearest Git root. It saves events only for registered projects. File positions can include paths and session IDs for other transcripts.
- SQLite uses write-ahead logging. Each file’s events and read position are saved together. After a restart, Recall checks the last 512 bytes before that position and rereads the file if the boundary changed. Event IDs or line hashes and offsets help prevent duplicates.
- The watcher waits for a newline before reading a partial entry. It skips malformed lines and records over 16 MiB. Edits far from the saved position can go unnoticed.
- Recall filters common passwords, tokens and private keys. The database is plain text. Anyone with full access to your macOS account can read it. Each MCP server limits queries to the Git folder where it started.
- Agents may send retrieved context to their providers. Turning sharing off blocks future access through Recall. It can’t retract messages an agent already received.

## Development and tests

Recall uses the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), SQLite, Git and launchd. [MCP Memory Service](https://github.com/doobidoo/mcp-memory-service) and [Cross-Agent Memory Kit](https://github.com/internetyev/cross-agent-memory-kit) informed the design. Neither is required to run Recall.

To support another agent, add its transcript reader to `recall/adapters.py` and its source directory to `recall/store.py`. The original checks used Codex CLI 0.180.0-alpha.5.1 and Claude Code 2.1.358. See the [Codex](https://developers.openai.com/codex/hooks/) and [Claude](https://code.claude.com/docs/en/hooks) hook references.

From the repository folder, run the unit tests with

```sh
uv sync --frozen
.venv/bin/python -m unittest -v
```

For the integration tests, put both clients on your PATH and allow local loopback connections.

```sh
bash tests/launchd.sh
.venv/bin/python tests/recovery.py
.venv/bin/python tests/switch_cli.py
```

The first test starts and stops a temporary LaunchAgent. The recovery test kills a temporary Codex process after it writes a test, then checks that Claude can finish the task. The switch test checks both directions using the real clients and a simulated desktop launch. Both client tests use scripted local model responses.
