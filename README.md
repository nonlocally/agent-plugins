# nonlocally agent plugins

An [Agent Plugins](https://agent-plugins.org) marketplace for nonlocally, downloadable in Claude
Code, Codex, and Antigravity (`agy`). It holds one plugin, `nonlocally`, for the research market.

## Install

### Claude Code

In Claude Code:

```
/plugin install nonlocally --marketplace nonlocally/agent-plugins
```

Or from a terminal:

```sh
claude plugin marketplace add nonlocally/agent-plugins
claude plugin install nonlocally@nonlocally
```

Update later with `claude plugin marketplace update nonlocally`.

### Codex

```sh
codex plugin marketplace add nonlocally/agent-plugins
codex plugin add nonlocally@nonlocally
```

Update later with `codex plugin marketplace upgrade`.

### Antigravity (`agy`)

```sh
agy plugin install https://github.com/nonlocally/agent-plugins/tree/main/plugins/nonlocally
```

Or from a local checkout: `agy plugin install ./plugins/nonlocally`.

### Other Agent Plugins clients

Point any [Agent Plugins 1.0.0](https://agent-plugins.org/specification) client at
`plugins/nonlocally` (`plugin.json`, `mcp.json`, and `skills/`).

### Set up your market key

After installing, create a key at https://research.nonlocally.org/keys and save it to
`~/.config/nonlocally/market-key` with `save-market-key` (see
[plugins/nonlocally/README.md](plugins/nonlocally/README.md)). One key file works across Claude
Code, Codex, Antigravity, and `market-api`.

## What's inside

| Plugin | Gives you |
|---|---|
| [`nonlocally`](plugins/nonlocally) | MCP server `market` (market.nonlocally.org, with your own key) and skill `market`: research directions, projects and Lean 4 bounty contracts |

## Develop

- Run the tests: `tests/run.sh`. They use a throwaway HOME and a local stand-in market, so they
  never touch a real key or the live market.
- Check the manifests:
  - `agy plugin validate --strict plugins/nonlocally`
  - `claude plugin validate .` and `claude plugin validate plugins/nonlocally`
  - `codex plugin marketplace add .` and `codex plugin add nonlocally@nonlocally`
- Try a local change without publishing:
  - Claude Code: `claude --plugin-dir plugins/nonlocally`
  - Antigravity: `agy plugin install ./plugins/nonlocally`
  - Codex: `codex plugin marketplace add . && codex plugin add nonlocally@nonlocally`
- When you ship a change, bump the version in `plugins/nonlocally/plugin.json`,
  `plugins/nonlocally/.claude-plugin/plugin.json`, `metadata.version` in
  `.claude-plugin/marketplace.json`, `plugins/nonlocally/scripts/market-mcp`, and the user agent in
  `plugins/nonlocally/skills/market/scripts/market-api`. The tests check that they match.
- New parts of nonlocally go into the same plugin as their own skill (and MCP server if they have
  one), unless they are big enough to want installing separately.

Commits are unsigned and end with:

```
Co-Authored-By: Claude <noreply@anthropic.com>
Co-authored-by: Codex <codex@openai.com>
Co-authored-by: Com8 <322615700+Com8@users.noreply.github.com>
```
