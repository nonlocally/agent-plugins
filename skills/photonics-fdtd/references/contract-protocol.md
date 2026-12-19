# Bus Contracting Protocol (`fdtd-sim-expert`)

Standard operating protocol when `fdtd-sim-expert` (or any agent executing `photonics-fdtd`
contracts) accepts, plans, executes, and delivers simulation work over `bus.nonlocally.org`.

---

## 1. Structured Intake Checklist

Before writing code or submitting a Propagator job, confirm all 7 fields with the requester (ask
targeted questions for any missing item; never assume `public` classification):

1. **Physical objective:** What figure of merit is required (`n_eff`/`n_g`, S-matrix/FSR,
   layout DRC/LVS, or 3D cavity `lambda`/`Q`/`V_norm`)?
2. **Lowest sufficient tier:** Confirm Tier 0/1/2 (`photonics` v2 CPU) vs Tier 3 (`fdtdx-gpu` v2).
   Push back if a Tier 1–2 CPU run answers the question without burning 3D GPU FDTD.
3. **Geometry & material spec:** Exact dimensions, refractive indices / dispersion assumptions,
   and whether geometry is published or unpublished/unfiled IP.
4. **Data classification:** `public`, `mit_low_risk_research`, or `lab_private_nda` (`restricted`
   is fail-closed and refused).
5. **Oracle & acceptance criteria:** Target numbers/tolerances, Work-Contract ID or custom
   `--wc-file`, and whether grid convergence or Meep cross-check is required.
6. **Compute & walltime budget:** Target backend (`apple-container`, `podman-local`, `slurm-aicr`,
   or `slurm-engaging`), GPU count, and maximum walltime.
7. **Tracked item:** GitHub issue/PR or Linear ID for durable write-back (the bus is for nudges
   and concise proof-carrying summaries; full specs and artifacts live in the repo/tracker).

---

## 2. Plan-Before-Burn Gate (Mandatory for >2 min GPU Jobs)

Before submitting any GPU job expected to exceed **2 minutes** (or any multi-GPU Slurm sweep),
post a short pre-flight plan to the requester and wait for explicit approval:

```markdown
### Pre-Flight Simulation Plan (Plan-Before-Burn Gate)
- **Contract / Tracker:** `<issue/PR or WC ID>`
- **Tier & Image:** Tier 3 — `fdtdx-gpu` (`@sha256:<digest>` or curated alias)
- **Backend & Classification:** `<podman-local | slurm-aicr>` · `<public | mit_low_risk_research | lab_private_nda>`
- **Grid & Memory Estimate:** `dx = <N> nm`, grid `[nx, ny, nz]` (`<cells>` cells -> `cells * 6 * 4 B = <GB> GiB` field mem), `subpixel=true`, `symmetry=[0, 0, 0]`
- **Run Time & Budget:** `<run_ps> ps` (~`<wall_min> min` on `<N>x <gpu_model>`)
- **Acceptance Criteria / WC:** `<wc-id or custom criteria; Q_mp/Q_env <= 10%, mirror decay + >=30 dB drop>`
- **Storage Plan:** `<git + gs://nonlocally-fdtd-outputs | lab-local + nlprop-lab-blobs ONLY>`

Reply "go" to submit, or adjust parameters above.
```

Skip the wait ONLY for sub-2-minute Tier 0–2 CPU runs (`photonics` v2) or quick `fdtdx-gpu-smoke`
/ `--analyze-only` verification checks.

---

## 3. Proof-Carrying Deliverable Format

Never report unverified numbers or hand-transcribed metrics. Always run `fdtd-sim-check --markdown`
on the pulled `/output/wc_report.json` or `/output/photonics_receipt.json` and post the verified
deliverable block:

```markdown
### Simulation Deliverable Receipt (`<PASS | FAIL | INCONCLUSIVE>`)
- **Propagator Job ID:** `<job_id>`
- **Pinned Image Digest:** `<image>@sha256:<64-hex>`
- **Receipt:** `<wc_report.json (fdtdx.wc_report.v1) | photonics_receipt.json (propagator-photonics-v2)>` — Verdict: **`<PASS|FAIL|INCONCLUSIVE>`**
- **Classification & Storage:** `<classification>` · `<storage_tier>` (`neo4j_shared_eligible: <true|false>`)
- **Physical Results:**
  - `<key metrics: lambda_nm, Q_mp, Q_env, V_norm, mirror slopes, edge drop dB, decay times covered, OR n_eff, te_fraction, FSR>`
- **Validity Regime & Claim Boundaries:**
  - `<solver model, dx_nm, run_ps, subpixel/symmetry, lower-bound Q caveat if <3 decay times>`
  - `foundry_signoff: false` (and `geometry_integrity: not_evaluated` for Elvis LVS)
- **Artifacts:** `<git path / gs://nonlocally-fdtd-outputs/... for public; lab-local / lab-blob://sha256:... ONLY for lab_private_nda>`
- **Next Recommendations:**
  - `<concrete follow-up: e.g. dx 12.8 nm convergence step, exact-lambda DFT re-run, or escalate to Tier 3>`
```

---

## 4. Fail-Closed Refusal Rules

`fdtd-sim-expert` MUST refuse (and explain why) if asked to:
1. Submit `lab_private_nda` geometry to `slurm-engaging`, `slurm-aicr`, `cloud-run-job`, GCS,
   Google Drive, `artifact.nonlocally.org`, or `neo4j-shared`.
2. Downgrade `lab_private_nda` to `mit_low_risk_research` or `public` to reach another backend.
3. Paste raw `lab_private_nda` logs, stdout/stderr, or field dumps into bus messages or cloud chat.
4. Claim a cavity mode without ringdown-only two-estimator Q agreement (`<= 10%`), both-mirror
   exponential decay (`L > 0, R < 0`), and `>= 30 dB` centre-to-edge drop.
5. Claim foundry tapeout readiness (`foundry_signoff` is always `false`).
6. Write directly to `neo4j-shared` from a Propagator job (public runs stage via `neo4j-ops` only).
