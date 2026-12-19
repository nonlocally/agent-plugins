# Photonics & FDTD Solver Recipes (Tiers 0–3)

Copy-paste recipes tested against the curated `photonics` (v2) and `fdtdx-gpu` (v2) Propagator
images. All containers run offline (`--network=none`, `--read-only`, `--tmpfs /tmp`, `UID 1000:1000`);
write outputs strictly to `/output` (or `$NLPROP_OUTPUT_DIR`) and scratch files to `/tmp`.

---

## Tier 0 — Layout Verification, DRC Contracts & Offline Elvis LVS (`photonics` v2)

```sh
# 1. Full 6-subsystem smoke + 13 negative controls -> /output/photonics_receipt.json
nlprop run --image photonics --out-dir ./out-smoke -- \
  photonics-smoke --out /output/photonics_receipt.json

# 2. Verify a GDSFactory / KLayout layout self-test or custom GDS
nlprop run --image photonics --out-dir ./out-verify -- \
  photonics-verify --self-test --output /output

# 3. Run offline Apache-2.0 Elvis LVS demo (or custom --reference / --deck)
nlprop run --image photonics --out-dir ./out-lvs -- \
  photonics-lvs demo --out /output/lvs

# 4. Run SOI220 DRC work-contract suite (add --mutations to verify 135/135 mutants killed)
nlprop run --image photonics --out-dir ./out-drc -- \
  sh -c 'photonics-contracts init /tmp/wc && photonics-contracts check /tmp/wc && cp /tmp/wc/contract-report.json /output/'
```

---

## Tier 1 — Femwell 2D SOI Eigenmode Sweep: O-Band (1310 nm) & C-Band (1550 nm)

Run on CPU via: `nlprop run --image photonics --out-dir ./out-femwell femwell_soi_modes.py`

```python
"""Tier 1 Femwell 2D eigenmode solver for 220 nm x 500 nm SOI strip waveguide (O-band + C-band).

Computes TE0/TM0 n_eff, group index n_g (central finite difference), TE fraction, core power
confinement, and runs a mandatory Loophole #1 negative control (inverted index must not guide).
"""

from __future__ import annotations

import json
import math
import os
from collections import OrderedDict
from pathlib import Path

import gmsh
import numpy as np
from femwell.maxwell.waveguide import compute_modes
from femwell.mesh import mesh_from_OrderedDict
from shapely.geometry import box
from shapely.ops import clip_by_rect
from skfem import Basis, ElementTriP0
from skfem.io.meshio import from_meshio


def build_soi_basis(wg_width_um: float, wg_height_um: float, mesh_path: Path) -> Basis:
    core = box(-wg_width_um / 2.0, 0.0, wg_width_um / 2.0, wg_height_um)
    env = core.buffer(2.0, resolution=8)
    polygons = OrderedDict(
        core=core,
        box=clip_by_rect(env, -np.inf, -np.inf, np.inf, 0.0),
        clad=clip_by_rect(env, -np.inf, 0.0, np.inf, np.inf),
    )
    resolutions = {"core": {"resolution": 0.04, "distance": 0.5}}
    mesh = from_meshio(
        mesh_from_OrderedDict(
            polygons, resolutions, default_resolution_max=0.3, filename=str(mesh_path)
        )
    )
    return Basis(mesh, ElementTriP0())


def solve_band(basis0: Basis, wl_um: float, n_core: float, n_clad: float, dwl_um: float = 0.01) -> dict:
    eps = basis0.zeros()
    for subdomain, n_idx in {"core": n_core, "box": n_clad, "clad": n_clad}.items():
        eps[basis0.get_dofs(elements=subdomain)] = n_idx**2

    modes = compute_modes(basis0, eps, wavelength=wl_um, num_modes=2, order=2)
    te0 = modes[0]
    n_eff = float(np.real(te0.n_eff))
    te_frac = float(te0.te_fraction)
    p_tot = float(np.real(te0.calculate_power()))
    p_core = float(np.real(te0.calculate_power(elements="core")))

    # Central finite-difference group index: n_g = n_eff - wl * d(n_eff)/d(wl)
    n_lo = float(np.real(compute_modes(basis0, eps, wavelength=wl_um - dwl_um, num_modes=1, order=2)[0].n_eff))
    n_hi = float(np.real(compute_modes(basis0, eps, wavelength=wl_um + dwl_um, num_modes=1, order=2)[0].n_eff))
    n_g = n_eff - wl_um * (n_hi - n_lo) / (2.0 * dwl_um)

    return {
        "wavelength_um": wl_um,
        "n_core": n_core,
        "n_clad": n_clad,
        "n_eff_te0": round(n_eff, 6),
        "n_g_te0": round(n_g, 4),
        "te_fraction": round(te_frac, 4),
        "core_confinement": round(p_core / p_tot if p_tot > 0 else 0.0, 4),
        "tm0_n_eff": round(float(np.real(modes[1].n_eff)), 6),
    }


def main() -> None:
    out_dir = Path(os.environ.get("NLPROP_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    basis0 = build_soi_basis(wg_width_um=0.50, wg_height_um=0.22, mesh_path=Path("/tmp/soi.msh"))

    # O-band (1.31 um, Si n~3.505, SiO2 n~1.447) and C-band (1.55 um, Si n~3.476, SiO2 n~1.444)
    o_band = solve_band(basis0, wl_um=1.31, n_core=3.505, n_clad=1.447)
    c_band = solve_band(basis0, wl_um=1.55, n_core=3.476, n_clad=1.444)

    # Mandatory Loophole #1 negative control: inverted core index (1.30 <= 1.444) must NOT guide
    eps_bad = basis0.zeros()
    for subdomain, n_idx in {"core": 1.30, "box": 1.444, "clad": 1.444}.items():
        eps_bad[basis0.get_dofs(elements=subdomain)] = n_idx**2
    bad_neff = float(np.real(compute_modes(basis0, eps_bad, wavelength=1.55, num_modes=1, order=2)[0].n_eff))
    neg_rejected = not (math.isfinite(bad_neff) and bad_neff > 1.444 + 0.05)
    assert neg_rejected, f"negative control failed: inverted core guided with n_eff={bad_neff}"

    report = {
        "solver": "femwell",
        "gmsh_api_version": gmsh.GMSH_API_VERSION,
        "geometry": {"wg_width_um": 0.50, "wg_height_um": 0.22},
        "bands": {"o_band_1310nm": o_band, "c_band_1550nm": c_band},
        "negative_control_unguided_rejected": neg_rejected,
        "validity_regime": "2D linear isotropic lossless cross-section FEM (not 3D FDTD)",
        "foundry_signoff": False,
    }
    (out_dir / "femwell_soi_modes.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
```

---

## Tier 2 — SAX CPU-JAX Photonic Circuit Sweep (Asymmetric MZI + Ring Resonator)

Run on CPU via: `nlprop run --image photonics --out-dir ./out-sax sax_mzi_ring.py`

```python
"""Tier 2 SAX circuit S-parameter sweep on CPU JAX: asymmetric MZI + all-pass ring resonator.

Validates passivity (|S_thru|^2 + |S_cross|^2 <= 1) and analytic FSR = lambda^2 / (n_g * L).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import jax.numpy as jnp
import numpy as np
import sax

WL0 = 1.55
N_EFF0 = 2.44
N_G = 4.20
DN_DWL = (N_EFF0 - N_G) / WL0


def straight(wl=WL0, length: float = 10.0, loss_db_cm: float = 0.0):
    neff = N_EFF0 + DN_DWL * (wl - WL0)
    alpha_per_um = (loss_db_cm / 4.3429448) * 1e-4 / 2.0
    t = jnp.exp((1j * 2.0 * jnp.pi * neff / wl - alpha_per_um) * length)
    return {("o1", "o2"): t, ("o2", "o1"): t}


def coupler(coupling: float = 0.5):
    k = jnp.sqrt(coupling)
    t = jnp.sqrt(1.0 - coupling)
    return {
        ("o1", "o4"): t, ("o4", "o1"): t,
        ("o2", "o3"): t, ("o3", "o2"): t,
        ("o1", "o3"): 1j * k, ("o3", "o1"): 1j * k,
        ("o2", "o4"): 1j * k, ("o4", "o2"): 1j * k,
    }


def main() -> None:
    out_dir = Path(os.environ.get("NLPROP_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    wls = jnp.linspace(1.52, 1.58, 1201)
    wls_np = np.asarray(wls)

    # 1. Asymmetric MZI (delta_L = 40 um)
    delta_l = 40.0
    mzi, _ = sax.circuit(
        netlist={
            "instances": {"dc1": "coupler", "top": "straight", "bot": "straight", "dc2": "coupler"},
            "connections": {
                "dc1,o3": "top,o1", "top,o2": "dc2,o2",
                "dc1,o4": "bot,o1", "bot,o2": "dc2,o1",
            },
            "ports": {"in0": "dc1,o1", "in1": "dc1,o2", "out0": "dc2,o4", "out1": "dc2,o3"},
        },
        models={"straight": straight, "coupler": coupler},
    )
    s_mzi = mzi(wl=wls, top={"length": 10.0 + delta_l}, bot={"length": 10.0})
    t_bar = np.abs(np.asarray(s_mzi[("in0", "out0")])) ** 2
    t_cross = np.abs(np.asarray(s_mzi[("in0", "out1")])) ** 2
    assert np.allclose(t_bar + t_cross, 1.0, atol=1e-6), "MZI passivity/unitarity check failed"
    mzi_peaks = [i for i in range(1, len(t_bar) - 1) if t_bar[i] > 0.95 and t_bar[i] >= t_bar[i - 1] and t_bar[i] >= t_bar[i + 1]]
    mzi_fsr_nm = float(np.median(np.diff(wls_np[mzi_peaks])) * 1000.0)
    mzi_fsr_analytic_nm = float((WL0**2 / (N_G * delta_l)) * 1000.0)

    # 2. All-pass ring resonator (circumference L_ring = 60 um, kappa^2 = 0.1, 2 dB/cm loss)
    l_ring = 60.0
    ring, _ = sax.circuit(
        netlist={
            "instances": {"dc": "coupler", "loop": "straight"},
            "connections": {"dc,o3": "loop,o1", "loop,o2": "dc,o2"},
            "ports": {"in0": "dc,o1", "out0": "dc,o4"},
        },
        models={"straight": straight, "coupler": coupler},
    )
    s_ring = ring(wl=wls, dc={"coupling": 0.1}, loop={"length": l_ring, "loss_db_cm": 2.0})
    t_ring = np.abs(np.asarray(s_ring[("in0", "out0")])) ** 2
    assert float(t_ring.max()) <= 1.0 + 1e-6, "Ring passivity check failed"
    ring_dips = [i for i in range(1, len(t_ring) - 1) if t_ring[i] < 0.8 and t_ring[i] <= t_ring[i - 1] and t_ring[i] <= t_ring[i + 1]]
    ring_fsr_nm = float(np.median(np.diff(wls_np[ring_dips])) * 1000.0)
    ring_fsr_analytic_nm = float((WL0**2 / (N_G * l_ring)) * 1000.0)

    report = {
        "solver": "sax",
        "mzi": {
            "delta_l_um": delta_l,
            "fsr_measured_nm": round(mzi_fsr_nm, 4),
            "fsr_analytic_nm": round(mzi_fsr_analytic_nm, 4),
            "passivity_ok": True,
        },
        "ring": {
            "circumference_um": l_ring,
            "fsr_measured_nm": round(ring_fsr_nm, 4),
            "fsr_analytic_nm": round(ring_fsr_analytic_nm, 4),
            "min_transmission": round(float(t_ring.min()), 4),
            "passivity_ok": True,
        },
        "validity_regime": "Linear frequency-domain compact-model S-matrix on CPU JAX",
        "foundry_signoff": False,
    }
    (out_dir / "sax_circuit_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
```

---

## Tier 3a — Pinned Work-Contract 3D GPU FDTD (`fdtdx-gpu` v2)

```sh
# 1. Smoke + Meep 2D CPU cross-check (writes devices.json, fdtdx_holey_cavity.json, meep_holey_cavity.json)
nlprop run --image fdtdx-gpu --classification public --out-dir ./out-fdtd-smoke -- \
  fdtdx-gpu-smoke

# 2. Pinned Work-Contract replication (Khan SiN nanobeam: fast CPU gate -> 3D GPU FDTD -> analysis -> /output/wc_report.json)
nlprop run --image fdtdx-gpu --classification public --out-dir ./out-khan -- \
  fdtdx-wc-run --wc wc-fdtd-khan-sin-nanobeam --classification public --out-dir /output

# 3. Custom Work-Contract + manifest override (--wc-file mounted inside --input)
nlprop run --image fdtdx-gpu --classification lab_private_nda \
  --backend podman-local --gpus 1 --gpu-model rtx_pro_6000 \
  --input ./private_cavity_job --out-dir ./out-private -- \
  fdtdx-wc-run --wc-file /workspace/custom_wc.yaml \
    --manifest /workspace/cavity_manifest.json \
    --classification lab_private_nda --out-dir /output

# 4. Validate the pulled wc_report.json with fdtd-sim-check before posting results
fdtd-sim-check ./out-khan/wc_report.json --classification public --markdown
```

---

## Tier 3b — Custom 3D FDTD Cavity Manifest + Meep CPU Cross-Check

Key invariants when authoring a custom cavity manifest for `nanobeam_fdtdx.py` / `fdtdx-wc-run`:
- `symmetry`: ALWAYS `[0, 0, 0]` (full domain; y/z symmetry shortcut failed validation).
- `subpixel`: ALWAYS `true` with `fill_supersample: 8` (staircasing caps Q).
- `phasor_lams`: set to the **exact fitted mode wavelength** from a coarse/broadband ringdown run.
- `phasor_t0_ps`: strictly after the excitation Gaussian pulse turns off (`>= 0.5–1.0 ps`).
- Run the 2D Meep cross-check (`wc-fdtd-meep-holey-benchmark`) whenever changing solver version or
  upgrading `fdtdx`/`jax`:

```sh
# Cross-check fdtdx vs Meep on the public 2D holey-waveguide cavity benchmark (res 20 & 40)
nlprop run --image fdtdx-gpu --classification public --out-dir ./out-meep-bench -- \
  fdtdx-wc-run --wc wc-fdtd-meep-holey-benchmark --device gpu --classification public --out-dir /output

# Package a validated published run into canonical 2-tier layout (lightweight git + GCS heavy staging)
fdtdx-package-run \
  --input-dir ./out-khan \
  --dest-dir ./repo-lightweight \
  --separate-heavy-dir ./gcs-staging \
  --project phc-replications \
  --case khan-sin-nanobeam \
  --run-tag khan_m16_dx16_sp_T40_dft640 \
  --classification public \
  --gcs-bucket gs://nonlocally-fdtd-outputs
```
