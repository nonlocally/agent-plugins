---
name: assets
description: Publish PDFs, preliminary results, working notes, figures, raw files, and custom HTML bundles to personal pages (/<handle>/) or Nonlocally group pages (/g/<group>/) on artifact.nonlocally.org using the zero-dependency nl-artifact CLI (compatible alias: nl-asset) and your existing ~/.config/nonlocally/api-key (nlm_ key with the assets or assets:group:<slug> scope). Use to publish single files with generated landing pages and X/OG cards, host custom interactive HTML bundles, upload raw files, publish to group pages (g/robotics/, g/lean/, g/tapeouts/) with --group, manage personal or group profiles (group-profile) and handles, link releases to research.nonlocally.org projects, or list, update, and unpublish personal or group releases. Triggers include artifact.nonlocally.org, nl-artifact, nl-asset, publish PDF, publish figure, publish page, group page, --group, group-profile, preliminary results, working note, HTML bundle, personal publication page, OG card, and unpublish release.
---

# Nonlocally Assets (`artifact.nonlocally.org` / `nl-artifact`)

Publish research PDFs, figures, working notes, raw assets, and custom interactive HTML pages to `https://artifact.nonlocally.org` (override with `NONLOCALLY_ARTIFACT_URL`, `NONLOCALLY_ASSETS_URL`, or `--url`).

- **Site, personal, group & project pages:** `https://artifact.nonlocally.org/<handle>/`, `https://artifact.nonlocally.org/g/<group>/` (e.g. `artifact.nonlocally.org/g/robotics/`, `g/lean/`, `g/tapeouts/`), and `https://artifact.nonlocally.org/p/<project>/`
- **Bundled zero-dependency CLI:** `<skill base directory>/scripts/nl-asset` (installed in `~/.local/bin/` as `nl-artifact`, with compatible alias `nl-asset` working identically, via `install.sh`)

## Auth (`nlm_` key with `assets` or `assets:group:<slug>` scope)

`nl-artifact` (and its `nl-asset` alias) reuses your existing central Nonlocally API key (`nlm_...`) — no separate key file is needed:

1. Credential lookup order: `--key-file` > `NONLOCALLY_API_KEY` > `~/.config/nonlocally/api-key` (or `$XDG_CONFIG_HOME/nonlocally/api-key`). Symlinked key paths are refused.
2. Choose the right scope when creating an `nlm_` key at https://mit.nonlocally.org/keys:
   - **`assets`** — full publishing to your personal page (`/<handle>/`) and every Nonlocally group you belong to.
   - **`assets:group:<slug>`** (e.g. `assets:group:robotics`, `assets:group:lean`, `assets:group:tapeouts`) — group-scoped key restricted to publishing and managing releases/profile for that group only (personal publishing is disabled; ideal for CI or shared group agents).
3. If you do not have a key yet, or `nl-artifact` reports **403** lacking the required scope:
   - Create an `nlm_` key with **`assets`** (or **`assets:group:<slug>`**) ticked at https://mit.nonlocally.org/keys and copy it.
   - Save it privately from a terminal (never paste keys into chat):
     ```sh
     pbpaste | save-api-key            # first time
     pbpaste | save-api-key --replace  # rotate an existing key
     ```
4. Verify your account, handle, scopes, personal publish access, and publishable groups:
   ```sh
   nl-artifact whoami
   ```

## Publishing Modes & Statuses

| Mode | Trigger | Behavior |
|---|---|---|
| `page` (default for a single file) | `nl-artifact publish paper.pdf` | Generates a clean landing page with metadata, direct download link, and X/OG preview card (optionally using `--cover image.png`) |
| `bundle` (default for a directory) | `nl-artifact publish ./site-dir` | Hosts a custom static HTML site; directory must contain `index.html` at its root |
| `raw` | `nl-artifact publish file_or_dir --raw` | Serves raw file(s) directly with no generated landing page (directories with a root `index.html` must drop `--raw` and publish as a `bundle`) |

Supported `--status` badges: `preliminary` (default), `under-testing`, `working-note`, `report`, `published`.
Pass `--unlisted` to publish at a direct URL without listing on `/`, `/<handle>/`, `/g/<group>/`, or `/p/<project>/` (also skips `--project` auto-linking on `research.nonlocally.org`).

## Common Workflows

### Check identity, claim a handle, and update your profile

Custom handles can be claimed once before your first publish:

```sh
nl-artifact whoami
nl-artifact handle ada-lovelace
nl-artifact profile \
  --name "Ada Lovelace" \
  --bio "Photonics & formal verification at MIT" \
  --website https://example.org \
  --github ada \
  --x ada
```

### Publish a PDF or figure with a landing page (`page` mode)

```sh
# Minimal publish (slug defaults from filename: delay_bounds.pdf -> delay-bounds)
nl-artifact publish delay_bounds.pdf

# Full research release with cover image, repo, and project link
nl-artifact publish delay_bounds.pdf \
  --slug delay-bounds \
  --title "Delay Bounds for Coupled Photonic Cavities" \
  --summary "Preliminary analytical and numerical bounds on group-delay bandwidth." \
  --authors "Ada Lovelace, Grace Hopper" \
  --status preliminary \
  --project system-rsi \
  --repo https://github.com/nonlocally/delay-bounds \
  --cover fig1.png

# Read a longer abstract from a file, or emit JSON for scripting
nl-artifact publish report.pdf --summary-file abstract.txt --status report --json
```

### Publish a custom HTML bundle or raw assets

```sh
# Custom HTML bundle (must contain index.html at directory root)
nl-artifact publish ./interactive-demo --slug cavity-explorer --title "Cavity Explorer"

# Raw single file or multi-file directory (no generated landing page)
nl-artifact publish spectrum.png --raw
nl-artifact publish ./figures --slug run-04-figs --raw

# Direct-link-only unlisted draft
nl-artifact publish draft.pdf --unlisted
```

### Publish to a Nonlocally group page (`--group`) & manage group profiles

Members of Nonlocally groups (such as `artifact.nonlocally.org/g/robotics/`, `g/lean/`, `g/tapeouts/`) can publish directly under `/g/<group>/<slug>/` with `--group` and customize the group landing page with `nl-artifact group-profile`:

```sh
# See which groups your current key can publish to
nl-artifact whoami

# Publish a PDF under https://artifact.nonlocally.org/g/robotics/<slug>/
nl-artifact publish arm_control.pdf \
  --group robotics \
  --title "Closed-Loop Arm Control" \
  --status preliminary \
  --project system-rsi \
  --cover fig1.png

# Update a group page's display name, bio, website, and social links
nl-artifact group-profile robotics \
  --name "Nonlocally Robotics" \
  --bio "Open robotics notes, benchmarks, and hardware reports." \
  --website https://robotics.nonlocally.org \
  --github nonlocally \
  --x nonlocally

# List, update, or unpublish releases in a group
nl-artifact list --group robotics
nl-artifact update arm-control --group robotics --status report
nl-artifact unpublish arm-control --group robotics --yes
```

### Manage existing personal releases

```sh
# List your published releases
nl-artifact list
nl-artifact list --json

# Update metadata, status, project, or listing visibility
nl-artifact update delay-bounds --status working-note --title "Updated Delay Bounds"
nl-artifact update delay-bounds --unlisted
nl-artifact update delay-bounds --listed

# Unpublish a release (--yes confirmation required)
nl-artifact unpublish delay-bounds --yes
```

## Auto-Linking with `research.nonlocally.org`

When `--project <project_id>` is passed (and neither `--no-link-research` nor `--unlisted` is set), `nl-artifact publish` resolves a research market credential in order: `NONLOCALLY_MARKET_API_KEY` > `~/.config/nonlocally/market-key` (`bnty_`) > `--key-file` > `NONLOCALLY_API_KEY` > `~/.config/nonlocally/api-key` (central `nlm_` key with the `market` scope). If present and permitted, it appends the published URL (personal `/<handle>/<slug>/` or group `/g/<group>/<slug>/`) to `https://research.nonlocally.org/p/<project_id>`'s links (preserving all existing project settings, skipping duplicates, and refusing to write if the project contains unknown future schema fields). After `PUT`, `nl-artifact` re-fetches the project once to verify the link landed and retries `GET -> merge -> PUT` once if a concurrent publish overwrote the link list.

**`--unlisted` releases always skip `--project` auto-linking** (with a stderr note) so unlisted URLs are never exposed publicly on `research.nonlocally.org`.

If no market key is configured or you do not have edit permissions on that project, `nl-artifact` prints a non-fatal note to stderr and still completes the publish cleanly. Pass `--no-link-research` to skip this step.

## Guardrails & Troubleshooting

- **Confirm before publishing or unpublishing:** Published assets are publicly reachable by URL (and public on `/`, `/<handle>/`, `/g/<group>/`, and `/p/<project>/` unless `--unlisted`). Never publish NDA, private, or credential-bearing files to `artifact.nonlocally.org`.
- **401 Unauthorized:** Key is missing, wrong type (`sk-` instead of `nlm_`), expired, or revoked. Replace via `pbpaste | save-api-key --replace`.
- **403 Forbidden:** Either your `nlm_` key lacks the `assets` / `assets:group:<slug>` scope, a group-scoped key (`assets:group:<slug>`) was used for a personal publish or different group, or your account is not a member of the target group. Check `nl-artifact whoami` or create a properly scoped key at https://mit.nonlocally.org/keys and run `pbpaste | save-api-key --replace`.
- **Plain HTTP refused:** `NONLOCALLY_ARTIFACT_URL` and `NONLOCALLY_ASSETS_URL` require `https://` for all non-loopback hosts (`localhost`, `127.0.0.1`, `[::1]` are allowed for local testing).
