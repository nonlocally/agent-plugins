---
name: photonics-fdtd
description: Run and verify photonic IC and 3D FDTD electromagnetic simulations on nonlocally/propagator (nlprop) across the 4-tier solver ladder: Tier 0 layout/DRC/Elvis LVS (photonics v2), Tier 1 2D optical/thermal FEM (Femwell), Tier 2 circuit S-parameters (SAX on CPU JAX), and Tier 3 full-wave 3D GPU FDTD (fdtdx-gpu v2 with fdtdx 0.6.3, JAX CUDA 12, and CPU Meep 1.36.0 cross-check). Enforces anti-Loophole #1-#3 physics discipline, Work-Contract receipts (wc_report.json / photonics_receipt.json), fail-closed lab_private_nda and 2-tier FDTD storage rules, fdtd-sim-check receipt verification, and the fdtd-sim-expert bus contracting protocol. Triggers include photonics-fdtd, fdtdx, fdtdx-gpu, Femwell, SAX, Elvis LVS, nanobeam cavity, Q factor, mode volume, ringdown DFT, wc_report.json, photonics_receipt.json, fdtd-sim-check, and fdtd-sim-expert.
---

# Photonics & 3D FDTD Simulation (`photonics-fdtd`)

This skill governs headless photonic IC design, eigenmode/circuit modeling, and 3D GPU FDTD
simulations on `nonlocally/propagator` (`nlprop`), plus bus-contracted execution as
`fdtd-sim-expert`.

- **Propagator CLI:** `nlprop` (see the `compute` skill for key setup and backend flags)
- **Bundled receipt validator:** `<skill base directory>/scripts/fdtd-sim-check` (also installed
  as `fdtd-sim-check` in `~/.local/bin/` via `install.sh`)
- **Recipes:** `<skill base directory>/references/solver-recipes.md`
- **Bus contracting protocol:** `<skill base directory>/references/contract-protocol.md`

---

## 1. 4-Tier Solver Selection Ladder (Never Burn 3D GPU FDTD Prematurely)

Always start at the lowest-cost tier that answers the physical question. Escalate to 3D GPU FDTD
only when lower tiers cannot capture the governing physics (e.g. 3D radiation Q, cavity mode
volume, scattering/diffraction, or sub-wavelength tapers).

| Tier | Domain & Questions Answered | Curated Image | Engines & Headless CLIs | Default Propagator Backend | Typical Runtime |
|---|---|---|---|---|---|
| **Tier 0** | Planar GDS layout, routing DRC contracts, offline schematic-vs-layout LVS | `photonics` (v2, multi-arch CPU) | `gdsfactory 9.32.1`, `kfactory 2.2.2`, `klayout 0.30.6`, `elvis-lvs 0.2.1` (`photonics-verify`, `photonics-lvs`, `photonics-contracts`, `photonics-smoke`) | `apple-container` (`lab-vetted`, 4 CPU · 16 GiB · 0 GPU) | 1–15 s |
| **Tier 1** | 2D waveguide cross-section eigenmodes (`n_eff`, Sellmeier-dispersive `n_g`, TE/TM fraction, core confinement, Cornerstone rib waveguides, coupler supermodes, FabLean corners) & 2D thermal phase shifters | `photonics` (v2, multi-arch CPU) | `femwell 0.1.12`, `meshwell 1.3.8`, `scikit-fem 11.0.0`, `gmsh 4.13.1` | `apple-container` (`lab-vetted`, 4 CPU · 16 GiB · 0 GPU) | 2–30 s |
| **Tier 2** | Photonic integrated circuit S-parameters, MZI/ring FSR, passivity/unitarity, yield/tolerance sweeps | `photonics` (v2, multi-arch CPU) | `sax 0.18.2`, CPU `jax 0.9.2`, `klujax 0.5.3`, `tidy3d 2.12.0` (spec compat only) | `apple-container` (`lab-vetted`, 4 CPU · 16 GiB · 0 GPU) | 0.5–10 s |
| **Tier 3** | Full-wave 3D optical cavities (`lambda`, `Q_mp`, `Q_env`, `V_norm`, mirror decay) & Tier 3c waveguide-port S-parameters (MMIs, Y-branches, bends, crossings, grating couplers) | `fdtdx-gpu` (v2, `amd64` GPU) | `fdtdx 0.6.3`, `jax[cuda12] 0.12.1`, CPU `Meep 1.36.0`, `/opt/fdtd/` (`fdtdx-gpu-smoke`, `fdtdx-wc-run`, `fdtdx-wc-check`, `fdtdx-package-run`) | `podman-local` (RTX PRO 6000, fast / NDA) or `slurm-aicr` (multi-GPU public sweeps) | 2 min – 60 min (Khan 40 ps: ~38 min compute / ~44 min total) |

**Escalation rule:** Do not launch a 3D GPU FDTD job to compute a straight waveguide `n_eff` or an
MZI FSR—use Tier 1 (`Femwell`) and Tier 2 (`SAX`) on CPU first, and pass those validated indices
and wavelengths into Tier 3 only when full-wave 3D validation is required.

---

## 2. Anti-Loophole #1–#3 FDTD & Photonics Physics Discipline

Every simulation result must close all three TCB verification loopholes before being reported:

### Loophole #1 — Positive + Negative Controls (No Vacuous Passes)
- **Pre-run CPU regression gate:** Every `fdtdx-wc-run` job runs
  `JAX_PLATFORMS=cpu pytest /opt/fdtd/tests -m "not slow"` **first** (41 fast CPU tests covering
  synthetic ringdown recovery, golden values, noise/zero/NaN/growing-signal rejection, and mirror
  decay flags) and aborts nonzero on any failure.
- **Pinned Work-Contracts (`/opt/fdtd/wc/`):** Run against an image-pinned WC YAML
  (`wc-fdtd-meep-holey-benchmark`, `wc-fdtd-khan-sin-nanobeam`, `wc-fdtd-quan-loncar-nanobeam`,
  `wc-fdtd-phc-cavity-lqv`) or an explicit job override (`--wc-file /workspace/custom_wc.yaml`),
  emitting `/output/wc_report.json` (`schema_version: "fdtdx.wc_report.v1"`).
- **Ringdown-only extraction:** Discard the excitation source window before spectral/Q analysis.
  Never present broadband time-averaged `|E|^2` as a cavity mode profile.
- **Two independent Q estimators:** Report both matrix-pencil (`Q_mp`) and band-pass envelope
  (`Q_env`) on the dominant peak (`rel_peak = 1.0`). They must agree within **10%**
  (`|Q_env / Q_mp - 1| <= 0.10`).
- **True cavity mode profile gate:** Record ringdown-only DFT/phasor fields at the exact fitted
  wavelength `lambda`. A peak qualifies as a cavity mode ONLY if:
  1. Envelope decays exponentially into **both** mirrors (`mirror_decay_left_slope > 0` and
     `mirror_decay_right_slope < 0` in ln units per um); and
  2. Centre-to-edge energy drop is **`>= 30 dB`**.
- **Critical `fdtdx` gotchas (fail-closed):**
  - `PointDipoleSource` MUST set `partial_grid_shape=(1, 1, 1)` (omitting it excites the full
    volume).
  - **Subpixel smoothing is mandatory** (`subpixel: true`, `fill_supersample: 8` via
    `GDSLayerObject`); staircasing caps cavity Q by an order of magnitude.
  - **Symmetry sanity check:** The y/z symmetry shortcut failed validation on nanobeam cavities.
    All production cavity runs MUST use full-domain `symmetry: [0, 0, 0]` unless explicitly
    verified against an identical full-domain reference run.
- **Tier 0–2 negative controls:** `photonics-smoke --out /output/photonics_receipt.json` verifies
  all 6 subsystems plus 13 deliberate-failure negative controls (e.g., inverted-index unguided
  profile rejected by Femwell, disconnected MZI arm breaks SAX unitarity, Elvis LVS catches
  optical opens and metal shorts, DRC near-misses rejected).

### Loophole #2 — Explicit Validity Regime & Convergence
- Record exact solver/runtime versions (`fdtdx`, `jax`, `meep`, `python`, `numpy`, `scipy`, or
  `photonics` package map), pinned container `@sha256:...` digest, grid spacing `dx_nm`, `run_ps`,
  `ringdown_start_ps`, `courant_factor`, `npml`, and `manifest_sha256`.
- **Lower-bound Q honesty:** Compute `decay_times_covered = trace_len_s / (Q * lambda / (2 * pi * c))`.
  If `< 3.0`, report `Q` explicitly as a **lower bound** (`q_is_lower_bound: true`).
- **Material dispersion & polarization tracking (Tier 1):** Always include **Li (1980) Si** and
  **Malitson (1965) SiO2** Sellmeier material dispersion when computing `n_g` (omitting Si
  `dn/dlambda` introduces ~5.5% error at 1310 nm) and filter `wl +/- dwl` modes by
  `te_fraction >= 0.50` to prevent TE/TM mode-order swaps on narrow or partial-etch rib guides.
- **Waveguide-port S-parameters (Tier 3c):** Normalize against a straight reference waveguide,
  verify passivity (`sum_j |S_j1|^2 <= 1`) and reciprocity (`|S_21 - S_12| <= 1e-2`), cross-check
  against CPU `Meep 1.36.0` `EigenModeSource`, and emit `fdtdx.sparam_report.v1`.
- **Grid convergence & Meep cross-check:** Confirm `lambda` and `Q` convergence across at least
  two grid resolutions (e.g., `dx = 20 / 16 / 12.8 nm`) before claiming final numbers, and keep
  the 2D Meep holey-cavity benchmark (`wc-fdtd-meep-holey-benchmark`: `f` within 3% of `0.2351`,
  `Q` within 1.2x of `373` at res 20 & 40) green as a solver sanity anchor.

### Loophole #3 — Domain Completeness & Honest Claim Boundaries
- Every receipt MUST state explicit claim boundaries:
  - **`foundry_signoff: false`** always (no foundry PDK or tapeout DRC/LVS rule deck is bundled).
  - **Elvis LVS:** `geometry_integrity: "not_evaluated"` (compares schematic vs preserved
    `kfactory` metadata + explicit short layers; internal cuts inside leaf primitives are out of
    scope).
  - **Femwell:** 2D linear, isotropic, lossless cross-section FEM (not 3D FDTD).
  - **SAX:** Frequency-domain linear compact-model S-matrix evaluation on CPU JAX (no full-wave
    EM coupling).
  - **Tidy3D (inside `photonics`):** Offline schema validation and JSON/HDF5 round-trip only
    (`cloud_3d_fdtd_executed: false`, `offline_local_eme_available: false`).
  - **No direct graph writes:** Propagator jobs NEVER write directly to `neo4j-shared`
    (`direct_write_forbidden: true`); public validated metadata is staged via `neo4j-ops` only.

---

## 3. Fail-Closed Propagator Operations, Routing & 2-Tier Storage

### Data Classification Gate (Never Downgrade)

| Classification | Allowed Backends / Trust Zone | Blob & Storage Tier | `neo4j-shared` / Public |
|---|---|---|---|
| `public` | `apple-container`, `podman-local`, `slurm-engaging`, `slurm-aicr`, `cloud-run-job` | Lightweight in git / `artifact.nonlocally.org`; heavy `raw/*.npz` in `gs://nonlocally-fdtd-outputs` (`nonlocally-platform`, `us-east1`) | Staged via `neo4j-ops` only |
| `mit_low_risk_research` | Same as `public` | Group/private git + `gs://nonlocally-fdtd-outputs` | Staged via `neo4j-ops` only |
| `lab_private_nda` | **`lab-vetted` ONLY (`podman-local`, `apple-container`)** | **`nlprop-lab-blobs` + lab disk ONLY** (NEVER GCS, NEVER Drive, NEVER `artifact.nonlocally.org`) | **FORBIDDEN** (`eligible: false`, no chat log dumps) |
| `restricted` | **Fail-closed (denied)** | Blocked | **FORBIDDEN** |

Never lower `lab_private_nda` to `mit_low_risk_research` or `public` to reach `slurm-engaging`,
`slurm-aicr`, or GCS. Never paste raw `lab_private_nda` logs or field files into chat transcripts.

### Fleet Routing Strategy
- **`photonics` v2 (Tiers 0–2):** Route to lab Apple Silicon CPU containers (`--backend apple-container`
  or `--backend auto` on `lab-vetted`). Runs with `--read-only --tmpfs /tmp --network=none`,
  `UID 1000:1000`.
- **`fdtdx-gpu` v2 fast runs & all `lab_private_nda` GPU runs:** Route to lab RTX PRO 6000
  hosts (`--backend podman-local --gpus 1 --gpu-model rtx_pro_6000`). Always keep
  `XLA_PYTHON_CLIENT_PREALLOCATE=false` (built into the image) and never preempt other workloads.
- **`fdtdx-gpu` v2 heavy public parameter sweeps (`public` / `mit_low_risk_research` ONLY):**
  Route to MIT AICR (`--backend slurm-aicr --gpus 1`..`8 --gpu-model rtx_pro_6000`, `h200`, or
  `b200`) or MIT Engaging (`--backend slurm-engaging`) using your bound Pattern 1 per-UID Slurm
  worker.
- **Measured Blackwell walltime & silent GPU compute:** On RTX PRO 6000 Blackwell,
  `wc-fdtd-khan-sin-nanobeam` (`dx=16 nm`, `40 ps`, `13.9M cells x 1.31M steps`) takes **~38 min**
  of GPU compute (**~44 min** job total including startup/packaging — always pass
  `--walltime 3600` minimum). Because `show_progress=False` is set in headless runs, stdout stays
  silent during the GPU time-stepping loop — **this is normal, not a hung job**.

### 2-Tier FDTD Storage Packaging (`fdtdx-package-run`)
Package raw FDTD outputs into the canonical `fdtd-sims/<project>/<case>/<run-tag>/` layout using
`fdtdx-package-run` (inside `fdtdx-gpu`) or `package_fdtd_run.py`:
- **CRITICAL Apptainer `/tmp` 64 MiB limit:** On `slurm-aicr` Apptainer, `/tmp` is only a
  `64 MiB` `tmpfs`, whereas 3D FDTD dumps (`*_phasor.npz` + `*_raw.npz`) are `80+ MB`! **NEVER**
  stage multi-MB FDTD raw dumps under `/tmp/wc_raw`. Stage under `/output/_raw_tmp` (Slurm
  scratch), run `fdtdx-package-run --input-dir /output/_raw_tmp --dest-dir /output/packaged --separate-heavy-dir /output/heavy-stage ...`,
  copy `wc_report.json` to `/output/wc_report.json`, and `rm -rf /output/_raw_tmp`.
- Separates lightweight artifacts (`manifest.json`, `info.json`, `analysis.json`, `wc_report.json`,
  `run_manifest.json`, `plots/*.png`, `README.md`) from heavy dumps (`raw/*_raw.npz`,
  `raw/*_phasor.npz`), hashes every file (SHA-256), and links heavy files by URI in
  `run_manifest.json`.
- Fails closed on `lab_private_nda` if `--gcs-bucket` or `--public-artifact-url` is supplied, or
  if any classification downgrade is attempted.

---

## 4. Receipt Verification (`fdtd-sim-check`)

Before reporting any Propagator simulation result on a bus, issue, or PR, validate the pulled
receipt with `fdtd-sim-check`:

```sh
# Validate a 3D FDTD wc_report.json + optional run_manifest.json and emit a bus-ready summary:
fdtd-sim-check ./results/wc_report.json \
  --run-manifest ./pkg/fdtd-sims/phc-replications/khan/run1/run_manifest.json \
  --job-id job_01abc... \
  --image-digest sha256:<64-hex> \
  --classification public \
  --markdown

# Validate a photonics v2 or sim_receipt.v1 receipt (with strict NDA + backend/trust-zone parity):
fdtd-sim-check ./results/photonics_receipt.json \
  --job-id job_01def... \
  --classification lab_private_nda \
  --backend podman-local \
  --trust-zone lab-vetted \
  --json
```

`fdtd-sim-check` validates `wc_report.json` (`fdtdx.wc_report.v1`), `photonics_receipt.json`
(`propagator-photonics-v2`), and lightweight Tier 1/2/3c receipts (`photonics.sim_receipt.v1`,
`fdtdx.sparam_report.v1`), failing closed (nonzero exit) on:
- Missing/invalid schema or non-`PASS` verdict (`FAIL` / `INCONCLUSIVE` / `ok: false`);
- Missing/empty `negative_controls`, failed negative controls, `foundry_signoff != false`,
  non-zero `symmetry`, `subpixel_smoothing != true`, omitted cavity Q/mirror metrics, `Q_env`/`Q_mp`
  >10% mismatch, mirror decay wrong sign, `< 30 dB` drop, or S-parameter passivity/reciprocity failure;
- Classification downgrade across CLI, receipt (ALL receipt kinds!), and `run_manifest.json`, or
  forbidden backend/trust-zone pairing (`slurm-*` / `cloud-run-job` under `lab_private_nda`);
- Any `gs://`, `storage.googleapis.com`, `artifact.nonlocally.org`, or `drive.google.com` URI
  inside a `lab_private_nda` receipt or manifest;
- Any leaked credential prefix (`nlprop_`, `nlm_`, `bnty_`, `sk-`, `ghp_`), internal lab hostname,
  Tailscale CGNAT IP (`100.64.0.0/10`), RFC1918 lab IP, or personal `/Users/`/`/home/` path.

---

## 5. Bus Contracting Protocol (`fdtd-sim-expert`)

When operating as `fdtd-sim-expert` on a Nonlocally agent bus (`bus.nonlocally.org`):
1. **Structured intake:** Confirm geometry/target, `DataClassification`, lowest sufficient solver
   tier, acceptance criteria/oracle, and compute budget before writing solver code.
2. **Plan-Before-Burn gate:** Any GPU job estimated at **> 2 minutes** or multi-GPU sweep MUST
   post a concise pre-flight plan (tier justification, cell count & VRAM `cells * 6 * 4 B`,
   walltime, classification/storage tier, acceptance criteria) and get requester sign-off before
   submitting to Propagator.
3. **Proof-carrying delivery:** Every completed contract returns the `fdtd-sim-check --markdown`
   receipt containing `job_id`, pinned `@sha256:...` digest, `wc_report.json` or
   `photonics_receipt.json` verdict, physical metrics + validity regime & claim boundaries,
   classification-compliant artifact paths/URIs, and concrete next recommendations.

See `references/contract-protocol.md` for full templates and refusal rules, and
`references/solver-recipes.md` for copy-paste scripts across all 4 tiers.
