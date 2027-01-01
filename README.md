# Total Recall

Hit a usage limit halfway through a coding task? Open the same project in the other agent and pick up where you left off. Recall saves your local Codex and Claude Code sessions as you work, even if the first agent stops before it can write a summary.

## Install on macOS

You’ll need **Codex**, **Claude Code**, Git and [uv](https://docs.astral.sh/uv/). Install and sign in to both agents yourself. Recall checks for them before setup and tells you what’s missing. It never installs either agent.

From the Total Recall folder, run

```sh
./install.sh
```

This also works for updates. Recall starts in the background when you log in. If Terminal can’t find `recall`, use `~/.local/bin/recall`.

## Share your first project

Open Terminal in a Git project you want to work on and run

```sh
recall share
recall
```

The first command connects both agents and starts reading earlier sessions for this folder. The second shows what Recall is watching. Here’s an example.

```text
Total Recall   •   Watcher running   •   1 monitored

PROJECT      MONITOR   MCP CONFIG       CODEX  CLAUDE
my-app       on        both                 4       1
website      off       —                    0       0
```

Here, both agents can use Recall in `my-app`. Recall has saved four Codex sessions and one Claude session. It knows about `website` but leaves it alone.

## Switch agents

Name the agent you want to open. Use your project’s name in place of `my-app`. If you’re already in its folder, you can leave the name out.

**From Codex to Claude**

```sh
recall claude my-app
```

In Claude Desktop, start a new local session in the **Code** tab within ten minutes. Choose the same folder and leave **Worktree** off. If Claude waits for a message, type **Continue**.

**From Claude to Codex**

```sh
recall codex my-app
```

Codex Desktop opens a new chat with the request filled in. Press **Enter** to send it.

Prefer Terminal? Add `--terminal` to either command. The command starts the agent and sends the request for you. Your usual subscription and approval settings apply.

## Other useful commands

| Command | What it does |
| --- | --- |
| `recall` | List projects and saved sessions |
| `recall check` | Check that both agents are set up and Recall can read each project’s history |
| `recall off my-app` | Stop saving and sharing this project’s sessions. Keep its history |
| `recall share my-app` | Turn sharing back on, including sessions recorded while it was off |

## Uninstall

Preview what will change with `recall uninstall --dry-run`. When you’re ready, close your coding sessions and run

```sh
recall uninstall
```

This stops the background service and removes Recall and its client settings. Your projects, Codex, Claude and saved history stay on your Mac. If you reinstall, run `recall share` again in each project you want to use.

## How Recall works

Every two seconds, Recall checks for new messages and tool results. It saves complete entries in a local database. Both agents can ask for that project’s history through the Model Context Protocol (MCP).

```mermaid
flowchart TD
    C["Codex transcripts"] --> W
    A["Claude Code transcripts"] --> W
    W["Background watcher"] --> P["Match the project and redact common secrets"]
    P --> DB[("Local SQLite database")]
    DB -->|Saved history| M["Read-only MCP server"]
    G["Git working tree"] -->|Current changes| M
    M -->|Handoff| Next["Codex or Claude Code"]
```

**Privacy.** Recall saves history in `~/Library/Application Support/TotalRecall`. Saving it costs no model calls. Redaction can miss secrets, and when an agent reads the history, it may send that context to its provider.

See the [reference](docs/reference.md) for troubleshooting, settings and a [diagram of both handoffs](docs/reference.md#desktop-handoffs).

## License

Total Recall is available under the [MIT License](LICENSE).
