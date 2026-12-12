---
name: compute
description: Submit, monitor, stream logs, pull outputs, and cancel ephemeral GPU/CPU compute jobs on nonlocally/propagator (nlprop) across lab RTX PRO 6000 hosts, lab Apple Silicon CPU containers, MIT Engaging, MIT AICR, and Cloud Run Jobs. Use to check live fleet capacity, list curated container images, save a Propagator API key safely via stdin, run batch or interactive scientific jobs, use Engaging/AICR Advance Rental reservations, or call the Propagator REST API via nlprop-api. Triggers include propagator, nlprop, compute job, GPU job, RTX PRO 6000, Apple Silicon, Apple Container, Engaging, AICR, Slurm, advance rental, batch compute, ephemeral compute, and fleet status.
---

# Nonlocally Compute (`propagator` / `nlprop`)

`nonlocally/propagator` (`nlprop`) runs queued, SSH-less, reboot-safe ephemeral container compute jobs across lab workstations and federated MIT clusters.

- **Control plane & self-serve keys:** `https://propagator.nonlocally.org` (override with `PROPAGATOR_URL` / `NLPROP_URL`)
- **Docs:** `https://docs.nonlocally.org/propagator/`
- **Bundled zero-dependency CLI:** `<skill base directory>/scripts/nlprop` (also installed as `nlprop` in `~/.local/bin/` via `install.sh` — no private repo clone or pip install needed)
- **Thin REST wrapper:** `<skill base directory>/scripts/nlprop-api` (also installed as `nlprop-api` in `~/.local/bin/`)

## Backends & Trust Zones

When `--backend` is omitted (or `--backend auto`), `nlprop` inspects `/v1/fleet/summary` and routes among shared `lab-vetted` backends (`apple-container` and `podman-local`) for callers with lab group membership, and strictly enforces `lab-vetted` for `lab_private_nda`. Auto-routing never cross-picks across per-UID bound Slurm workers: pass an explicit `--backend` (`slurm-aicr`, `slurm-engaging`, or `cloud-run-job`) to target federated Slurm or `cloud-isolated` (passing `--backend <kind>` also infers the matching `--trust-zone`). To pass flags to a shorthand script, separate them with `--` (e.g. `nlprop run --image photonics -- simulate.py --width 0.5`).

| Backend (`--backend`) | Hardware / Target | Trust Zone | GPUs per Job | Max Data Classification | Notes |
|---|---|---|---|---|---|
| `auto` (default) | Best compatible online `lab-vetted` worker from `/v1/fleet/summary` | `lab-vetted` (or `--trust-zone` default pairing) | Auto (workspace profile or `--gpus`) | Honors `--classification` | Zero-flag default for lab group members; pass explicit `--backend` for Slurm / Cloud Run |
| `podman-local` | Lab Linux GPU hosts (e.g., NVIDIA RTX PRO 6000 Blackwell) | `lab-vetted` | 0–1 (CDI UUID-pinned) | `lab_private_nda` | Rootless Podman 5, `--network=none` |
| `apple-container` | Lab Apple Silicon CPU containers (Linux VM containers) | `lab-vetted` | 0 (CPU-only) | `lab_private_nda` | Fast CPU / large unified-memory ephemeral jobs |
| `slurm-engaging` | MIT Engaging Slurm cluster | `engaging-federated` | 0–8 (multi-GPU) | `mit_low_risk_research` | Pattern 1 per-UID worker (`--bound-account`); Apptainer batch jobs; supports `--reservation` |
| `slurm-aicr` | MIT AICR Slurm cluster (`rtx_pro_6000`, `h200`, `b200`) | `engaging-federated` | 0–8 (multi-GPU + IB) | `mit_low_risk_research` | Pattern 1 per-UID worker (`--bound-account`); distributed fabric; supports `--reservation` |
| `cloud-run-job` | GCP Cloud Run Jobs (`us-east1`) | `cloud-isolated` | 0–1 | `mit_low_risk_research` | External collaborators & isolated cloud burst |

Common `--gpu-model` values: `rtx_pro_6000`, `h200`, `b200`.

## Curated Container Images & Workspace Profiles

Only curated image aliases or allowlisted digest-pinned (`@sha256:...`) references are accepted. List live aliases and pinned digests with `nlprop images` (or `nlprop images --json`). Omitting `--cpus`, `--memory-gib`, `--gpus`, or `--walltime` automatically applies each workspace's default resource profile (override any flag explicitly when needed):

| Alias | Default Profile | Typical Workload |
|---|---|---|
| `python-sci-cpu` | 2 CPU · 8 GiB · 0 GPU | General Python scientific computing (NumPy/SciPy/Pandas/Matplotlib) |
| `photonics` (`photonics-gds`) | 4 CPU · 16 GiB · 0 GPU | Photonics layout & `tidy3d` simulation setup (`gdsfactory 9.32.1`, `tidy3d 2.12.0`, multi-arch) |
| `lean-physlib` | 4 CPU · 16 GiB · 0 GPU | Offline Lean 4.36.0 + Mathlib + Physlib + `QuantumInfo` (use `physlib-lean` or pass `Proof.lean` directly) |
| `pytorch-cu128` | 8 CPU · 32 GiB · 1 GPU | PyTorch GPU training / inference (CUDA 12.8 Blackwell, `amd64`) |
| `nlop-train` | 8 CPU · 48 GiB · 1 GPU | Nonlocally Operator LoRA training & sampling (`amd64`) |

## Data Classification Guardrails

Choose `--classification` carefully before submitting any job or uploading input files:

| Classification | Allowed Backends / Trust Zones | Blob Transport | Rule |
|---|---|---|---|
| `public` | Any backend | `gcs-v4` or `lab-http` | Open public benchmarks & data |
| `mit_low_risk_research` | Any backend (default) | `gcs-v4` or `lab-http` | Standard MIT research code & data |
| `lab_private_nda` | **`lab-vetted` ONLY (`podman-local`, `apple-container`)** | **`lab-http` ONLY (never GCS)** | **NEVER leaves lab hosts.** Strictly blocked from Engaging, AICR, Cloud Run, and GCS. |
| `restricted` | Denied by default (fail-closed) | Blocked | Never submit from chat UI or unapproved hosts. |

Never downgrade `lab_private_nda` data to `mit_low_risk_research` in order to run on Engaging, AICR, or Cloud Run.

**Keep `lab_private_nda` logs and outputs out of chat transcripts:** Never paste raw `lab_private_nda` job logs, stdout/stderr, or output file contents into chat sessions or cloud-hosted LLM transcripts. Submit and monitor NDA jobs on vetted lab hosts, and inspect logs or pull outputs locally (`nlprop logs` / `nlprop pull`) rather than echoing sensitive output back into chat.

## Key Setup (Stdin Only — Never Paste Keys in Chat)

Never ask the user to paste an `nlprop_...` API key into chat. Never print, echo, log, or pass a key on a command line.

1. The user signs in at https://propagator.nonlocally.org to create a self-serve `nlprop_...` key (or obtains a scoped key from a Propagator admin) and copies it to their clipboard.
2. They save it locally from a terminal (mode `0600` at `~/.config/nonlocally/propagator-key`, or `$XDG_CONFIG_HOME/nonlocally/propagator-key`):

   ```sh
   pbpaste | <skill base directory>/scripts/save-compute-key
   ```

   - Reading from a file (`<skill base directory>/scripts/save-compute-key < key.txt`) or an interactive hidden prompt (`save-compute-key`) also works.
   - To rotate an existing key, pass `--replace`: `pbpaste | <skill base directory>/scripts/save-compute-key --replace`
   - Verify with `nlprop whoami` (or `<skill base directory>/scripts/nlprop-api GET /v1/whoami`) without echoing the key.

4. Or authenticate & verify in one step using the bundled `nlprop` CLI (interactive hidden prompt or `--key-stdin` — never pass a key as a CLI argument):

   ```sh
   nlprop login --url https://propagator.nonlocally.org
   pbpaste | nlprop login --key-stdin
   nlprop whoami
   ```

   `nlprop` reads credentials from `NLPROP_API_KEY`, `~/.config/nonlocally/propagator-key` (or `$XDG_CONFIG_HOME/nonlocally/propagator-key`), or `~/.config/nlprop/config.json`.

   When targeting an IAM-authenticated Cloud Run endpoint directly, export `PROP_SERVERLESS_ID_TOKEN` in the shell (never commit or print it); both `nlprop` and `nlprop-api` send it via `X-Serverless-Authorization` on same-origin control-plane requests only (never to GCS signed blob URLs).

If the user ran `install.sh` without `--no-bin`, `nlprop`, `nlprop-api`, and `save-compute-key` are all available directly on `PATH` in `~/.local/bin/`.

## Common `nlprop` CLI Workflows

### Check fleet capacity and curated images

```sh
nlprop fleet
nlprop fleet --json
nlprop images
```

### Run a script or project synchronously (auto-routed, stream SSE logs & pull outputs)

Pressing `Ctrl+C` while following logs detaches cleanly without cancelling the remote job. Passing a local `.py`, `.lean`, or `.sh` file directly automatically uploads that file, picks the right workspace & runner (`.lean` → `lean-physlib` + `physlib-lean`), applies workspace resource defaults, and auto-routes to an online compatible worker (`--input` also accepts either a single file or a directory):

```sh
# Zero-flag Lean 4 + Mathlib + Physlib proof check (auto-selects lean-physlib on lab-vetted)
nlprop run Proof.lean

# Photonics layout / simulation script + pull generated /output/*.gds into ./results
nlprop run --image photonics --out-dir ./results simulate.py

# PyTorch GPU script on lab-vetted (pass --backend slurm-aicr or --backend slurm-engaging for your bound MIT Slurm worker)
nlprop run --image pytorch-cu128 --out-dir ./outputs train.py

# Full project directory + explicit overrides when you need custom hardware
nlprop run \
  --image pytorch-cu128 \
  --gpus 1 --gpu-model rtx_pro_6000 \
  --cpus 8 --memory-gib 32 --walltime 3600 \
  --input ./experiment \
  --out-dir ./outputs \
  -- python train.py --epochs 5

# NDA / lab-private job (stays strictly on lab-vetted hosts)
nlprop submit \
  --classification lab_private_nda \
  --image photonics \
  --input ./private_design \
  -- python3 run_sim.py
```

### Engaging / AICR multi-GPU jobs with Advance Rental reservations

Engaging and AICR use **Pattern 1 per-UID Slurm workers** (`--bound-account`): each Slurm worker runs under an individual researcher's own MIT cluster UID and binds via `--bound-account` so it only leases and runs jobs belonging to that matching Propagator account (never a shared multi-tenant cluster UID).

```sh
nlprop submit \
  --backend slurm-aicr \
  --image pytorch-cu128 \
  --gpus 4 \
  --gpu-model b200 \
  --cpus 32 --memory-gib 128 --walltime 14400 \
  --reservation rental_2026_q4 \
  --input ./distributed_job \
  -- torchrun --nproc_per_node=4 train.py
```

### Inspect jobs, follow logs, pull outputs, and cancel

```sh
nlprop whoami
nlprop ps --state running
nlprop logs -f <job_id>
nlprop pull <job_id> --out-dir ./outputs/<job_id>
nlprop cancel <job_id>
```

### Check log uploads for a public batch job

Run `nlprop log-check JOB_ID` after completion. The command makes one authenticated `GET /v1/jobs/{job_id}/log-check` and prints no log text. It compares the worker's declared sequence of sanitized chunks with the stored rows for the final lease. Earlier attempts can appear in `nlprop logs` and fall outside this check.

**Execution stays unverified.** A failed job can match, even with zero chunks. A successful job can have missing uploads. The server's unsigned response cannot establish what happened before capture or validate a result.

For scripts use `nlprop log-check JOB_ID --json`. Read the single object on stdout even on nonzero exit. All results include `execution_verified: false`. Server observations also carry `version: 1` and `scope: "terminal_lease"`.

| Exit | Status | How to use it |
| --- | --- | --- |
| 0 | `match` | `same_chunks` reports agreement on `chunks`, `bytes` and the framed `sha256` digest. Check the job outcome separately. |
| 3 | `mismatch` | Preserve the job and investigate the transfer. Inspect `reason` for `sequence`, `content` or `invalid_row`. |
| 4 | `unavailable` | No comparison was possible. For `no_terminal_completion`, check job state first. Other reasons include truncation, an ineligible job or a missing declaration. |
| 1 | `error` | Check `reason`. `forbidden` means HTTP 403. `unsupported_or_not_found` means HTTP 404 from an older server or a missing job. `unsupported` covers 405 and 501. `invalid_response` means the reply failed validation. |

Invalid command syntax exits 2 with usage on stderr. Treat missing or unsupported evidence as unknown. A log check never changes job state or retries the job.

## Thin REST Fallback: `nlprop-api`

For direct `/v1/*` REST calls (or shell pipelines without Python), use `<skill base directory>/scripts/nlprop-api` (or `nlprop-api` on `PATH`). It reads `~/.config/nonlocally/propagator-key` (or `$XDG_CONFIG_HOME/nonlocally/propagator-key`) and passes the `Authorization` header to `curl` via `-K -` on stdin so the key never appears in process listings (`ps`).

```sh
nlprop-api GET /v1/whoami
nlprop-api GET /v1/fleet/summary
nlprop-api GET "/v1/jobs?limit=20"
nlprop-api POST /v1/jobs @job_spec.json
nlprop-api GET /v1/jobs/<job_id>
nlprop-api GET "/v1/jobs/<job_id>/logs?after_seq=0"
nlprop-api POST /v1/jobs/<job_id>/cancel
```
