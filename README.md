# Total Recall

Continue a coding task in Claude Code after Codex stops, or the other way around. Recall saves local session history as you work. The first agent can disappear without writing a summary.

## Which projects am I sharing?

Run this anywhere in Terminal.

```sh
recall
```

Example output

```text
Total Recall   •   Watcher running   •   1 monitored

PROJECT      MONITOR   MCP CONFIG       CODEX  CLAUDE
sample-app   on        both                 4       1
website      off       —                    0       0
```

- **Watcher running** means the macOS background service is active.
- **Monitor on** means Recall indexes that checkout. **Both** means both clients have local Recall settings. Each client may still require sign-in, project trust or tool approval.
- **Codex** and **Claude** count saved sessions. Zero means no messages have been captured yet.

## Switch agents

Run these commands in Terminal. Replace `sample-app` with a name from `recall`. For a new checkout, run `recall share sample-app` once first.

**Codex to Claude Desktop**

```sh
recall open sample-app
```

Start a **new local Code session** in that same folder within ten minutes. Leave Worktree off. Recall automatically loads the last Codex request and recent activity into the first turn. If the app waits for input, just say **Continue**. The [desktop launcher](https://code.claude.com/docs/en/cli-reference) cannot submit the first message.

**Claude to Codex**

```sh
recall back sample-app
```

Press **Enter** in the new Codex desktop chat. Recall has already selected the folder and filled in the request for the latest Claude session. Codex retrieves the handoff over MCP after you send it. The [desktop link](https://learn.chatgpt.com/docs/reference/commands) contains the checkout path, the session ID and fixed instructions. It contains no transcript text.

For automatic submission in Terminal, use `recall back sample-app --terminal` for Codex or `recall open sample-app --terminal` for Claude Code. Sign-in and normal tool approvals still apply. Model calls may use your subscription.

Recall chooses the most recently active session containing a user request from the other provider. Without one it starts fresh. Desktop handoffs are single-use. The next new Claude Code session in that checkout, including a CLI launch, can consume the pending handoff. Resuming an existing chat does not load it. `recall off sample-app` cancels a pending handoff and blocks retrieval.

## Everyday commands

| Command | What it does |
| --- | --- |
| `recall` | Show the service, known projects, client setup and session counts |
| `recall share my-app` | Enable or resume capture, including transcripts recorded while off, and configure both clients |
| `recall check` | Test local MCP handoffs for all monitored projects without screen access or model calls |
| `recall open my-app` | Load the latest Codex task in a new Claude Desktop session |
| `recall open my-app --terminal` | Start Claude Code with the continuation prompt |
| `recall back my-app` | Open Codex Desktop with the Claude handoff ready to send |
| `recall back my-app --terminal` | Start the task immediately in Codex CLI |
| `recall off my-app` | Stop capture and deny memory access. Keep saved history and local settings |

Use the folder name, a unique prefix or an absolute path. Inside a repository, omit the name. To share several checkouts, run `recall share app-one app-two`. Only Git checkouts are supported. Recall discovers candidates from local Codex settings and its desktop project cache. Discovery alone never enables sharing.

## First install on macOS

Install Git, [uv](https://docs.astral.sh/uv/), Codex, Claude Code and Claude Desktop. From the downloaded Total Recall directory run

```sh
./install.sh
recall
```

The installer also updates an existing installation. It runs a user LaunchAgent at login. If your shell cannot find the command, use `~/.local/bin/recall` or add `~/.local/bin` to your PATH.

## Privacy and troubleshooting

- Each checkout has separate history. Sharing adds a Git-excluded Codex MCP entry and a private Claude Code entry for that folder. Existing conflicting entries are left alone. Review any trust prompts before enabling tools.
- Capture runs locally every two seconds without model calls. First indexing can take longer. If no history appears, check the watcher, the selected folder and whether the client writes local transcripts.
- SQLite data stays on this Mac in `~/Library/Application Support/TotalRecall`. Redaction is best effort. Content retrieved by an agent may go to its provider. Turning sharing off cannot recall messages already delivered to an agent.
- See the [reference](docs/reference.md) for optional lifecycle hooks, data storage, MCP tools, removal and testing.
