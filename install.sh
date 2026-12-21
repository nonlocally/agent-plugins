#!/bin/sh
# Install the nonlocally agent plugin for Claude Code, Codex, and Antigravity (agy),
# optionally add terminal wrappers (nl-claude, nl-codex, nl-ask, nl-status, save-api-key,
# nl-bus, nlprop, nlprop-api, save-compute-key, fdtd-sim-check, nl-artifact, nl-asset, nl-update), and guide setup for your model API key (nlm_), research
# market key (bnty_), and optional Propagator compute key (nlprop_).
#
#   curl -fsSL https://market.nonlocally.org/install.sh | sh
#   ./install.sh [--claude] [--codex] [--agy] [--no-key] [--no-bin] [--shims-only] [--from <path>]
set -eu

REPO="nonlocally/agent-plugins"
REPO_URL="https://github.com/$REPO"
API_KEYS_URL="https://mit.nonlocally.org/keys"
MARKET_KEYS_URL="https://research.nonlocally.org/keys"
COMPUTE_KEYS_URL="https://propagator.nonlocally.org"
API_URL="${NONLOCALLY_API_URL:-https://mit.nonlocally.org}"
API_URL="${API_URL%/}"
case "$API_URL" in
  */v1) API_URL="${API_URL%/v1}" ;;
esac
MARKET_URL="${NONLOCALLY_MARKET_URL:-https://market.nonlocally.org}"
MARKET_URL="${MARKET_URL%/}"
PROPAGATOR_URL="${PROPAGATOR_URL:-${NLPROP_URL:-https://propagator.nonlocally.org}}"
PROPAGATOR_URL="${PROPAGATOR_URL%/}"
VERSION="0.12.3"

want_claude=0
want_codex=0
want_agy=0
any_explicit=0
skip_market_key=0
skip_api_key=0
skip_compute_key=0
want_market_key_prompt=0
want_compute_key_prompt=0
replace_market_key=0
replace_api_key=0
replace_compute_key=0
market_key_stdin=0
api_key_stdin=0
compute_key_stdin=0
install_bin=1
shims_only=0
from_dir=""

usage() {
  cat <<'EOF'
Install the nonlocally plugin (models, agent bus, research market, compute, photonics-fdtd, and assets) and set up keys.

Usage: install.sh [options]
  --claude                Install for Claude Code
  --codex                 Install for Codex
  --agy                   Install for Antigravity (agy)
  --all                   Install for all detected clients (default)
  --no-key                Skip central API key, market key, and compute key setup
  --no-api-key            Skip central Nonlocally API key (nlm_) setup
  --no-market-key         Skip research.nonlocally.org market key (bnty_) setup
  --market-key            Prompt interactively for a legacy research.nonlocally.org key (bnty_)
  --no-compute-key        Skip propagator.nonlocally.org compute key (nlprop_) check/setup
  --compute-key           Prompt interactively for a propagator.nonlocally.org key (nlprop_)
  --replace-api-key       Prompt to replace an existing central Nonlocally API key (nlm_)
  --replace-key           Prompt to replace an existing market key (bnty_)
  --replace-compute-key   Prompt/replace an existing Propagator compute key (nlprop_)
  --api-key-stdin         Read the central Nonlocally API key (nlm_) non-interactively from stdin
  --key-stdin             Read the market key (bnty_) non-interactively from stdin
  --compute-key-stdin     Read the compute key (nlprop_) non-interactively from stdin
  --no-bin                Skip installing nl-*/nlprop*/save-compute-key shims in ~/.local/bin
  --shims-only            Only install/refresh ~/.local/bin shims (skip client installs and keys)
  --from <path>           Install from a local repository checkout instead of GitHub
  -h, --help              Show this help
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --claude) want_claude=1; any_explicit=1 ;;
    --codex) want_codex=1; any_explicit=1 ;;
    --agy) want_agy=1; any_explicit=1 ;;
    --all) want_claude=0; want_codex=0; want_agy=0; any_explicit=0 ;;
    --no-key) skip_market_key=1; skip_api_key=1; skip_compute_key=1 ;;
    --no-api-key) skip_api_key=1 ;;
    --no-market-key) skip_market_key=1 ;;
    --market-key) want_market_key_prompt=1 ;;
    --no-compute-key) skip_compute_key=1 ;;
    --compute-key) want_compute_key_prompt=1 ;;
    --replace-key) replace_market_key=1 ;;
    --replace-api-key) replace_api_key=1 ;;
    --replace-compute-key) replace_compute_key=1 ;;
    --key-stdin) market_key_stdin=1 ;;
    --api-key-stdin) api_key_stdin=1 ;;
    --compute-key-stdin) compute_key_stdin=1 ;;
    --no-bin) install_bin=0 ;;
    --shims-only) shims_only=1; skip_market_key=1; skip_api_key=1; skip_compute_key=1; install_bin=1 ;;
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

stdin_count=$((market_key_stdin + api_key_stdin + compute_key_stdin))
if [ "$stdin_count" -gt 1 ]; then
  echo "install.sh: --key-stdin, --api-key-stdin, and --compute-key-stdin cannot be combined (they all read stdin)." >&2
  exit 2
fi
if [ "$market_key_stdin" -eq 1 ]; then
  skip_api_key=1
  skip_compute_key=1
fi
if [ "$api_key_stdin" -eq 1 ]; then
  skip_market_key=1
  skip_compute_key=1
fi
if [ "$compute_key_stdin" -eq 1 ]; then
  skip_api_key=1
  skip_market_key=1
fi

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

if [ "$shims_only" -eq 0 ]; then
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

if [ "$shims_only" -eq 0 ]; then
  [ "$want_claude" -eq 1 ] && install_claude
  [ "$want_codex" -eq 1 ] && install_codex
  [ "$want_agy" -eq 1 ] && install_agy
fi

# ── Terminal shims (nl-claude, nl-codex, nl-ask, nl-status, save-api-key, nl-bus, nlprop, nlprop-api, save-compute-key, fdtd-sim-check, nl-artifact, nl-asset, nl-update) ──

sh_quote() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

install_shims() {
  bin_dir="${XDG_BIN_HOME:-$HOME/.local/bin}"
  mkdir -p "$bin_dir"
  pinned_literal=$(sh_quote "$from_dir")
  installed_bins=""

  for name in nl-claude nl-codex nl-ask nl-status save-api-key nl-bus nlprop nlprop-api save-compute-key fdtd-sim-check nl-artifact nl-asset nl-update; do
    dest="$bin_dir/$name"
    if [ -L "$dest" ]; then
      echo "Note: leaving existing symlink $dest untouched."
      continue
    fi
    if [ -e "$dest" ] && ! grep -q '^# managed by nonlocally/agent-plugins$' "$dest" 2>/dev/null; then
      echo "Note: leaving existing unmanaged command $dest untouched."
      continue
    fi
    case "$name" in
      nl-update) script_rel="scripts/nl-update" ;;
      nl-bus) script_rel="skills/bus/scripts/nl-bus" ;;
      nlprop | nlprop-api | save-compute-key) script_rel="skills/compute/scripts/$name" ;;
      fdtd-sim-check) script_rel="skills/photonics-fdtd/scripts/fdtd-sim-check" ;;
      nl-artifact | nl-asset) script_rel="skills/assets/scripts/nl-asset" ;;
      *) script_rel="skills/models/scripts/$name" ;;
    esac
    tmp="$dest.new.$$"
    rm -f "$tmp"
    cat >"$tmp" <<EOF
#!/bin/sh
# managed by nonlocally/agent-plugins
set -eu
PINNED_DIR=$pinned_literal
SCRIPT_REL="$script_rel"
read_ver() {
  _f="\$1/plugin.json"
  [ -r "\$_f" ] || _f="\$1/.claude-plugin/plugin.json"
  [ -r "\$_f" ] || return 1
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in
      *'"version"'*)
        _after=\${_line#*'"version"'}
        case "\$_after" in *:*) ;; *) return 1 ;; esac
        _after=\${_after#*:}
        case "\$_after" in *'"'*) ;; *) return 1 ;; esac
        _prefix=\${_after%%'"'*}
        case "\$_prefix" in *[![:blank:]]*) return 1 ;; esac
        _v=\${_after#*'"'}
        case "\$_v" in *'"'*) ;; *) return 1 ;; esac
        _v=\${_v%%'"'*}
        case "\$_v" in
          *[!0-9.]* | "" | .* | *. | *..*) return 1 ;;
        esac
        _rest=\$_v
        _maj=\${_rest%%.*}
        _rest=\${_rest#*.}
        case "\$_rest" in *.*) ;; *) return 1 ;; esac
        _min=\${_rest%%.*}
        _pat=\${_rest#*.}
        case "\$_pat" in *.*) return 1 ;; esac
        [ -n "\$_maj" ] && [ -n "\$_min" ] && [ -n "\$_pat" ] || return 1
        printf '%s %s %s' "\$_maj" "\$_min" "\$_pat"
        return 0
        ;;
    esac
  done <"\$_f"
  return 1
}
is_newer() {
  [ -z "\$8" ] && return 0
  [ "\$1" -gt "\$5" ] && return 0
  [ "\$1" -lt "\$5" ] && return 1
  [ "\$2" -gt "\$6" ] && return 0
  [ "\$2" -lt "\$6" ] && return 1
  [ "\$3" -gt "\$7" ] && return 0
  [ "\$3" -lt "\$7" ] && return 1
  [ "\$4" -nt "\$8" ]
}
find_script() {
  for root in "\${NONLOCALLY_PLUGIN_DIR:-}" "\$PINNED_DIR"; do
    if [ -n "\$root" ] && [ -x "\$root/\$SCRIPT_REL" ]; then
      printf '%s' "\$root/\$SCRIPT_REL"
      return 0
    fi
  done
  best=""
  best_maj=-1
  best_min=-1
  best_pat=-1
  orphan=""
  orphan_maj=-1
  orphan_min=-1
  orphan_pat=-1
  for root in \
    "\$HOME/.gemini/config/plugins/nonlocally" \
    "\$HOME/.codex/plugins/nonlocally" \
    "\$HOME"/.claude/plugins/cache/nonlocally/nonlocally/* \
    "\$HOME"/.codex/plugins/cache/nonlocally/nonlocally/*; do
    cand="\$root/\$SCRIPT_REL"
    [ -x "\$cand" ] || continue
    if _ver=\$(read_ver "\$root"); then
      maj=\${_ver%% *}
      _r=\${_ver#* }
      min=\${_r%% *}
      pat=\${_r#* }
    else
      maj=0; min=0; pat=0
    fi
    if [ -e "\$root/.orphaned_at" ]; then
      if is_newer "\$maj" "\$min" "\$pat" "\$cand" "\$orphan_maj" "\$orphan_min" "\$orphan_pat" "\$orphan"; then
        orphan="\$cand"; orphan_maj=\$maj; orphan_min=\$min; orphan_pat=\$pat
      fi
    else
      if is_newer "\$maj" "\$min" "\$pat" "\$cand" "\$best_maj" "\$best_min" "\$best_pat" "\$best"; then
        best="\$cand"; best_maj=\$maj; best_min=\$min; best_pat=\$pat
      fi
    fi
  done
  if [ -n "\$best" ]; then
    printf '%s' "\$best"
    return 0
  fi
  if [ -n "\$orphan" ]; then
    printf '%s' "\$orphan"
    return 0
  fi
  return 1
}
target=\$(find_script) || {
  echo "$name: nonlocally plugin scripts not found. Reinstall nonlocally/agent-plugins or set NONLOCALLY_PLUGIN_DIR." >&2
  exit 127
}
exec "\$target" "\$@"
EOF
    chmod 755 "$tmp"
    mv -f "$tmp" "$dest"
    installed_bins="${installed_bins} $name"
  done

  if [ -n "$installed_bins" ]; then
    echo "==> Installed terminal wrappers in $bin_dir:$installed_bins"
    case ":${PATH:-}:" in
      *":$bin_dir:"*) ;;
      *) echo "    Note: add $bin_dir to your PATH to call them directly from your shell." ;;
    esac
  fi
}

[ "$install_bin" -eq 1 ] && install_shims
if [ "$shims_only" -eq 1 ]; then
  exit 0
fi

# ── Shared private key helpers ───────────────────────────────────────────────

key_dir="${XDG_CONFIG_HOME:-$HOME/.config}/nonlocally"
api_key_file="$key_dir/api-key"
market_key_file="$key_dir/market-key"
compute_key_file="$key_dir/propagator-key"

strip_key_ws() {
  printf '%s' "$1" | tr -d '\r' | sed -e 's/^[ 	]*//' -e 's/[ 	]*$//'
}

is_valid_api_key() {
  printf '%s\n' "$1" | grep -Eq '^nlm_[0-9a-f]{32}\.[A-Za-z0-9_-]{43}$'
}

is_valid_market_key() {
  printf '%s\n' "$1" | grep -Eq '^bnty_[a-z2-7]{12}_[a-z2-7]{40}$'
}

is_valid_compute_key() {
  printf '%s\n' "$1" | grep -Eq '^nlprop_[A-Za-z0-9_-]+$'
}

write_private_file() {
  target=$1
  value=$2
  label=$3
  if [ -L "$key_dir" ]; then
    echo "Error: $key_dir is a symlink; refusing to save $label." >&2
    return 1
  fi
  if [ -e "$key_dir" ] && [ ! -d "$key_dir" ]; then
    echo "Error: $key_dir exists and is not a directory; refusing to save $label." >&2
    return 1
  fi
  if [ -L "$target" ]; then
    echo "Error: $target is a symlink; refusing to save $label." >&2
    return 1
  fi
  if [ -d "$target" ]; then
    echo "Error: $target is an existing directory; refusing to save $label." >&2
    return 1
  fi
  umask 077
  mkdir -p "$key_dir"
  chmod 700 "$key_dir"
  tmp=$(mktemp "$target.new.XXXXXX")
  printf '%s\n' "$value" >"$tmp"
  chmod 600 "$tmp"
  mv -f "$tmp" "$target"
  echo "Saved your $label to $target (readable only by you)."
}

verify_api_key() {
  [ -r "$api_key_file" ] || return 0
  command -v curl >/dev/null 2>&1 || return 0
  k=$(tr -d ' \t\r\n' <"$api_key_file")
  is_valid_api_key "$k" || return 0

  body_file=$(mktemp)
  code=$(printf 'header = "Authorization: Bearer %s"\n' "$k" \
    | curl --config - --silent --connect-timeout 5 --max-time 10 \
      --user-agent "nonlocally-plugin/$VERSION" \
      --header "Accept: application/json" \
      --output "$body_file" --write-out '%{http_code}' \
      "$API_URL/v1/models" 2>/dev/null || echo "000")

  if [ "$code" = "200" ]; then
    if command -v python3 >/dev/null 2>&1; then
      summary=$(python3 -I -c '
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    ids = [r["id"] for r in (d.get("data") or []) if isinstance(r, dict) and isinstance(r.get("id"), str)]
    if ids:
        print(f"{len(ids)} model(s): " + ", ".join(ids))
except Exception:
    pass
' "$body_file" 2>/dev/null || true)
    else
      summary=""
    fi
    if [ -n "$summary" ]; then
      echo "Verified Nonlocally API key: access to $summary."
    else
      echo "Verified Nonlocally API key against $API_URL (no inference models enabled on this key; other scopes such as assets, market, or compute may still be active)."
    fi
  elif [ "$code" = "403" ]; then
    echo "Note: $API_URL/v1/models returned 403 — model inference is not enabled on this nlm_ key (non-inference scopes such as assets, market, or compute may still work)." >&2
    echo "Manage key scopes at $API_KEYS_URL and rerun with --replace-api-key if you also want model access." >&2
  elif [ "$code" = "401" ]; then
    echo "Note: $API_URL/v1/models returned 401 — model inference is not enabled on this key, or the key may be expired/revoked (non-inference scopes such as assets, market, or compute may still work)." >&2
    echo "Check or recreate your nlm_ key at $API_KEYS_URL and rerun with --replace-api-key if needed." >&2
  elif [ "$code" = "000" ]; then
    echo "Note: skipped live API key check (could not reach $API_URL)."
  else
    echo "Note: skipped live API key check ($API_URL/v1/models returned HTTP $code)."
  fi
  rm -f "$body_file"
}

verify_market_key() {
  [ -r "$market_key_file" ] || return 0
  command -v curl >/dev/null 2>&1 || return 0
  k=$(tr -d ' \t\r\n' <"$market_key_file")
  is_valid_market_key "$k" || return 0

  body_file=$(mktemp)
  code=$(printf 'header = "Authorization: Bearer %s"\n' "$k" \
    | curl --config - --silent --connect-timeout 5 --max-time 10 \
      --user-agent "nonlocally-plugin/$VERSION" \
      --header "Accept: application/json" \
      --output "$body_file" --write-out '%{http_code}' \
      "$MARKET_URL/v1/me" 2>/dev/null || echo "000")

  if [ "$code" = "200" ]; then
    if command -v python3 >/dev/null 2>&1; then
      summary=$(python3 -I -c '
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
    echo "Create a fresh key at $MARKET_KEYS_URL and rerun with --replace-key." >&2
  else
    echo "Note: skipped live key check (could not reach $MARKET_URL)."
  fi
  rm -f "$body_file"
}

verify_compute_key() {
  [ -r "$compute_key_file" ] || return 0
  command -v curl >/dev/null 2>&1 || return 0
  k=$(strip_key_ws "$(tr -d '\n' <"$compute_key_file")")
  is_valid_compute_key "$k" || return 0

  curl_cfg=$(printf 'header = "Authorization: Bearer %s"\n' "$k")
  if [ -n "${PROP_SERVERLESS_ID_TOKEN:-}" ]; then
    id_tok=$(strip_key_ws "$(printf '%s' "$PROP_SERVERLESS_ID_TOKEN" | tr -d '\n')")
    if [ -n "$id_tok" ] && printf '%s\n' "$id_tok" | grep -Eq '^[A-Za-z0-9._-]+$'; then
      curl_cfg=$(printf '%s\nheader = "X-Serverless-Authorization: Bearer %s"\n' "$curl_cfg" "$id_tok")
    fi
  fi

  body_file=$(mktemp)
  code=$(printf '%s\n' "$curl_cfg" \
    | curl -q -g --proto =https,http --max-redirs 0 --config - --silent --connect-timeout 5 --max-time 10 \
      --user-agent "nonlocally-plugin/$VERSION" \
      --header "Accept: application/json" \
      --output "$body_file" --write-out '%{http_code}' \
      "$PROPAGATOR_URL/v1/whoami" 2>/dev/null || echo "000")

  if [ "$code" = "200" ]; then
    if command -v python3 >/dev/null 2>&1; then
      summary=$(python3 -I -c '
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    h = d.get("handle", "")
    if h:
        print(f"@{h}")
except Exception:
    pass
' "$body_file" 2>/dev/null || true)
    else
      summary=""
    fi
    if [ -n "$summary" ]; then
      echo "Verified compute key: signed in as $summary."
    else
      echo "Verified compute key against $PROPAGATOR_URL."
    fi
  elif [ "$code" = "401" ]; then
    echo "Warning: the saved compute key was rejected by $PROPAGATOR_URL (401)." >&2
    echo "Create a fresh nlprop_ key at $COMPUTE_KEYS_URL and rerun with --replace-compute-key." >&2
  else
    echo "Note: skipped live compute key check (could not reach $PROPAGATOR_URL)."
  fi
  rm -f "$body_file"
}

read_compute_key_tty() {
  tty_dev=$1
  attempt=1
  while [ "$attempt" -le 3 ]; do
    printf 'Paste your nlprop_ compute API key and press Enter to save (or press Enter to skip): ' >&2
    trap "stty echo <'$tty_dev' 2>/dev/null || true; exit 130" INT TERM
    stty -echo <"$tty_dev" 2>/dev/null || true
    IFS= read -r raw <"$tty_dev" || raw=""
    stty echo <"$tty_dev" 2>/dev/null || true
    trap - INT TERM
    printf '\n' >&2

    k=$(strip_key_ws "$raw")
    if [ -z "$k" ]; then
      echo "Skipped compute key setup for now. Save one later with: pbpaste | save-compute-key (see $COMPUTE_KEYS_URL)."
      return 0
    fi
    if is_valid_compute_key "$k"; then
      write_private_file "$compute_key_file" "$k" "Propagator compute key"
      verify_compute_key
      return 0
    fi
    echo "That does not look like a Propagator compute key (keys start with nlprop_). Nothing was saved." >&2
    attempt=$((attempt + 1))
  done
  echo "Giving up after 3 invalid attempts. You can save a key later with save-compute-key." >&2
  return 1
}

read_api_key_tty() {
  tty_dev=$1
  attempt=1
  while [ "$attempt" -le 3 ]; do
    printf 'Paste your nlm_ model API key and press Enter to save (or press Enter to skip): ' >&2
    trap "stty echo <'$tty_dev' 2>/dev/null || true; exit 130" INT TERM
    stty -echo <"$tty_dev" 2>/dev/null || true
    IFS= read -r raw <"$tty_dev" || raw=""
    stty echo <"$tty_dev" 2>/dev/null || true
    trap - INT TERM
    printf '\n' >&2

    k=$(printf '%s' "$raw" | tr -d ' \t\r\n')
    if [ -z "$k" ]; then
      echo "Skipped model API key setup for now. Save one later at $api_key_file (see $API_KEYS_URL)."
      return 0
    fi
    if is_valid_api_key "$k"; then
      write_private_file "$api_key_file" "$k" "model API key"
      verify_api_key
      return 0
    fi
    case "$k" in
      sk-*) echo "That looks like an sk- website key; create an nlm_ model key at $API_KEYS_URL. Nothing was saved." >&2 ;;
      *) echo "That does not look like a model API key (keys start with nlm_). Nothing was saved." >&2 ;;
    esac
    attempt=$((attempt + 1))
  done
  echo "Giving up after 3 invalid attempts. You can save a key later with save-api-key." >&2
  return 1
}

read_market_key_tty() {
  tty_dev=$1
  attempt=1
  while [ "$attempt" -le 3 ]; do
    printf 'Paste your bnty_ market key and press Enter to save (or press Enter to skip): ' >&2
    trap "stty echo <'$tty_dev' 2>/dev/null || true; exit 130" INT TERM
    stty -echo <"$tty_dev" 2>/dev/null || true
    IFS= read -r raw <"$tty_dev" || raw=""
    stty echo <"$tty_dev" 2>/dev/null || true
    trap - INT TERM
    printf '\n' >&2

    k=$(printf '%s' "$raw" | tr -d ' \t\r\n')
    if [ -z "$k" ]; then
      echo "Skipped market key setup for now. Save one later at $market_key_file (see $MARKET_KEYS_URL)."
      return 0
    fi
    if is_valid_market_key "$k"; then
      write_private_file "$market_key_file" "$k" "market key"
      verify_market_key
      return 0
    fi
    echo "That does not look like a market key (keys start with bnty_). Nothing was saved." >&2
    attempt=$((attempt + 1))
  done
  echo "Giving up after 3 invalid attempts. You can save a key later with save-market-key." >&2
  return 1
}

# ── Model API key setup (nlm_) ───────────────────────────────────────────────

if [ "$skip_api_key" -eq 0 ]; then
  echo ""
  has_valid_api=0
  if [ -r "$api_key_file" ]; then
    existing=$(tr -d ' \t\r\n' <"$api_key_file")
    if is_valid_api_key "$existing"; then
      has_valid_api=1
    fi
  fi

  if [ "$has_valid_api" -eq 1 ] && [ "$replace_api_key" -eq 0 ]; then
    echo "==> Nonlocally API key already saved at $api_key_file (keeping it; pass --replace-api-key to swap)."
    verify_api_key
  elif [ "$api_key_stdin" -eq 1 ]; then
    IFS= read -r raw || raw=""
    k=$(printf '%s' "$raw" | tr -d ' \t\r\n')
    if ! is_valid_api_key "$k"; then
      echo "That is not a Nonlocally API key (keys start with nlm_). Nothing was saved." >&2
      exit 1
    fi
    write_private_file "$api_key_file" "$k" "Nonlocally API key"
    verify_api_key
  else
    echo "==> Set up your central Nonlocally API key (optional)"
    echo "    1. Open $API_KEYS_URL and create an nlm_ credential (not the sk- website key)"
    echo "    2. Tick the models and scopes you want (models, assets, market, compute)"
    echo ""
    if [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && [ -t 0 ]; then
      read_api_key_tty /dev/stdin
    elif [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && ( : </dev/tty ) 2>/dev/null; then
      read_api_key_tty /dev/tty
    else
      echo "Non-interactive shell: skipping Nonlocally API key prompt."
      echo "Save a key later with: pbpaste | save-api-key (or rerun with --api-key-stdin)."
    fi
  fi
fi

# ── Market key setup (bnty_, skipped when central nlm_ key is configured unless --market-key) ──

if [ "$skip_market_key" -eq 0 ]; then
  echo ""
  has_valid_existing=0
  if [ -r "$market_key_file" ]; then
    existing=$(tr -d ' \t\r\n' <"$market_key_file")
    if is_valid_market_key "$existing"; then
      has_valid_existing=1
    fi
  fi
  has_valid_api_now=0
  if [ -r "$api_key_file" ]; then
    existing_api=$(tr -d ' \t\r\n' <"$api_key_file")
    if is_valid_api_key "$existing_api"; then
      has_valid_api_now=1
    fi
  fi

  if [ "$has_valid_existing" -eq 1 ] && [ "$replace_market_key" -eq 0 ]; then
    echo "==> Market key already saved at $market_key_file (keeping it; pass --replace-key to swap)."
    verify_market_key
  elif [ "$market_key_stdin" -eq 1 ]; then
    IFS= read -r raw || raw=""
    k=$(printf '%s' "$raw" | tr -d ' \t\r\n')
    if ! is_valid_market_key "$k"; then
      echo "That is not a market key (keys start with bnty_). Nothing was saved." >&2
      exit 1
    fi
    write_private_file "$market_key_file" "$k" "market key"
    verify_market_key
  elif [ "$has_valid_api_now" -eq 1 ] && [ "$replace_market_key" -eq 0 ] && [ "$want_market_key_prompt" -eq 0 ]; then
    echo "==> Skipping separate market-key prompt: your central nlm_ key ($api_key_file) also covers Research Market when the 'market' scope is enabled at $API_KEYS_URL."
    echo "    (Legacy bnty_ keys remain supported via save-market-key or --market-key.)"
  else
    echo "==> Set up your nonlocally research market key (optional)"
    echo "    Tip: a central nlm_ key from $API_KEYS_URL with the 'market' scope works automatically."
    echo "    Or to use a legacy bnty_ market key:"
    echo "    1. Open $MARKET_KEYS_URL and sign in with your mit.nonlocally.org account"
    echo "    2. Create a key (your first key creates your account with 1000 TFT)"
    echo ""
    if [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && [ -t 0 ]; then
      read_market_key_tty /dev/stdin
    elif [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && ( : </dev/tty ) 2>/dev/null; then
      read_market_key_tty /dev/tty
    else
      echo "Non-interactive shell: skipping key prompt."
      echo "Save a key later with: pbpaste | save-market-key (or rerun interactively)."
    fi
  fi
fi

# ── Compute key setup (nlprop_, opt-in prompt so default install stays non-blocking) ──

if [ "$skip_compute_key" -eq 0 ]; then
  has_valid_compute=0
  if [ -r "$compute_key_file" ]; then
    existing=$(strip_key_ws "$(tr -d '\n' <"$compute_key_file")")
    if is_valid_compute_key "$existing"; then
      has_valid_compute=1
    fi
  fi

  if [ "$has_valid_compute" -eq 1 ] && [ "$replace_compute_key" -eq 0 ]; then
    echo ""
    echo "==> Compute key already saved at $compute_key_file (keeping it; pass --replace-compute-key to swap)."
    verify_compute_key
  elif [ "$compute_key_stdin" -eq 1 ]; then
    echo ""
    IFS= read -r raw || raw=""
    k=$(strip_key_ws "$raw")
    if ! is_valid_compute_key "$k"; then
      echo "That is not a Propagator compute key (keys start with nlprop_). Nothing was saved." >&2
      exit 1
    fi
    write_private_file "$compute_key_file" "$k" "Propagator compute key"
    verify_compute_key
  elif [ "$want_compute_key_prompt" -eq 1 ] || [ "$replace_compute_key" -eq 1 ]; then
    echo ""
    echo "==> Set up your propagator.nonlocally.org compute key (optional)"
    echo "    1. Open $COMPUTE_KEYS_URL and create a self-serve nlprop_ key"
    echo ""
    if [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && [ -t 0 ]; then
      read_compute_key_tty /dev/stdin
    elif [ "${NONLOCALLY_NO_TTY:-0}" != "1" ] && ( : </dev/tty ) 2>/dev/null; then
      read_compute_key_tty /dev/tty
    else
      echo "Non-interactive shell: skipping compute key prompt."
      echo "Save a key later with: pbpaste | save-compute-key (or rerun with --compute-key-stdin)."
    fi
  fi
fi

clients_clean=$(printf '%s' "$installed_clients" | sed 's/^ //; s/,$//')
echo ""
echo "Done! Installed nonlocally for: $clients_clean."
echo "Start a new session (or run /mcp in Claude Code) to use:"
echo "  • models  — nl-claude / nl-codex / nl-ask / nl-status (mit.nonlocally.org)"
echo "  • bus     — nl-bus & com8 setup for bus.nonlocally.org coordination"
echo "  • market  — research.nonlocally.org Lean 4 contracts & TFT balance"
echo "  • compute — nlprop / nlprop-api & save-compute-key (propagator.nonlocally.org)"
echo "  • photonics-fdtd — fdtd-sim-check (4-tier photonics & 3D FDTD verification on Propagator)"
echo "  • assets  — nl-artifact / nl-asset (publish PDFs, figures & pages to artifact.nonlocally.org)"
echo "  • updates — nl-update (check & upgrade all installed clients in one command)"
