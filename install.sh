#!/bin/bash
# Install or update this user's local copy. No project is opted in automatically.
set -eu
umask 077
cd "$(dirname "$0")"
app="$HOME/.local/share/total-recall"
bin="$HOME/.local/bin/recall"
label=local.total-recall
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
missing=0
if ! command -v codex >/dev/null && [[ ! -x /Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex ]]; then
    echo "Install Codex first. Recall needs the codex command or the Mac app with Codex included." >&2
    missing=1
fi
if ! command -v claude >/dev/null; then
    echo "Install Claude Code first. Recall needs the claude command on your PATH." >&2
    missing=1
fi
if (( missing )); then
    echo "Recall doesn't install either client. Run ./install.sh again when both are ready." >&2
    exit 1
fi
command -v uv >/dev/null || { echo "Install uv first (brew install uv)."; exit 1; }
if [[ -e "$bin" || -L "$bin" ]]; then
    grep -qxF '# Total Recall launcher' "$bin" || { echo "Another command owns $bin"; exit 1; }
fi
if [[ -e "$plist" ]]; then
    [[ "$(plutil -extract ProgramArguments.1 raw "$plist")" == "$app/total_recall.py" ]] ||
        { echo "Another service owns $plist"; exit 1; }
fi
mkdir -p "$app/recall" "$app/docs" "$(dirname "$bin")" "$(dirname "$plist")"
cp pyproject.toml uv.lock total_recall.py README.md LICENSE "$app/"
cp docs/reference.md "$app/docs/"
cp recall/*.py "$app/recall/"
uv sync --project "$app" --frozen --no-dev
cat > "$bin" <<'EOF'
#!/bin/bash
# Total Recall launcher
app="$HOME/.local/share/total-recall"
exec "$app/.venv/bin/python" "$app/total_recall.py" "$@"
EOF
chmod 700 "$bin"
"$bin" plist > "$plist.new"
plutil -lint "$plist.new"
if launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootout "$domain/$label"
fi
mv "$plist.new" "$plist"
launchctl bootstrap "$domain" "$plist"
echo "Installed $bin. Run recall to see your projects."
if ! command -v recall >/dev/null; then
    echo 'Add ~/.local/bin to your PATH or use ~/.local/bin/recall.'
fi
