# Photonics & FDTD Solver Recipes (Tiers 0–3)

Copy-paste recipes aligned with `photonics` (v2) and `fdtdx-gpu` (v2) Propagator images. All
containers run offline (`--network=none`, `--read-only`, `--tmpfs /tmp`, `UID 1000:1000`); write
outputs strictly to `/output` (`$NLPROP_OUTPUT_DIR`) and small scratch files (e.g., Gmsh `.msh`
under a few MB) to `/tmp`. **Never write multi-MB 3D FDTD `.npz` dumps to `/tmp`** (on
`slurm-aicr` Apptainer, `/tmp` is a `64 MiB` `tmpfs`) — stage large FDTD raw files in
`/output/_raw_tmp` and remove it after packaging. Every recipe emits a receipt directly checkable
by `fdtd-sim-check`.

---

## Tier 0 — Layout Verification, DRC Contracts & Offline Elvis LVS (`photonics` v2)

```sh
# 1. Full 6-subsystem smoke + 13 negative controls -> /output/photonics_receipt.json
nlprop run --image photonics --out-dir ./out-smoke -- \
  photonics-smoke --out /output/photonics_receipt.json

# 2. GDSFactory / KLayout layout verification + offline Elvis LVS + DRC work contracts
nlprop run --image photonics --out-dir ./out-verify -- photonics-verify --self-test --output /output
nlprop run --image photonics --out-dir ./out-lvs -- photonics-lvs demo --out /output/lvs
nlprop run --image photonics --out-dir ./out-drc -- \
  sh -c 'photonics-contracts init /tmp/wc && photonics-contracts check /tmp/wc && cp /tmp/wc/contract-report.json /output/'
```

---

## Tier 1a — Femwell 2D SOI Eigenmodes with Li/Malitson Sellmeier Dispersion (O-Band + C-Band)

Includes full **Li (1980) Si** and **Malitson (1965) SiO2** Sellmeier dispersion in `n_g` (critical
at 1310 nm where `dn_Si/dlambda ~ -0.175 um^-1` shifts `n_g` by ~5.5%), filters modes by
`te_fraction >= 0.50` across `wl +/- dwl` to avoid TE/TM swaps, and emits `photonics.sim_receipt.v1`.

Run on CPU via: `nlprop run --image photonics --out-dir ./out-femwell femwell_soi_modes.py`

```python
from __future__ import annotations

import json, math, os
from collections import OrderedDict
from pathlib import Path
import gmsh, numpy as np
from femwell.maxwell.waveguide import compute_modes
from femwell.mesh import mesh_from_OrderedDict
from shapely.geometry import box
from shapely.ops import clip_by_rect, unary_union
from skfem import Basis, ElementTriP0
from skfem.io.meshio import from_meshio


def n_si_li(wl_um: float) -> float:
    """Li (1980) Sellmeier for c-Si at 293 K (valid 1.2-14 um; O-band & C-band)."""
    l2 = wl_um**2
    eps = 11.6858 + 0.939816 / l2 + (0.00810461 * 1.1071**2) / (l2 - 1.1071**2)
    return float(math.sqrt(eps))


def n_sio2_malitson(wl_um: float) -> float:
    """Malitson (1965) 3-term Sellmeier for fused silica SiO2."""
    l2 = wl_um**2
    n2 = (
        1.0
        + 0.6961663 * l2 / (l2 - 0.0684043**2)
        + 0.4079426 * l2 / (l2 - 0.1162414**2)
        + 0.8974794 * l2 / (l2 - 9.896161**2)
    )
    return float(math.sqrt(n2))


def build_soi_basis(wg_w: float, wg_h: float, slab_h: float = 0.0, mesh_path: Path = Path("/tmp/soi.msh")) -> Basis:
    """Strip (slab_h=0) or Cornerstone partial-etch rib (wg_h=0.22, slab_h=0.10 or 0.15 um)."""
    ridge = box(-wg_w / 2.0, 0.0, wg_w / 2.0, wg_h)
    core = unary_union([ridge, box(-2.5, 0.0, 2.5, slab_h)]) if slab_h > 0.0 else ridge
    env = box(-2.5, -2.0, 2.5, 2.2)
    polygons = OrderedDict(
        core=core,
        box=clip_by_rect(env, -np.inf, -np.inf, np.inf, 0.0),
        clad=clip_by_rect(env, -np.inf, 0.0, np.inf, np.inf),
    )
    mesh = from_meshio(
        mesh_from_OrderedDict(polygons, {"core": {"resolution": 0.035, "distance": 0.5}}, default_resolution_max=0.3, filename=str(mesh_path))
    )
    return Basis(mesh, ElementTriP0())


def _te_modes(basis0: Basis, wl_um: float, num_modes: int = 4) -> list:
    eps = basis0.zeros()
    n_c, n_cl = n_si_li(wl_um), n_sio2_malitson(wl_um)
    for sub, n_val in {"core": n_c, "box": n_cl, "clad": n_cl}.items():
        eps[basis0.get_dofs(elements=sub)] = n_val**2
    modes = compute_modes(basis0, eps, wavelength=wl_um, num_modes=num_modes, order=2)
    return [m for m in modes if float(m.te_fraction) >= 0.50 and float(np.real(m.n_eff)) > n_cl + 0.02]


def solve_band(basis0: Basis, wl_um: float, dwl_um: float = 0.01) -> dict:
    te = _te_modes(basis0, wl_um, num_modes=4)
    te0 = te[0]
    n_eff = float(np.real(te0.n_eff))
    n_lo = float(np.real(_te_modes(basis0, wl_um - dwl_um, num_modes=4)[0].n_eff))
    n_hi = float(np.real(_te_modes(basis0, wl_um + dwl_um, num_modes=4)[0].n_eff))
    n_g = n_eff - wl_um * (n_hi - n_lo) / (2.0 * dwl_um)
    p_tot = float(np.real(te0.calculate_power()))
    p_core = float(np.real(te0.calculate_power(elements="core")))
    return {
        "wl_um": wl_um,
        "n_si": round(n_si_li(wl_um), 5),
        "n_sio2": round(n_sio2_malitson(wl_um), 5),
        "n_eff_te0": round(n_eff, 6),
        "n_g_te0": round(n_g, 4),
        "te_fraction": round(float(te0.te_fraction), 4),
        "core_confinement": round(p_core / p_tot if p_tot > 0 else 0.0, 4),
        "te_guided_count": len(te),
    }


def main() -> None:
    out_dir = Path(os.environ.get("NLPROP_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    strip_basis = build_soi_basis(wg_w=0.40, wg_h=0.22, slab_h=0.0, mesh_path=Path("/tmp/strip.msh"))
    rib_basis = build_soi_basis(wg_w=0.45, wg_h=0.22, slab_h=0.10, mesh_path=Path("/tmp/rib.msh"))
    o_strip = solve_band(strip_basis, wl_um=1.31)
    c_strip = solve_band(strip_basis, wl_um=1.55)
    o_rib = solve_band(rib_basis, wl_um=1.31)

    # Loophole #1 negative control: inverted core n=1.30 <= SiO2 cladding must NOT guide
    eps_bad = strip_basis.zeros()
    for sub, n_val in {"core": 1.30, "box": 1.447, "clad": 1.447}.items():
        eps_bad[strip_basis.get_dofs(elements=sub)] = n_val**2
    bad_neff = float(np.real(compute_modes(strip_basis, eps_bad, wavelength=1.31, num_modes=1, order=2)[0].n_eff))
    neg_ok = not (math.isfinite(bad_neff) and bad_neff > 1.447 + 0.05)

    receipt = {
        "schema_version": "photonics.sim_receipt.v1",
        "ok": neg_ok,
        "classification": "public",
        "solver": "femwell",
        "solver_versions": {"gmsh": gmsh.GMSH_API_VERSION},
        "metrics": {"o_band_strip_400nm": o_strip, "c_band_strip_400nm": c_strip, "o_band_cornerstone_rib_100nm_slab": o_rib},
        "negative_controls": [{"name": "inverted_index_unguided", "observed_failed": neg_ok}],
        "validity_regime": "2D linear isotropic lossless FEM with Li(1980) Si + Malitson(1965) SiO2 Sellmeier dispersion",
        "foundry_signoff": False,
        "neo4j_direct_write": False,
    }
    (out_dir / "femwell_soi_modes.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
```

---

## Tier 1b — Cornerstone Thermal Phase Shifter, Coupler Supermodes & FabLean Process Corners

Concise building blocks for `[lean_eda]` O-band active/passive device contracts (all run on CPU in `photonics` v2):

- **2D Thermal Phase Shifter (`femwell.thermal` -> `P_pi`):**
  ```python
  from femwell.thermal import solve_thermal
  # Solve steady-state heat equation on cross-section with TiN heater (k_Si=148, k_SiO2=1.38 W/m/K),
  # extract mean core temperature rise dT_core per W/um, then P_pi = lambda / (2 * dn_dT * dT_per_W_um)
  # with dn_Si/dT = 1.86e-4 K^-1 (at 1310-1550 nm).
  basis_t, temp = solve_thermal(basis0, thermal_conductivity, specific_conductivity={"heater": 1.0}, current_densities={"heater": j_a_per_um2}, fixed_boundaries={"bottom": 300.0})
  ```
- **Directional Coupler Even/Odd Supermodes (`L_pi`):**
  Place two cores at `x = +/- (wg_w + gap) / 2` in `polygons` (`OrderedDict(core_l=..., core_r=..., box=..., clad=...)`), solve `num_modes=4`, pick the two highest-`n_eff` TE modes (`te_fraction >= 0.50`: symmetric `n_even`, antisymmetric `n_odd`), and compute crossover length `L_pi_um = wl_um / (2.0 * abs(n_even - n_odd))`.
- **FabLean Process-Corner & O-Band PN Depletion Hooks:**
  - Sweep `(wg_w +/- 0.010 um, wg_h +/- 0.005 um)` in Tier 1 to tabulate `dn_eff/dw`, `dn_eff/dh`, and thermal drift `dlambda/dT = (lambda / n_g) * (dn_eff/dT)`, then propagate corners into Tier 2 `SAX` Monte Carlo sweeps.
  - For O-band Si PN depletion phase shifters (`1310 nm`), apply the Soref-Bennett free-carrier plasma dispersion relations (`dn_e = -6.2e-22 * dN^1.0`, `dn_h = -6.0e-18 * dP^0.8` cm^-3; `dalpha` in cm^-1) weighted by the Tier 1 Femwell rib modal overlap to obtain `V_pi * L` and insertion loss vs reverse bias.

---

## Tier 2 — SAX CPU-JAX Circuit Sweep (Asymmetric MZI + Ring Resonator)

Run on CPU via: `nlprop run --image photonics --out-dir ./out-sax sax_mzi_ring.py`

```python
from __future__ import annotations

import json, os
from pathlib import Path
import jax.numpy as jnp, numpy as np, sax

WL0, N_EFF0, N_G = 1.31, 2.38, 4.35
DN_DWL = (N_EFF0 - N_G) / WL0


def straight(wl=WL0, length: float = 10.0, loss_db_cm: float = 0.0):
    neff = N_EFF0 + DN_DWL * (wl - WL0)
    alpha = (loss_db_cm / 4.3429448) * 1e-4 / 2.0
    t = jnp.exp((1j * 2.0 * jnp.pi * neff / wl - alpha) * length)
    return {("o1", "o2"): t, ("o2", "o1"): t}


def coupler(coupling: float = 0.5):
    k, t = jnp.sqrt(coupling), jnp.sqrt(1.0 - coupling)
    return {("o1", "o4"): t, ("o4", "o1"): t, ("o2", "o3"): t, ("o3", "o2"): t, ("o1", "o3"): 1j * k, ("o3", "o1"): 1j * k, ("o2", "o4"): 1j * k, ("o4", "o2"): 1j * k}


def main() -> None:
    out_dir = Path(os.environ.get("NLPROP_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    wls = jnp.linspace(1.26, 1.36, 1001)
    wls_np = np.asarray(wls)

    delta_l = 40.0
    mzi, _ = sax.circuit(
        netlist={
            "instances": {"dc1": "coupler", "top": "straight", "bot": "straight", "dc2": "coupler"},
            "connections": {"dc1,o3": "top,o1", "top,o2": "dc2,o2", "dc1,o4": "bot,o1", "bot,o2": "dc2,o1"},
            "ports": {"in0": "dc1,o1", "in1": "dc1,o2", "out0": "dc2,o4", "out1": "dc2,o3"},
        },
        models={"straight": straight, "coupler": coupler},
    )
    s_mzi = mzi(wl=wls, top={"length": 10.0 + delta_l}, bot={"length": 10.0})
    p_sum = np.abs(np.asarray(s_mzi[("in0", "out0")])) ** 2 + np.abs(np.asarray(s_mzi[("in0", "out1")])) ** 2
    t_bar = np.abs(np.asarray(s_mzi[("in0", "out0")])) ** 2
    peaks = [i for i in range(1, len(t_bar) - 1) if t_bar[i] > 0.95 and t_bar[i] >= t_bar[i - 1] and t_bar[i] >= t_bar[i + 1]]
    fsr_nm = float(np.median(np.diff(wls_np[peaks])) * 1000.0)
    fsr_ref_nm = float((WL0**2 / (N_G * delta_l)) * 1000.0)

    # Loophole #1 negative control: disconnected top arm breaks lossless unitarity
    broken, _ = sax.circuit(
        netlist={"instances": {"dc1": "coupler", "top": "straight", "bot": "straight", "dc2": "coupler"}, "connections": {"dc1,o3": "top,o1", "dc1,o4": "bot,o1", "bot,o2": "dc2,o1"}, "ports": {"in0": "dc1,o1", "out0": "dc2,o4", "out1": "dc2,o3"}},
        models={"straight": straight, "coupler": coupler},
    )
    sb = broken(wl=wls, top={"length": 10.0 + delta_l}, bot={"length": 10.0})
    neg_broken = not bool(np.allclose(np.abs(np.asarray(sb[("in0", "out0")])) ** 2 + np.abs(np.asarray(sb[("in0", "out1")])) ** 2, 1.0, atol=1e-3))

    receipt = {
        "schema_version": "photonics.sim_receipt.v1",
        "ok": bool(np.allclose(p_sum, 1.0, atol=1e-6) and abs(fsr_nm - fsr_ref_nm) / fsr_ref_nm < 0.05 and neg_broken),
        "classification": "public",
        "solver": "sax",
        "sparam_metrics": {"max_power_sum": round(float(p_sum.max()), 6), "mzi_fsr_nm": round(fsr_nm, 4), "mzi_fsr_analytic_nm": round(fsr_ref_nm, 4)},
        "negative_controls": [{"name": "disconnected_mzi_arm_breaks_unitarity", "observed_failed": neg_broken}],
        "validity_regime": "Linear frequency-domain compact-model S-matrix on CPU JAX (O-band 1260-1360 nm)",
        "foundry_signoff": False,
        "neo4j_direct_write": False,
    }
    (out_dir / "sax_circuit_report.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
```

---

## Tier 3a/3b — Pinned Work-Contract 3D GPU FDTD & Meep Cross-Check (`fdtdx-gpu` v2)

- **CRITICAL Apptainer `/tmp` rule (`64 MiB` `tmpfs`):** On `slurm-aicr` Apptainer, `/tmp` is
  only `64 MiB`, whereas 3D FDTD dumps (`*_phasor.npz` + `*_raw.npz`) are `80+ MB`! **NEVER**
  stage raw FDTD outputs under `/tmp/wc_raw`. Stage under `/output/_raw_tmp` (Slurm scratch),
  package into `/output/packaged` + `/output/heavy-stage`, copy `wc_report.json` to
  `/output/wc_report.json`, and `rm -rf /output/_raw_tmp`.
- **Measured Blackwell walltime & silent compute:** `wc-fdtd-khan-sin-nanobeam` (`dx=16 nm`,
  `40 ps`, `13.9M cells x 1.31M steps`) takes **~38 min** GPU compute (**~44 min** job total) on
  RTX PRO 6000 Blackwell — set `--walltime 3600` minimum. `show_progress=False` produces silent
  stdout during GPU time-stepping (normal, not hung).

```sh
# 1. Smoke + CPU Meep benchmark parity
nlprop run --image fdtdx-gpu --classification public --out-dir ./out-smoke -- fdtdx-gpu-smoke

# 2. Pinned Work-Contract replication + canonical 2-tier packaging (published tier)
nlprop run --image fdtdx-gpu --classification public --walltime 3600 --out-dir ./out-khan -- \
  sh -c 'set -e; \
         fdtdx-wc-run --wc wc-fdtd-khan-sin-nanobeam --classification public --out-dir /output/_raw_tmp && \
         fdtdx-package-run --input-dir /output/_raw_tmp --dest-dir /output/packaged \
           --separate-heavy-dir /output/heavy-stage --project phc-replications \
           --case khan-sin-nanobeam --run-tag khan_m16_dx16_sp_T40_dft640 \
           --classification public --gcs-bucket gs://nonlocally-fdtd-outputs && \
         cp /output/_raw_tmp/wc_report.json /output/wc_report.json && \
         rm -rf /output/_raw_tmp'

# 3. Validate pulled receipt + run_manifest before posting on bus
fdtd-sim-check ./out-khan/wc_report.json \
  --run-manifest ./out-khan/packaged/fdtd-sims/phc-replications/khan-sin-nanobeam/khan_m16_dx16_sp_T40_dft640/run_manifest.json \
  --classification public --backend slurm-aicr --trust-zone engaging-federated --markdown
```

---

## Tier 3c — Waveguide-Port 3D FDTD S-Parameters (MMI, Y-Branch, Bends, Crossings, Gratings)

For non-cavity multi-port devices (`S_21(lambda)`, `S_11(lambda)`, crosstalk `S_31(lambda)`):
1. **Normalize against a straight reference waveguide** of identical cross-section, grid `dx`, and
   PMLs so source injection spectrum cancels cleanly (`S_21 = a_out / a_ref`, `S_11 = (b_in - b_ref) / a_ref`).
2. **In `fdtdx` (GPU):** Use `ModePlaneSource` + `PoyntingFluxDetector` / `PhasorDetector` mode
   overlap at input/output ports with `subpixel_smoothing=True` and full domain (`symmetry=[0,0,0]`).
3. **Cross-check in CPU `Meep 1.36.0`:** Use `mp.EigenModeSource` + `add_mode_monitor` +
   `get_eigenmode_coefficients` on a 2D/coarse-3D reference slice.
4. **Mandatory passivity, reciprocity & negative control:** Assert
   `max(sum_j |S_j1|^2) <= 1.0 + 1e-3`, reciprocity `|S_21 - S_12| <= 1e-2` (for reciprocal
   passive devices), and a deliberate broken-gap negative control (`transmission < -10 dB`). Emit
   `schema_version: "fdtdx.sparam_report.v1"` with `sparam_metrics` (`max_power_sum`,
   `max_reciprocity_error`, `insertion_loss_db`, `return_loss_db`), `negative_controls`,
   `validity_regime`, `classification`, and `foundry_signoff: false` — validated directly by
   `fdtd-sim-check`!
