---
name: models
description: Use mit.nonlocally.org models (glm, deepseek-v4.1-flash, kimi-k3.1-pro, inkling-2-mini, atarray-scientist-v2, claude-opus-5-5, gpt-6.1-sol) with a scoped nlm_ API key. Use to check live model status, save a model API key, launch or delegate Claude Code or Codex CLI sessions onto any Nonlocally model without touching personal subscriptions, run inline second-opinion or vision consults (including AtArray Scientist v2 and DeepSeek V4.1 Flash), or configure Cursor and Python SDKs. Triggers include Nonlocally models, mit.nonlocally.org, nlm_ key, GLM, DeepSeek, Kimi, Inkling, AtArray, launching Claude Code or Codex on Nonlocally models, and model status.
---

# Nonlocally models & coding tools

The central model gateway lives at `https://mit.nonlocally.org` (`https://mit.nonlocally.org/v1` for
OpenAI Chat Completions and Responses; `https://mit.nonlocally.org` for Anthropic Messages). Docs:
https://docs.nonlocally.org/models/ and https://docs.nonlocally.org/connect-coding-tools/.

## Canonical model aliases

| Model ID | Short alias | Name | Routing | Vision | Context | Best for |
|---|---|---|---|---|---|---|
| `deepseek-v4.1-flash` *(default)* | `deepseek` | DeepSeek V4.1 Flash | Self-hosted (Engaging) | Yes | 262k | Fast self-hosted 8xB200 reasoning, coding, plot/screenshot inspection (OpenRouter ZDR fallback) |
| `glm` | `glm` | GLM-5.3-Flash | OpenRouter ZDR | Yes | 262k | Fast general coding, Claude Code / Codex loops, vision |
| `kimi-k3.1-pro` | `kimi` | Kimi K3.1 Pro | OpenRouter ZDR | No | 262k | Heavy coding & long-context architecture (text-only) |
| `inkling-2-mini` | `inkling` | Inkling 2 Mini | OpenRouter ZDR | Yes | 131k | Lightweight reasoning, tool calling, vision |
| `atarray-scientist-v2` | `atarray` | AtArray 4 | Self-hosted (AICR) | Yes | 65k | Neutral-atom array physics specialist + vision (Chat Completions only — use `nl-ask`) |
| `pixcuit-1` | `pixcuit` | PixCuit-1 | Self-hosted (AICR) | Yes | 32k | Photonic integrated circuit specialist + vision (Chat Completions only — use `nl-ask`) |
| `claude-opus-5-5` | `opus` | Claude Opus 5.5 | Direct (Anthropic) | Yes | 200k | Frontier coding & writing (when granted on key) |
| `gpt-6.1-sol` | `sol` | ChatGPT Sol 6.1 | Direct (OpenAI) | Yes | 500k | Frontier reasoning & vision (when granted on key) |

OpenRouter ZDR routes enforce zero data retention and carry per-user ($7/day) and site-wide
($50/day) caps that reset at 00:00 UTC. Every account may run up to 8 concurrent requests.

## Key setup (central `nlm_` API key)

All `models` scripts read the scoped `nlm_` key from `~/.config/nonlocally/api-key`
(or `$XDG_CONFIG_HOME/nonlocally/api-key`). That same central `nlm_` key also works automatically
for `assets`, `market`, and `compute` when those scopes are ticked. The key stays in that `0600`
file and never enters global Claude Code or Codex settings.

If a script reports a missing or rejected key:

1. The person signs in at https://mit.nonlocally.org/keys, clicks **Create credential**, ticks the
   models and scopes they want (`models`, `assets`, `market`, `compute`), and copies the `nlm_`
   key (shown once).
   Do not use the `sk-` website key from Settings → Account: the gateway rejects it with `401`.
2. They save it from a terminal (or in Claude Code with a leading `!`):
   `pbpaste | <skill base directory>/scripts/save-api-key`
   (`save-api-key < file` or interactive `save-api-key` also work; `--replace` swaps an existing key).
3. Verify access with `<skill base directory>/scripts/nl-status --check-key`.

Never ask for a key in chat. Never print, log, echo, commit, or pass a key on a command line.

## Check live status & key access

```sh
<skill base directory>/scripts/nl-status              # live status + key access (if saved)
<skill base directory>/scripts/nl-status --check-key  # fail if key is missing or rejected
<skill base directory>/scripts/nl-status --json       # machine-readable status & model list
```

Check `nl-status` before picking a model when availability is uncertain or a request returns `503`.

## Launch or delegate Claude Code & Codex on Nonlocally models

Both wrappers read `~/.config/nonlocally/api-key`, inject credentials only into the child process,
and leave the user's personal Anthropic/OpenAI subscriptions untouched.

### Claude Code (`nl-claude`)

```sh
# Interactive session for the user (defaults to deepseek-v4.1-flash; short aliases or full IDs both work)
<skill base directory>/scripts/nl-claude
<skill base directory>/scripts/nl-claude glm

# Headless delegated worker from inside an active session
<skill base directory>/scripts/nl-claude kimi -p "Audit src/auth.py for edge cases"
<skill base directory>/scripts/nl-claude inkling -p "Summarize the test failures"

# Inspect command and redacted environment without launching
<skill base directory>/scripts/nl-claude --dry-run glm -p "Reply PONG"
```

- Writes a non-secret `--settings` file to `~/.cache/nonlocally/claude-picker-<model>.json`
  (flag settings outrank `~/.claude/settings.json` and project `.claude/settings*.json`) setting
  `ANTHROPIC_BASE_URL`, `ANTHROPIC_MODEL`, default Opus/Sonnet/Haiku/subagent models,
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `CLAUDE_CODE_AUTO_MODE_SERVER=0`,
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (`180000` for `deepseek-v4.1-flash` on its 262k window;
  `114000` for 131k `inkling-2-mini`), `CLAUDE_CODE_MAX_OUTPUT_TOKENS` (`128000` for
  `claude-opus-5-5`; `64000` for `deepseek-v4.1-flash`; `32000` for `kimi-k3.1-pro`,
  `inkling-2-mini`, `gpt-6.1-sol`), `effortLevel` (default `"high"` for `deepseek-v4.1-flash`,
  `"medium"` for other models, overridable via `--effort` or `CLAUDE_CODE_EFFORT_LEVEL`; omitted
  when `CLAUDE_CODE_EFFORT_LEVEL=auto`), and `modelPicker` (`replaceBuiltInOptions: true`), while
  blanking `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, and Bedrock/Vertex/Foundry/Mantle/AWS flags
  so personal settings never override the Nonlocally endpoint or leak personal credentials.
- Loads the `nlm_` key on demand via `apiKeyHelper` from `~/.config/nonlocally/api-key` (never
  written into the settings file, CLI arguments, or child environment).
- `atarray-scientist-v2` and `pixcuit-1` are served on Chat Completions only (`nl-claude`
  and `nl-codex` refuse them and point to `nl-ask`).
- Server-side Anthropic web search is not supported (`400 Only caller-executed tools are supported`);
  use WebFetch or `curl` inside delegated sessions.

### Codex CLI (`nl-codex`)

```sh
# Interactive session for the user (defaults to deepseek-v4.1-flash; short aliases or full IDs both work)
<skill base directory>/scripts/nl-codex
<skill base directory>/scripts/nl-codex glm

# Headless delegated worker
<skill base directory>/scripts/nl-codex exec --skip-git-repo-check "Reply PONG"
<skill base directory>/scripts/nl-codex kimi exec "Draft unit tests for parser.py"

# Inspect command and redacted environment without launching
<skill base directory>/scripts/nl-codex --dry-run deepseek-v4.1-flash exec "Reply PONG"
```

- Configures the `nonlocally` Responses provider via `-c` overrides (`wire_api="responses"`,
  `requires_openai_auth=false`, `supports_websockets=false`, `web_search="disabled"`,
  `features.apps=false` so ChatGPT cloud connectors are not serialized inline on non-catalog models,
  `model_reasoning_effort` (default `"high"` for `deepseek-v4.1-flash`, `"medium"` for others;
  accepts `minimal|low|medium|high|xhigh|max` via `--effort` / `NONLOCALLY_CODEX_EFFORT` / `-c`),
  `model_auto_compact_token_limit` (`180000` for `deepseek-v4.1-flash`), and the model's exact
  `model_context_window` (`262144` for `deepseek-v4.1-flash`)) without modifying
  `~/.codex/config.toml`.
- Keeping `web_search="disabled"` is required because the gateway refuses OpenAI's hosted search tool.
- Pass `--keep-apps` (or `NONLOCALLY_CODEX_KEEP_APPS=1`) only if you intentionally want ChatGPT app
  connectors enabled.

If the user ran `install.sh` without `--no-bin`, `nl-claude`, `nl-codex`, `nl-ask`, `nl-status`,
`save-api-key`, and `nl-update` are also available directly on `PATH` in `~/.local/bin/`.
Run `nl-update` (or `nl-update --check`) to check for and install newer plugin releases across all
installed clients (`claude`, `codex`, `agy`) without touching saved keys; `nl-status` also checks
once every 24 hours in interactive terminals (disable with `NONLOCALLY_NO_UPDATE_CHECK=1`).

## Inline consults (`nl-ask`)

Use `nl-ask` when a single-turn specialist answer, second opinion, or image check is faster than
spawning a full coding agent:

```sh
# Domain consult on self-hosted AtArray 4 (short alias or full ID both work)
<skill base directory>/scripts/nl-ask -m atarray "Estimate the Rydberg blockade radius at 5 um"

# Second opinion on a diff piped over stdin
git diff | <skill base directory>/scripts/nl-ask -m kimi --meta "Check for subtle bugs"

# Vision inspection of a plot or screenshot (defaults to deepseek-v4.1-flash; also supports glm, inkling, atarray)
<skill base directory>/scripts/nl-ask -i plot.png "Read the peak wavelength and FWHM"
```

Use `--meta` to see the resolved upstream model, `X-Model-Access-Served-By` header, and token counts
on stderr, or `--json` for the full response object.

## Cursor & SDK configuration

When a user asks to connect Cursor or a Python script:

- **Cursor** (Settings → Models): paste the `nlm_` key under **OpenAI API Key**, enable
  **Override OpenAI Base URL** → `https://mit.nonlocally.org/v1`, add a custom model matching one
  ticked on the key (e.g., `glm`), and switch off other OpenAI models while the override is active.
  Note that Cursor routes prompts through Cursor's servers; prefer Claude Code or Codex for sensitive work.
- **OpenAI Python SDK**: `OpenAI(base_url="https://mit.nonlocally.org/v1", api_key=...)` (read from
  `~/.config/nonlocally/api-key`, never hardcoded).
- **Anthropic Python SDK**: `Anthropic(base_url="https://mit.nonlocally.org", auth_token=...)`.

## Errors & limits

- **401**: wrong key type (`sk-` instead of `nlm_`), expired, or revoked. Replace via `save-api-key --replace`.
- **403**: the requested model was not ticked when creating that `nlm_` key.
- **429**: per-user daily OpenRouter ZDR cap reached (resets 00:00 UTC) or >8 concurrent requests in flight.
  Respect `Retry-After`; do not tight-loop retries.
- **503**: site-wide daily cap reached or backend temporarily unavailable. Run `nl-status` and report honestly.
