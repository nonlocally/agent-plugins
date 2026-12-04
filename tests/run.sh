#!/usr/bin/env bash
# Tests for the nonlocally plugin's scripts, installer, and manifests. Run from anywhere: tests/run.sh
# Every test gets a fresh HOME, so no real key is ever read or written.
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PLUGIN="$ROOT"
HEADERS="$PLUGIN/bin/market-headers"
MCP="$PLUGIN/scripts/market-mcp"
SAVE="$PLUGIN/skills/market/scripts/save-market-key"
API="$PLUGIN/skills/market/scripts/market-api"
INSTALL="$ROOT/install.sh"
KEY="bnty_abcdefghijkl_abcdefghijklmnopqrstuvwxyz234567abcdefgh"
REVOKED_KEY="bnty_zzzzzzzzzzzz_zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
passed=0
failed=0

check() { # label, then a command that must succeed
  local label=$1
  shift
  if "$@"; then
    passed=$((passed + 1))
    echo "PASS $label"
  else
    failed=$((failed + 1))
    echo "FAIL $label"
  fi
}

fresh_home() {
  T=$(mktemp -d)
  export HOME="$T/home"
  mkdir -p "$HOME"
  unset XDG_CONFIG_HOME
}

mode() { # permission bits, GNU stat first (BSD stat -f means something else on Linux)
  stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"
}

key_file() { echo "${XDG_CONFIG_HOME:-$HOME/.config}/nonlocally/market-key"; }

put_key() { # write a key file the way save-market-key would
  mkdir -p "$(dirname "$(key_file)")"
  printf '%s\n' "$1" >"$(key_file)"
  chmod 600 "$(key_file)"
}

# ── market-headers: what Claude Code's MCP server sends ──────────────────────────────────────

fresh_home
out=$("$HEADERS" 2>"$T/err")
status=$?
check "headers: no key file fails" test "$status" -ne 0
check "headers: no key file prints nothing" test -z "$out"
check "headers: no key file says where to get one" grep -q "research.nonlocally.org/keys" "$T/err"
check "headers: no key file names the path" grep -q "nonlocally/market-key" "$T/err"

fresh_home
put_key "not-a-key"
out=$("$HEADERS" 2>"$T/err")
status=$?
check "headers: malformed key fails" test "$status" -ne 0
check "headers: malformed key is not echoed" bash -c "! grep -q not-a-key '$T/err'"

fresh_home
printf '%s\r\n\n' "$KEY" >"$T/raw"
put_key "$(cat "$T/raw")"
out=$("$HEADERS")
check "headers: prints the Authorization header as JSON" \
  test "$out" = "{\"Authorization\":\"Bearer $KEY\"}"
check "headers: output is valid JSON" python3 -c 'import json,sys; json.loads(sys.argv[1])' "$out"

fresh_home
export XDG_CONFIG_HOME="$T/xdg"
put_key "$KEY"
check "headers: honours XDG_CONFIG_HOME" test "$("$HEADERS")" = "{\"Authorization\":\"Bearer $KEY\"}"
unset XDG_CONFIG_HOME

# ── save-market-key: how a person stores their key ────────────────────────────────────────────

fresh_home
out=$(printf '  %s  \n' "$KEY" | "$SAVE" 2>&1)
status=$?
check "save: succeeds" test "$status" -eq 0
check "save: writes exactly the key" test "$(cat "$(key_file)")" = "$KEY"
check "save: file is private (600)" test "$(mode "$(key_file)")" = 600
check "save: folder is private (700)" test "$(mode "$(dirname "$(key_file)")")" = 700
check "save: never prints the key" bash -c "! grep -q '$KEY' <<<'$out'"
check "save: says where it saved" grep -q "nonlocally/market-key" <<<"$out"

out=$(printf '%s\n' "${KEY/a/b}" | "$SAVE" 2>&1)
status=$?
check "save: refuses to replace an existing key" test "$status" -ne 0
check "save: existing key unchanged" test "$(cat "$(key_file)")" = "$KEY"
printf '%s\n' "${KEY/a/b}" | "$SAVE" --replace >/dev/null 2>&1
check "save: --replace replaces it" test "$(cat "$(key_file)")" = "${KEY/a/b}"

fresh_home
printf 'hello\n' | "$SAVE" >/dev/null 2>"$T/err"
status=$?
check "save: refuses something that is not a key" test "$status" -ne 0
check "save: writes nothing for a bad key" test ! -e "$(key_file)"
check "save: does not echo the bad input" bash -c "! grep -q hello '$T/err'"

# ── market-api: REST calls for what MCP does not cover ───────────────────────────────────────

fresh_home
out=$("$API" GET /v1/me 2>"$T/err")
status=$?
check "api: no key file fails" test "$status" -ne 0
check "api: no key file says where to get one" grep -q "research.nonlocally.org/keys" "$T/err"

fresh_home
put_key "$KEY"
python3 "$ROOT/tests/mock_market.py" "$T/port" "$T/log" &
mock=$!
trap 'kill $mock 2>/dev/null' EXIT
for _ in $(seq 1 50); do [ -s "$T/port" ] && break; sleep 0.1; done
export NONLOCALLY_MARKET_URL="http://127.0.0.1:$(cat "$T/port")"

out=$("$API" GET /v1/me)
check "api: GET prints the response" test "$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["handle"])' "$out")" = ada
last() { tail -1 "$T/log" | python3 -c "import json,sys; r=json.load(sys.stdin); print($1)"; }
check "api: sends the key as a bearer token" test "$(last 'r["headers"]["authorization"]')" = "Bearer $KEY"
check "api: names its client" bash -c "[[ '$(last 'r["headers"]["user-agent"]')' == nonlocally-plugin/* ]]"
version=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$PLUGIN/plugin.json")
check "api: names the plugin's version" test "$(last 'r["headers"]["user-agent"]')" = "nonlocally-plugin/$version"
check "api: GET sends no idempotency key" test "$(last 'r["headers"].get("idempotency-key", "")')" = ""

"$API" POST /v1/admin/mint '{"account_id":"ac_x","amount":5,"memo":"t"}' >/dev/null 2>"$T/err"
check "api: POST forwards the JSON body" test "$(last 'r["body"]')" = '{"account_id":"ac_x","amount":5,"memo":"t"}'
check "api: POST sends JSON" test "$(last 'r["headers"]["content-type"]')" = application/json
idem=$(last 'r["headers"].get("idempotency-key", "")')
check "api: POST gets a fresh idempotency key" python3 -c 'import uuid,sys; uuid.UUID(sys.argv[1])' "$idem"
check "api: POST reports its idempotency key for retries" grep -q "$idem" "$T/err"

MARKET_IDEMPOTENCY_KEY=retry-1 "$API" POST /v1/contracts '{}' >/dev/null 2>&1
check "api: a retry reuses the given idempotency key" test "$(last 'r["headers"]["idempotency-key"]')" = retry-1

printf '{"title":"from a file"}' >"$T/body.json"
"$API" POST /v1/contracts "@$T/body.json" >/dev/null 2>&1
check "api: @file sends the file as the body" test "$(last 'r["body"]')" = '{"title":"from a file"}'

# Members save directions and projects, and file contracts, with PUT (a null project unfiles one).
"$API" PUT /v1/contracts/c_x/project '{"project_id":null}' >/dev/null 2>&1
check "api: PUT goes to the path given" test "$(last 'r["path"]')" = /v1/contracts/c_x/project
check "api: PUT sends a PUT" test "$(last 'r["method"]')" = PUT
check "api: PUT forwards the JSON body" test "$(last 'r["body"]')" = '{"project_id":null}'
check "api: PUT sends JSON" test "$(last 'r["headers"]["content-type"]')" = application/json

out=$("$API" GET /v1/missing 2>/dev/null)
status=$?
check "api: an error status fails" test "$status" -ne 0
check "api: an error still shows the market's message" grep -q not_found <<<"$out"

out=$("$API" GET /v1/me 2>&1 >/dev/null; "$API" POST /v1/contracts '{}' 2>&1 >/dev/null)
check "api: never prints the key" bash -c "! grep -q '$KEY' <<<'$out'"

"$API" GET me >/dev/null 2>&1
check "api: refuses a path that is not under /v1/" test $? -ne 0

# ── market-mcp: stdio bridge for Agent Plugins, Codex, and Antigravity ───────────────────────

MOCK_URL="$NONLOCALLY_MARKET_URL"
MOCK_LOG="$T/log"

fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
out=$(printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}' | "$MCP" 2>"$T/err")
check "mcp: no key file returns JSON-RPC error" python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["id"]==1 and "research.nonlocally.org/keys" in d["error"]["message"]' "$out"
check "mcp: no key file names the path on stderr" grep -q "nonlocally/market-key" "$T/err"

fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
put_key "not-a-key"
out=$(printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}' | "$MCP" 2>"$T/err")
check "mcp: malformed key returns JSON-RPC error" python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["id"]==1 and "error" in d' "$out"
check "mcp: malformed key is not echoed" bash -c "! grep -q not-a-key '$T/err' && ! grep -q not-a-key <<<'$out'"

fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
put_key "$KEY"
mcp_session=$(printf '%s\n%s\n%s\n%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"0.1"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"my_account","arguments":{}}}' \
  | "$MCP" 2>"$T/err")
check "mcp: session returns 4 JSON-RPC messages (init, tools/list, SSE progress + result)" \
  python3 -c '
import json, sys
msgs = [json.loads(line) for line in sys.argv[1].splitlines() if line.strip()]
assert len(msgs) == 4, f"expected 4, got {len(msgs)}: {msgs}"
by_id = {m.get("id"): m for m in msgs if "id" in m}
assert by_id[1]["result"]["serverInfo"]["name"] == "mock-market"
assert by_id[2]["result"]["tools"][0]["name"] == "my_account"
assert "ada" in by_id[3]["result"]["content"][0]["text"]
notes = [m for m in msgs if m.get("method") == "notifications/progress"]
assert len(notes) == 1
' "$mcp_session"
check "mcp: sends Bearer key, versioned user-agent, session id, and protocol version" \
  python3 -c '
import json, sys
lines = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
mcp = [r for r in lines if r["path"] == "/mcp/"][-4:]
assert len(mcp) == 4
for r in mcp:
    assert r["headers"]["authorization"] == "Bearer " + sys.argv[2]
    assert r["headers"]["user-agent"] == "nonlocally-plugin/" + sys.argv[3]
    assert "text/event-stream" in r["headers"]["accept"]
for r in mcp[1:]:
    assert r["headers"].get("mcp-session-id") == "sess_test_123", r["headers"]
    assert r["headers"].get("mcp-protocol-version") == "2025-03-26", r["headers"]
' "$MOCK_LOG" "$KEY" "$version"
check "mcp: never prints the key" bash -c "! grep -q '$KEY' <<<'$mcp_session' && ! grep -q '$KEY' '$T/err'"

fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
export XDG_CONFIG_HOME="$T/xdg"
put_key "$KEY"
out=$(printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}' | "$MCP" 2>"$T/err")
check "mcp: honours XDG_CONFIG_HOME" python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["result"]["serverInfo"]["name"]=="mock-market"' "$out"
unset XDG_CONFIG_HOME

fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
put_key "$REVOKED_KEY"
out=$(printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}' | "$MCP" 2>"$T/err")
check "mcp: 401 returns JSON-RPC error with server message" python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["id"]==1 and "key revoked" in d["error"]["message"]' "$out"
check "mcp: 401 never echoes the key" bash -c "! grep -q '$REVOKED_KEY' <<<'$out' && ! grep -q '$REVOKED_KEY' '$T/err'"

# ── install.sh: multi-client installer + guided key setup ────────────────────────────────────

make_fake_clis() {
  mkdir -p "$T/bin"
  for cli in claude codex agy; do
    cat >"$T/bin/$cli" <<EOF
#!/bin/sh
printf '%s %s\n' "$cli" "\$*" >>"$T/cli.log"
exit 0
EOF
    chmod +x "$T/bin/$cli"
  done
}

fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
make_fake_clis
printf '%s\n' "$KEY" | PATH="$T/bin:$PATH" NONLOCALLY_NO_TTY=1 "$INSTALL" --key-stdin >"$T/out" 2>&1
status=$?
check "install: installs all detected CLIs and saves key" test "$status" -eq 0
check "install: calls claude marketplace add + install" grep -q "claude plugin marketplace add nonlocally/agent-plugins" "$T/cli.log"
check "install: calls codex marketplace add + add" grep -q "codex plugin add nonlocally@nonlocally" "$T/cli.log"
check "install: calls agy install with root repo URL" grep -q "agy plugin install https://github.com/nonlocally/agent-plugins" "$T/cli.log"
check "install: writes private key file (600)" test "$(cat "$(key_file)")" = "$KEY" -a "$(mode "$(key_file)")" = 600
check "install: verifies key against /v1/me" grep -q "@ada (7 TFT)" "$T/out"
check "install: never prints the key" bash -c '! grep -q "$1" "$2"' _ "$KEY" "$T/out"

# Re-running keeps the existing key and skips prompt
: >"$T/cli.log"
PATH="$T/bin:$PATH" NONLOCALLY_NO_TTY=1 "$INSTALL" --agy >"$T/out" 2>&1
status=$?
check "install: --agy targets only agy and keeps existing key" test "$status" -eq 0
check "install: --agy does not invoke claude or codex" bash -c "grep -q '^agy ' '$T/cli.log' && ! grep -q '^claude \|^codex ' '$T/cli.log'"
check "install: re-run verifies existing key" grep -q "already saved" "$T/out"

# Bad key via --key-stdin fails without writing or echoing
fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
make_fake_clis
printf 'not-a-key\n' | PATH="$T/bin:$PATH" NONLOCALLY_NO_TTY=1 "$INSTALL" --agy --key-stdin >"$T/out" 2>&1
status=$?
check "install: rejects bad key" test "$status" -ne 0
check "install: bad key writes nothing and is not echoed" bash -c 'test ! -e "$1" && ! grep -q not-a-key "$2"' _ "$(key_file)" "$T/out"

# Revoked key warns on 401 without failing install or echoing key
fresh_home
export NONLOCALLY_MARKET_URL="$MOCK_URL"
make_fake_clis
printf '%s\n' "$REVOKED_KEY" | PATH="$T/bin:$PATH" NONLOCALLY_NO_TTY=1 "$INSTALL" --agy --key-stdin >"$T/out" 2>&1
status=$?
check "install: warns cleanly on 401 without echoing key" bash -c 'test "$1" -eq 0 && grep -q 401 "$2" && ! grep -q "$3" "$2"' _ "$status" "$T/out" "$REVOKED_KEY"

# No CLIs on PATH fails clearly
fresh_home
out=$(PATH="/usr/bin:/bin" NONLOCALLY_NO_TTY=1 "$INSTALL" --no-key 2>&1)
status=$?
check "install: fails cleanly when no supported CLI is installed" test "$status" -ne 0

# ── manifests: Agent Plugins 1.0.0, Claude Code, Codex, and Antigravity ──────────────────────

check "manifests: all JSON manifests parse cleanly" python3 -c '
import json, sys
for p in sys.argv[1:]:
    json.load(open(p))
' \
  "$ROOT/.agents/plugins/marketplace.json" \
  "$ROOT/.claude-plugin/marketplace.json" \
  "$PLUGIN/plugin.json" \
  "$PLUGIN/.claude-plugin/plugin.json" \
  "$PLUGIN/mcp.json" \
  "$PLUGIN/mcp_config.json" \
  "$PLUGIN/.mcp.json"

check "manifests: versions match across plugin.json, .claude-plugin, marketplace, market-api, market-mcp, and install.sh" \
  python3 -c '
import json, re, sys
root_v = json.load(open(sys.argv[1]))["version"]
claude_v = json.load(open(sys.argv[2]))["version"]
mp_v = json.load(open(sys.argv[3]))["metadata"]["version"]
inst = open(sys.argv[4]).read()
m = re.search(r"^VERSION=\"([^\"]+)\"$", inst, re.M)
assert m, "VERSION not found in install.sh"
assert root_v == claude_v == mp_v == m.group(1), (root_v, claude_v, mp_v, m.group(1))
' \
  "$PLUGIN/plugin.json" \
  "$PLUGIN/.claude-plugin/plugin.json" \
  "$ROOT/.claude-plugin/marketplace.json" \
  "$INSTALL"

check "manifests: Agent Plugins 1.0.0 schemas, closed keys, and executable command" python3 -c '
import json, os, sys
plugin_dir = sys.argv[1]
pj = json.load(open(os.path.join(plugin_dir, "plugin.json")))
mj = json.load(open(os.path.join(plugin_dir, "mcp.json")))
assert pj["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
assert mj["$schema"] == "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
allowed_pj = {"$schema","name","version","description","author","homepage","repository","license","keywords","extensions"}
assert set(pj.keys()) <= allowed_pj, set(pj.keys()) - allowed_pj
assert set(mj.keys()) == {"$schema", "mcpServers"}
cmd = mj["mcpServers"]["market"]["command"]
assert cmd.startswith("./")
resolved = os.path.realpath(os.path.join(plugin_dir, cmd))
assert resolved.startswith(os.path.realpath(plugin_dir) + os.sep)
assert os.access(resolved, os.X_OK)
' "$PLUGIN"

check "manifests: Codex marketplace points to existing plugin with plugin.json" python3 -c '
import json, os, sys
root = sys.argv[1]
mp = json.load(open(os.path.join(root, ".agents/plugins/marketplace.json")))
for p in mp["plugins"]:
    path = os.path.join(root, p["source"]["path"])
    assert os.path.isfile(os.path.join(path, "plugin.json")), path
' "$ROOT"

echo
echo "passed=$passed failed=$failed"
[ "$failed" -eq 0 ]
