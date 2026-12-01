#!/bin/sh
# Install the nonlocally agent plugin for Claude Code, Codex, and Antigravity (agy),
# then guide market key setup and verify the connection.
#
#   curl -fsSL https://raw.githubusercontent.com/nonlocally/agent-plugins/main/install.sh | sh
#   ./install.sh [--claude] [--codex] [--agy] [--no-key] [--replace-key] [--from <path>]
set -eu

REPO="nonlocally/agent-plugins"
REPO_URL="https://github.com/$REPO"
KEYS_URL="https://research.nonlocally.org/keys"
MARKET_URL="${NONLOCALLY_MARKET_URL:-https://market.nonlocally.org}"
VERSION="0.4.0"

want_claude=0
want_codex=0
want_agy=0
any_explicit=0
skip_key=0
replace_key=0
key_from_stdin=0
from_dir=""

usage() {
  cat <<'EOF'
Install the nonlocally plugin and set up your research market key.

Usage: install.sh [options]
  --claude        Install for Claude Code
  --codex         Install for Codex
  --agy           Install for Antigravity (agy)
  --all           Install for all detected clients (default)
  --no-key        Skip market key setup
  --replace-key   Prompt to replace an existing market key
  --key-stdin     Read the market key non-interactively from stdin
  --from <path>   Install from a local repository checkout instead of GitHub
  -h, --help      Show this help
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --claude) want_claude=1; any_explicit=1 ;;
    --codex) want_codex=1; any_explicit=1 ;;
    --agy) want_agy=1; any_explicit=1 ;;
    --all) want_claude=0; want_codex=0; want_agy=0; any_explicit=0 ;;
    --no-key) skip_key=1 ;;
    --replace-key) replace_key=1 ;;
    --key-stdin) key_from_stdin=1 ;;
    --from)
      shift
      if [ $# -eq 0 ]; then
        echo "install.sh: --from requires a path" >&2
        exit 2
      fi
      from_dir=$1
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "install.sh: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [ -n "$from_dir" ]; then
  if [ ! -d "$from_dir" ]; then
    echo "install.sh: directory not found: $from_dir" >&2
    exit 1
  fi
  from_dir=$(cd "$from_dir" && pwd)
  claude_source="$from_dir"
  codex_source="$from_dir"
  agy_source="$from_dir"
else
  claude_source="$REPO"
  codex_source="$REPO"
  agy_source="$REPO_URL"
fi

if [ "$any_explicit" -eq 0 ]; then
  command -v claude >/dev/null 2>&1 && want_claude=1 || true
  command -v codex >/dev/null 2>&1 && want_codex=1 || true
  command -v agy >/dev/null 2>&1 && want_agy=1 || true
fi

if [ "$want_claude" -eq 0 ] && [ "$want_codex" -eq 0 ] && [ "$want_agy" -eq 0 ]; then
  echo "No supported agent CLI found on PATH (looked for claude, codex, agy)." >&2
  echo "Install Claude Code, Codex, or Antigravity first, then rerun this script." >&2
  exit 1
fi

installed_clients=""

install_claude() {
  if ! command -v claude >/dev/null 2>&1; then
    echo "claude not found on PATH." >&2
    return 1
  fi
  echo "==> Installing nonlocally for Claude Code..."
  if ! claude plugin marketplace add "$claude_source" >/dev/null 2>&1; then
    claude plugin marketplace update nonlocally
  fi
  claude plugin install nonlocally@nonlocally
  claude plugin update nonlocally@nonlocally >/dev/null 2>&1 || true
  installed_clients="${installed_clients} Claude Code,"
}

install_codex() {
  if ! command -v codex >/dev/null 2>&1; then
    echo "codex not found on PATH." >&2
    return 1
  fi
  echo "==> Installing nonlocally for Codex..."
  codex plugin marketplace add "$codex_source" >/dev/null
  if [ -z "$from_dir" ]; then
    codex plugin marketplace upgrade nonlocally >/dev/null 2>&1 || true
  fi
  codex plugin add nonlocally@nonlocally >/dev/null
  echo "    Installed nonlocally@nonlocally for Codex."
  installed_clients="${installed_clients} Codex,"
}

install_agy() {
  if ! command -v agy >/dev/null 2>&1; then
    echo "agy not found on PATH." >&2
    return 1
  fi
  echo "==> Installing nonlocally for Antigravity (agy)..."
  agy plugin install "$agy_source"
  installed_clients="${installed_clients} Antigravity,"
}

[ "$want_claude" -eq 1 ] && install_claude
[ "$want_codex" -eq 1 ] && install_codex
[ "$want_agy" -eq 1 ] && install_agy

# ── Market key setup ─────────────────────────────────────────────────────────

key_dir="${XDG_CONFIG_HOME:-$HOME/.config}/nonlocally"
key_file="$key_dir/market-key"

is_valid_key() {
  printf '%s' "$1" | grep -Eq '^bnty_[a-z2-7]{12}_[a-z2-7]{40}$'
}

save_key() {
  k=$1
  umask 077
  mkdir -p "$key_dir"
  chmod 700 "$key_dir"
  tmp="$key_file.new.$$"
  printf '%s\n' "$k" >"$tmp"
  chmod 600 "$tmp"
  mv -f "$tmp" "$key_file"
  echo "Saved your market key to $key_file (readable only by you)."
}

verify_key() {
  [ -r "$key_file" ] || return 0
  command -v curl >/dev/null 2>&1 || return 0
  k=$(tr -d ' \t\r\n' <"$key_file")
  is_valid_key "$k" || return 0

  body_file=$(mktemp)
  code=$(printf 'header = "Authorization: Bearer %s"\n' "$k" \
    | curl --config - --silent --connect-timeout 5 --max-time 10 \
      --user-agent "nonlocally-plugin/$VERSION" \
      --header "Accept: application/json" \
      --output "$body_file" --write-out '%{http_code}' \
      "$MARKET_URL/v1/me" 2>/dev/null || echo "000")

  if [ "$code" = "200" ]; then
    if command -v python3 >/dev/null 2>&1; then
      summary=$(python3 -c '
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    h = d.get("handle", "")
    b = d.get("balance")
    if h and b is not None:
        print(f"@{h} ({b} TFT)")
    elif h:
        print(f"@{h}")
except Exception:
    pass
' "$body_file" 2>/dev/null || true)
    else
      summary=""
    fi
    if [ -n "$summary" ]; then
      echo "Verified market key: signed in as $summary."
    else
      echo "Verified market key against $MARKET_URL."
    fi
  elif [ "$code" = "401" ]; then
    echo "Warning: the saved key was rejected by $MARKET_URL (401)." >&2
    echo "Create a fresh key at $KEYS_URL and rerun with --replace-key." >&2
  else
    echo "Note: skipped live key check (could not reach $MARKET_URL)."
  fi
  rm -f "$body_file"
}

read_key_tty() {
  tty_dev=$1
  attempt=1
  while [ "$attempt" -le 3 ]; do
    printf 'Paste your market key and press Enter to save (or press Enter to skip): ' >&2
    trap "stty echo <'$tty_dev' 2>/dev/null || true; exit 130" INT TERM
    stty -echo <"$tty_dev" 2>/dev/null || true
    IFS= read -r raw <"$tty_dev" || raw=""
    stty echo <"$tty_dev" 2>/dev/null || true
    trap - INT TERM
    printf '\n' >&2

    k=$(printf '%s' "$raw" | tr -d ' \t\r\n')
    if [ -z "$k" ]; then
      echo "Skipped key setup for now. Save one later at $key_file (see $KEYS_URL)."
      return 0
    fi
    if is_valid_key "$k"; then
      save_key "$k"
      verify_key
      return 0
    fi
    echo "That does not look like a market key (keys start with bnty_). Nothing was saved." >&2
    attempt=$((attempt + 1))
  done
  echo "Giving up after 3 invalid attempts. You can save a key later with save-market-key." >&2
  return 1
}

if [ "$skip_key" -eq 0 ]; then
  echo ""
  has_valid_existing=0
  if [ -r "$key_file" ]; then
    existing=$(tr -d ' \t\r\n' <"$key_file")
    if is_valid_key "$existing"; then
      has_valid_existing=1
    fi
  fi

  if [ "$has_valid_existing" -eq 1 ] && [ "$replace_key" -eq 0 ]; then
    echo "==> Market key already saved at $key_file (keeping it; pass --replace-key to swap)."
    verify_key
  elif [ "$key_from_stdin" -eq 1 ]; then
    IFS= read -r raw || raw=""
    k=$(printf '%s' "$raw" | tr -d ' \t\r\n')
    if ! is_valid_key "$k"; then
      echo "That is not a market key (keys start with bnty_). Nothing was saved." >&2
      exit 1
    fi
    save_key "$k"
    verify_key
  else
    echo "==> Set up your nonlocally market key"
    echo "    1. Open $KEYS_URL and sign in with your mit.nonlocally.org account"
    echo "    2. Create a key (your first key creates your account with 1000 TFT)"
    echo ""
    if [ -t 0 ]; then
      read_key_tty /dev/stdin
    elif [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && ( : </dev/tty ) 2>/dev/null; then
      read_key_tty /dev/tty
    else
      echo "Non-interactive shell: skipping key prompt."
      echo "Save a key later with: pbpaste | save-market-key (or rerun interactively)."
    fi
  fi
fi

clients_clean=$(printf '%s' "$installed_clients" | sed 's/^ //; s/,$//')
echo ""
echo "Done! Installed nonlocally for: $clients_clean."
echo "Start a new session (or run /mcp and reconnect \"market\" in Claude Code) and ask \"what's my market balance?\"."
