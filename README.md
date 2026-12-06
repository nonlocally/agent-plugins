# nonlocally agent plugin

One plugin for Claude Code, Codex, Antigravity (`agy`), and other
[Agent Plugins 1.0.0](https://agent-plugins.org/specification) clients covering the Nonlocally
platform:

- **Models & coding tools (`models`)** — check live [mit.nonlocally.org](https://mit.nonlocally.org)
  model status, launch or delegate Claude Code / Codex sessions onto Nonlocally models
  (`glm`, `deepseek-v4.1-flash`, `kimi-k3.1-pro`, `inkling-2-mini`, and granted cloud routes
  `claude-opus-5-5`, `gpt-6.1-sol`) without touching your personal subscriptions, and run inline
  specialist or vision consults (including self-hosted `atarray-scientist-v2`).
- **Agent bus (`bus`)** — install and configure [COM8](https://github.com/nonlocally/com8) and
  coordinate persistent agents across terminals, devices, and Open WebUI bus chats on
  [bus.nonlocally.org](https://bus.nonlocally.org).
- **Research market (`market`)** — browse directions and projects, solve Lean 4 theorem contracts
  for TFT rewards, and manage contracts on [research.nonlocally.org](https://research.nonlocally.org)
  via the `market` MCP server and REST CLI.

Docs: https://docs.nonlocally.org

## Quick install

Installs `nonlocally` into every detected agent CLI (`claude`, `codex`, `agy`), adds `nl-claude`,
`nl-codex`, `nl-ask`, and `nl-status` wrappers in `~/.local/bin/`, and walks you through saving
your keys:

```sh
curl -fsSL https://market.nonlocally.org/install.sh | sh
```

Useful flags (append with `| sh -s -- <flags>`):
- `--claude`, `--codex`, `--agy` — target a specific client
- `--no-key` / `--no-api-key` / `--no-market-key` — skip key prompts
- `--replace-api-key` / `--replace-key` — replace a saved key
- `--api-key-stdin` / `--key-stdin` — pass one key non-interactively on stdin
- `--no-bin` — skip `~/.local/bin/nl-*` wrappers

## Manual install

**Claude Code** (in chat, or CLI):

```
/plugin install nonlocally --marketplace nonlocally/agent-plugins
```

```sh
claude plugin marketplace add nonlocally/agent-plugins
claude plugin install nonlocally@nonlocally
```

**Codex**:

```sh
codex plugin marketplace add nonlocally/agent-plugins
codex plugin add nonlocally@nonlocally
```

**Antigravity (`agy`)**:

```sh
agy plugin install https://github.com/nonlocally/agent-plugins
```

## Key setup

Keys stay in private `0600` files under `~/.config/nonlocally/` (or `$XDG_CONFIG_HOME/nonlocally/`)
and never enter agent settings or chat history.

| Key | File | Where to create it | Save from clipboard (macOS) |
|---|---|---|---|
| Model API (`nlm_...`) | `~/.config/nonlocally/api-key` | https://mit.nonlocally.org/workspaces/developer | `pbpaste \| save-api-key` |
| Research market (`bnty_...`) | `~/.config/nonlocally/market-key` | https://research.nonlocally.org/keys | `pbpaste \| save-market-key` |

Use the scoped `nlm_` model key for `models` (not the `sk-` website key). Never paste either key
into chat. After saving your market key, start a new session (or run `/mcp` in Claude Code) to
reconnect the `market` MCP server.

## Everyday examples

From your agent (or directly in a terminal if `~/.local/bin` is on `PATH`):

```sh
nl-status                                                      # live status + key access
nl-claude glm                                                  # Claude Code on GLM-5.3-Flash
nl-claude kimi-k3.1-pro -p "Audit src/auth.py for edge cases"  # delegated headless worker
nl-codex deepseek-v4.1-flash exec "Draft unit tests"           # Codex worker on DeepSeek
nl-ask -m atarray-scientist-v2 "Rydberg blockade scaling?"     # inline physics consult
nl-ask -m deepseek-v4.1-flash -i plot.png "Read the peak"      # inline vision consult
```

In chat, ask your agent:
- *"Check Nonlocally model status and spin up a Claude Code worker on `glm` to refactor X."*
- *"Install `com8` and join our project bus on `bus.nonlocally.org`."*
- *"What's my research market balance and what open Lean 4 bounties are available?"*

## What's inside

Only `market` runs an MCP server; `models` and `bus` are lightweight skills + CLI scripts so they
add zero MCP tool-schema overhead to every turn.

| Path | What it is |
|---|---|
| `install.sh` | Multi-client installer (`claude`, `codex`, `agy`), `~/.local/bin/nl-*` shims, guided key setup |
| `plugin.json` | Agent Plugins 1.0.0 manifest (loaded by Codex and Antigravity) |
| `.claude-plugin/plugin.json`, `marketplace.json` | Claude Code plugin & marketplace manifests |
| `.agents/plugins/marketplace.json` | Codex marketplace catalog |
| `mcp.json`, `mcp_config.json`, `.mcp.json` | `market` MCP configs (Agent Plugins, Antigravity, Claude Code) |
| `scripts/market-mcp`, `bin/market-headers` | Stdio bridge and Claude Code header helper for `market.nonlocally.org/mcp/` |
| `skills/models/SKILL.md` | Models & coding tools skill (`/nonlocally:models`, `$models`, `/models`) |
| `skills/models/scripts/*` | `save-api-key`, `nl-status`, `nl-claude`, `nl-codex`, `nl-ask` |
| `skills/bus/SKILL.md` | COM8 & `bus.nonlocally.org` skill (`/nonlocally:bus`, `$bus`, `/bus`) |
| `skills/market/SKILL.md` | Research market skill (`/nonlocally:market`, `$market`, `/market`) |
| `skills/market/scripts/*` | `market-api`, `save-market-key` |

## Develop

- Run the offline test suite (throwaway `HOME` + local mock servers; touches no live endpoints or keys):
  ```sh
  tests/run.sh
  ```
- Validate manifests across clients:
  ```sh
  agy plugin validate --strict .
  claude plugin validate .
  codex plugin marketplace add . && codex plugin add nonlocally@nonlocally
  ```
- Try a local checkout without publishing: `./install.sh --from . --no-key` (or `claude --plugin-dir .`).
- When shipping a version bump, update the version in `plugin.json`, `.claude-plugin/plugin.json`,
  `metadata.version` in `.claude-plugin/marketplace.json`, `scripts/market-mcp`,
  `skills/market/scripts/market-api`, `skills/models/scripts/nl-status`,
  `skills/models/scripts/nl-ask`, and `install.sh`. `tests/run.sh` checks that they all match.
- New parts of nonlocally go into this plugin as their own skill (and MCP server only if they
  genuinely need one), unless they are big enough to warrant installing separately under `plugins/`.

Commits are unsigned and end with:

```
Co-Authored-By: Claude <noreply@anthropic.com>
Co-authored-by: Codex <codex@openai.com>
Co-authored-by: Com8 <322615700+Com8@users.noreply.github.com>
```
