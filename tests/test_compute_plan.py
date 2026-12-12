"""Exercise the plan CLI against the same synthetic reads as a prospective submit."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch


# tests/run.sh uses isolated Python, which excludes the test directory from sys.path.
fixtures = runpy.run_path(str(Path(__file__).with_name("test_compute_routing.py")))
CLI, Probe, worker = (fixtures[k] for k in ("CLI", "Probe", "worker"))
APPLE, PODMAN, LEAN, CUDA = (fixtures[k] for k in ("APPLE", "PODMAN", "LEAN", "CUDA"))
FLEET, WHO = ("GET", "/v1/fleet/summary"), ("GET", "/v1/whoami")


class PlanTests(unittest.TestCase):
    def invoke(self, probe, args, *, fail=False, as_json=True):
        # Block packing, submission and all real transports even on an unexpected path.
        forbidden = Mock(side_effect=AssertionError("plan attempted a side effect"))
        bindings = dict(
            PropagatorClient=Mock(return_value=probe),
            resolve_connection=Mock(return_value=("https://service.invalid", "private-key")),
            pack_input_tar_gz=forbidden,
            pack_file_tar_gz=forbidden,
            pack_directory_tar_gz=forbidden,
            _submit_job_impl=forbidden,
        )
        out, err = StringIO(), StringIO()
        with (patch.dict(os.environ, {}, clear=True),
              patch.dict(CLI.main.__globals__, bindings),
              patch.object(CLI._OPENER, "open", forbidden),
              patch.object(probe, "upload_blob", forbidden),
              patch.object(probe, "submit_job", forbidden),
              redirect_stdout(out), redirect_stderr(err)):
            code = CLI.main(["plan", *(["--json"] if as_json else []), *args])
        forbidden.assert_not_called()
        self.assertTrue(all(c in (FLEET, WHO) for c in probe.calls))
        for value in ("private-", "@sha256:", "ghcr.io/", Path(__file__).name):
            self.assertNotIn(value, out.getvalue() + err.getvalue())
        if fail:
            self.assertNotEqual(code, 0)
            self.assertEqual(out.getvalue(), "")
            return
        self.assertEqual(code, 0, err.getvalue())
        if not as_json:
            return out.getvalue()
        result = json.loads(out.getvalue())
        self.assertIs(type(result["version"]), int)
        self.assertEqual(result["version"], 1)
        self.assertIs(result["submitted"], False)
        self.assertEqual(result["admission"], "not_tested")
        self.assertIn(result["image_hint"], {"matches", "unlisted", "disjoint", "unchecked"})
        self.assertIn(result["slot_hint"], {"idle", "busy", "unchecked"})
        return result

    def compare(self, probe, *flags, source, backend, skipped=(), command=("private-command",)):
        args = [*flags, "--", *command]
        # The actual submit parser and builder give the route and resources, without submitting.
        probe.calls.clear()
        submit = CLI.build_parser().parse_args(["submit", *args])
        spec, _, routed = CLI._build_job_spec(submit, client=probe)
        expected_calls = list(probe.calls)
        probe.calls.clear()
        result = self.invoke(probe, args)
        self.assertEqual(probe.calls, expected_calls)
        self.assertEqual(result["route_source"], source)
        self.assertEqual(routed, source == "fleet")
        self.assertEqual(result["backend_kind"], backend)
        for field in ("backend_kind", "trust_zone"):
            self.assertEqual(result[field], spec[field])
        resources = {k: v for k, v in spec["resources"].items() if k != "gpu_model"}
        self.assertEqual(result["resources"], resources)
        self.assertTrue(all(type(v) is int for v in result["resources"].values()))
        self.assertEqual(result["skipped_disjoint"], list(skipped))
        return result

    def test_pinned_lean_idle_apple_with_other_images_and_busy_podman(self):
        for tier in ("public", "mit_low_risk_research"):
            p = Probe()
            p.workers[1].update(slots_idle=0, slots_busy=1, gpus=[{"status": "busy"}])
            row = self.compare(p, "--image", LEAN, "--classification", tier, "--gpus", "0",
                               "--cpus", "4", "--memory-gib", "16", "--walltime", "600",
                               source="fleet", backend=PODMAN, skipped=(APPLE,))
            self.assertEqual((row["image_hint"], row["slot_hint"]), ("matches", "busy"))
            self.assertEqual(p.calls, [FLEET, WHO])

    def test_disjoint_fallback_is_distinct_from_a_podman_match(self):
        p = Probe()
        p.workers = [worker(PODMAN, ["photonics"]), worker(APPLE, ["photonics"]),
                     worker(APPLE, ["python-sci-cpu"])]
        row = self.compare(p, "--image", LEAN, source="fallback", backend=PODMAN,
                           skipped=(APPLE, PODMAN))
        self.assertEqual(row["reason"], "no_scored_candidates")
        p.workers = [worker(PODMAN, [LEAN])]
        row = self.compare(p, "--image", LEAN, source="fleet", backend=PODMAN)
        self.assertEqual((row["image_hint"], row["slot_hint"]), ("matches", "idle"))

    def test_backend_shared_by_a_winning_and_a_skipped_row(self):
        # Never combine the winning worker's match with a different worker's idle slot.
        p = Probe()
        busy = worker(APPLE, [LEAN], slots_idle=0, slots_busy=1)
        idle = worker(APPLE, ["photonics"], slots_idle=2)
        for pair in ([busy, idle], [idle, busy]):
            p.workers = pair
            row = self.compare(p, "--image", LEAN, source="fleet", backend=APPLE, skipped=(APPLE,))
            self.assertEqual((row["image_hint"], row["slot_hint"]), ("matches", "busy"))

    def test_unlisted_worker_differs_from_a_disjoint_worker(self):
        for images in ([], None):
            p = Probe()
            apple = worker(APPLE, images)
            if images is None:
                del apple["supported_images"]
            p.workers = [apple]
            row = self.compare(p, "--image", LEAN, source="fleet", backend=APPLE)
            self.assertEqual((row["image_hint"], row["slot_hint"]), ("unlisted", "idle"))

    def test_equivalent_alias_and_incompatible_image(self):
        row = self.compare(Probe(), "--image", "photonics", source="fleet", backend=APPLE)
        self.assertEqual(row["image_hint"], "matches")
        self.compare(Probe(), "--image", CUDA, "--gpus", "0", source="fleet", backend=PODMAN)

    def test_preserve_scoring_outside_pinned_cpu_routes(self):
        for tier in ("lab_private_nda", "restricted"):
            p = Probe()
            p.workers = [worker(PODMAN, ["photonics"])]
            row = self.compare(p, "--image", LEAN, "--classification", tier,
                               source="fleet", backend=PODMAN)
            self.assertEqual(row["image_hint"], "disjoint")
        p = Probe()
        p.workers[1].update(supported_images=["photonics"],
                            gpus=[{"status": "idle", "gpu_model": "private-gpu"}])
        self.compare(p, "--image", LEAN, "--gpu-model", "private-gpu",
                     source="fleet", backend=PODMAN)

    def test_skips_describe_only_eligible_rows(self):
        p = Probe()
        p.workers = [worker(APPLE, ["other"], allowed_account_ids=["private-account"]),
                     worker(APPLE, ["other"], status="offline"),
                     worker(APPLE, ["other"], slots_idle=0, slots_busy=0),
                     worker(PODMAN, [LEAN])]
        self.compare(p, "--image", LEAN, source="fleet", backend=PODMAN)

    def test_explicit_and_zone_default_skip_routing_reads(self):
        for flags, source, backend in [
            (("--backend", APPLE), "explicit", APPLE),
            (("--backend", "slurm-aicr"), "explicit", "slurm-aicr"),
            (("--trust-zone", "engaging-federated"), "zone_default", "slurm-engaging"),
        ]:
            p = Probe()
            row = self.compare(p, "--image", LEAN, *flags, source=source, backend=backend)
            self.assertEqual((row["image_hint"], row["slot_hint"]), ("unchecked", "unchecked"))
            self.assertEqual(p.calls, [])

    def test_input_metadata_and_private_fields_stay_out_of_output(self):
        p = Probe()
        p.identity["account_id"] = "private-owner"
        p.workers[0].update(worker_id="private-worker", worker_name="private-host",
                            allowed_account_ids=["private-owner"])
        self.compare(p, "--image", LEAN, "--env", "LABEL=private-env", "--input", str(Path(__file__)),
                     "--ro-cache", "private-cache", "--reservation", "private-reservation",
                     "--idempotency-key", "private-id", "--output-glob", "private-glob",
                     "--memory-gib", "25", "--shm-size-gib", "7",
                     source="fleet", backend=PODMAN, skipped=(APPLE,))

    def test_missing_fleet_or_registry_still_matches_submit(self):
        p = Probe()
        p.workers = []
        row = self.compare(p, "--image", LEAN, source="fallback", backend=PODMAN)
        self.assertEqual(row["reason"], "no_workers")
        p.workers = [worker(APPLE, [LEAN], status="offline")]
        row = self.compare(p, "--image", LEAN, source="fallback", backend=PODMAN)
        self.assertEqual(row["reason"], "no_online_candidates")
        p = Probe()
        p.identity = OSError("private-error")
        self.compare(p, "--image", LEAN, source="fallback", backend=PODMAN, skipped=(APPLE, PODMAN))
        p = Probe()
        with patch.object(p, "fleet_summary", side_effect=OSError("private-error")):
            row = self.compare(p, "--image", LEAN, source="fallback", backend=PODMAN)
            self.assertEqual(row["reason"], "fleet_unavailable")

    def test_human_plan_is_also_read_only(self):
        p = Probe()
        text = self.invoke(p, ["--image", LEAN, "--env", "LABEL=private-value", "--",
                               "private-command"], as_json=False)
        self.assertEqual(p.calls, [FLEET, WHO])
        self.assertIn(PODMAN, text)
        self.assertIn(APPLE, text)
        self.assertIn("No job submitted", text)

    def test_policy_and_resource_errors_fail_before_reads(self):
        for flags in (["--cpus", "0"], ["--classification", "lab_private_nda", "--backend", "slurm-aicr"]):
            p = Probe()
            self.invoke(p, [*flags, "--", "job"], fail=True)
            self.assertEqual(p.calls, [])


if __name__ == "__main__":
    unittest.main()
