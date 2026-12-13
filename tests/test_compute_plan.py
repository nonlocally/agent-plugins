"""Exercise the plan CLI against the same synthetic reads as a prospective submit."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


# tests/run.sh uses isolated Python, which excludes the test directory from sys.path.
fixtures = runpy.run_path(str(Path(__file__).with_name("test_compute_routing.py")))
CLI, Probe, worker = (fixtures[k] for k in ("CLI", "Probe", "worker"))
APPLE, PODMAN, LEAN, CUDA = (fixtures[k] for k in ("APPLE", "PODMAN", "LEAN", "CUDA"))
FLEET, WHO = ("GET", "/v1/fleet/summary"), ("GET", "/v1/whoami")


class PlanTests(unittest.TestCase):
    def invoke(self, probe, args, *, fail=False, as_json=True, pack=None, local=False):
        # Only the opted-in tests allow the real single-file packer. Always block uploads and submits.
        forbidden = Mock(side_effect=AssertionError("plan attempted a side effect"))
        bindings = dict(
            PropagatorClient=Mock(return_value=probe),
            resolve_connection=forbidden if local else Mock(return_value=("https://service.invalid", "private-key")),
            pack_input_tar_gz=forbidden,
            pack_file_tar_gz=pack if pack is not None else forbidden,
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

    def test_idle_apple_changing_only_the_image_list(self):
        p = Probe()
        p.workers[1].update(slots_idle=0, slots_busy=1)
        same_digest = LEAN.replace("/nonlocally/", "/different/")
        for images, target, skipped in (
            (["lean-4.35"], PODMAN, (APPLE,)), ([same_digest], PODMAN, (APPLE,)),
            ([], PODMAN, ()), (None, PODMAN, ()),
            (["lean-physlib"], APPLE, ()), ([LEAN], APPLE, ()),
        ):
            if images is None:
                del p.workers[0]["supported_images"]
            else:
                p.workers[0]["supported_images"] = images
            plan = self.compare(p, "--image", LEAN, "--classification", "public",
                                source="fleet", backend=target, skipped=skipped)
            self.assertEqual(plan["image_hint"], "matches")
            self.assertEqual(plan["slot_hint"], "idle" if target == APPLE else "busy")

    def test_match_can_come_from_a_different_row_than_the_counted_slots(self):
        # Two inventories with identical open counts and no open literal pin.
        # The eligible restricted row supplies the only match in the second.
        p = Probe()
        for a, d in ((2, 1), (0, 0), (0, 1), (2, 0)):
            plans = []
            for visible, restricted in ((["lean-physlib"], []), ([], [LEAN])):
                p.workers = [worker(APPLE, ["lean-4.35"], slots_idle=a, slots_busy=2-a),
                             worker(PODMAN, visible, slots_idle=d, slots_busy=1-d),
                             worker(PODMAN, restricted, slots_idle=d, slots_busy=1-d, allowed_account_ids=["self"])]
                plans.append(self.compare(p, "--image", LEAN, "--classification", "public",
                                          "--walltime", "600", source="fleet", backend=PODMAN, skipped=(APPLE,)))
            self.assertEqual(*plans)
            self.assertEqual(plans[0]["image_hint"], "matches")
            self.assertEqual(plans[0]["slot_hint"], "idle" if d else "busy")
            p.workers[-1]["allowed_account_ids"] = ["someone-else"]
            row = self.compare(p, "--image", LEAN, "--classification", "public",
                               "--walltime", "600", source="fleet", backend=PODMAN, skipped=(APPLE,))
            self.assertEqual(row["image_hint"], "unlisted")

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

    def test_bound_plan_matches_the_resolved_submit_and_actual_archive(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "private-π.lean"
            path.write_bytes(b'-- private-body\n#check Nat\n')
            flags = ["--classification", "public", "--image", LEAN, "--input", str(path),
                     "--env", "LABEL=private-env", "--idempotency-key", "private-key"]
            p = Probe()
            submit = CLI.build_parser().parse_args(["submit", *flags])
            spec, src, _ = CLI._build_job_spec(submit, client=p)
            archive, manifest = CLI.pack_input_tar_gz(src)
            self.assertEqual(spec["command"], ["physlib-lean", path.name])
            ordinary = self.invoke(p, flags)
            self.assertNotIn("input_binding", ordinary)
            p.calls.clear()
            pack = Mock(wraps=CLI.pack_file_tar_gz)
            result = self.invoke(p, ["--bind-input", *flags], pack=pack)
            pack.assert_called_once_with(path)
            self.assertEqual(p.calls, [FLEET, WHO])
            self.assertEqual(result.pop("input_binding"), {
                "version": 1, "classification": spec["data_classification"],
                "file_sha256": manifest["files"][0]["sha256"],
                "archive_sha256": sha256(archive).hexdigest(),
                "image_sha256": sha256(LEAN.encode()).hexdigest(),
                "command_sha256": sha256('["physlib-lean","private-π.lean"]'.encode()).hexdigest(),
            })
            self.assertEqual(result, ordinary)

    def test_equal_previews_can_describe_different_public_inputs(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "private-case.lean"
            p = Probe()

            def preview(image, *command):
                args = ["--classification", "public", "--backend", APPLE, "--image", image,
                        "--input", str(path), "--", *command]
                return self.invoke(p, ["--bind-input", *args], pack=CLI.pack_file_tar_gz, local=True)

            path.write_bytes(b"#check Nat")
            first = preview(LEAN, "private-a b", "c")
            command = preview(LEAN, "private-a", "b c")
            image = preview(LEAN.replace("/nonlocally/", "/different/"), "private-a b", "c")
            path.write_bytes(b"#check Nat\n")
            content = preview(LEAN, "private-a b", "c")
            original = first.pop("input_binding")
            for variant, changed in [(command, {"command_sha256"}), (image, {"image_sha256"}),
                                     (content, {"file_sha256", "archive_sha256"})]:
                binding = variant.pop("input_binding")
                self.assertEqual(variant, first)
                self.assertEqual({k for k in binding if binding[k] != original[k]}, changed)
            self.assertEqual(p.calls, [])

    def test_unbound_calls_preserve_validation_and_lookup_order(self):
        p = Probe()
        flags = ["--image", LEAN, "--env", "malformed", "--", "job"]
        self.invoke(p, flags, fail=True)
        self.assertEqual(p.calls, [FLEET, WHO])
        for verb in ("plan", "submit", "run"):
            parser = CLI.build_parser()
            p.calls.clear()
            with self.assertRaisesRegex(CLI.PropagatorApiError, "Invalid --env"):
                CLI._build_job_spec(parser.parse_args([verb, *flags]), client=p)
            self.assertEqual(p.calls, [FLEET, WHO])
            args = parser.parse_args([verb, "--backend", APPLE, "--trust-zone", "cloud-isolated", *flags])
            with self.assertRaises(CLI.PolicyViolationError):
                CLI._build_job_spec(args, client=p)
        # Ordinary auto plan still resolves its settings before building a spec.
        resolver = Mock(side_effect=CLI.CliConfigError("no settings"))
        with patch.dict(CLI.main.__globals__, resolve_connection=resolver), redirect_stderr(StringIO()) as err:
            self.assertEqual(CLI.main(["plan", "--cpus", "0", "--", "job"]), 1)
        self.assertIn("no settings", err.getvalue())

    def test_binding_tracks_executable_mode_and_inferred_basename(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "private-first.lean"
            path.write_bytes(b"#check Nat")
            path.chmod(0o600)

            def binding(file):
                flags = ["--bind-input", "--backend", APPLE, "--classification", "public",
                         "--image", LEAN, "--input", str(file)]
                return self.invoke(Probe(), flags, local=True, pack=CLI.pack_file_tar_gz)["input_binding"]

            before = binding(path)
            path.chmod(0o700)
            executable = binding(path)
            path.chmod(0o600)
            renamed = binding(path.rename(path.with_name("private-next.lean")))
            self.assertEqual({k for k in before if executable[k] != before[k]}, {"archive_sha256"})
            self.assertEqual({k for k in before if renamed[k] != before[k]}, {"archive_sha256", "command_sha256"})

    def test_preview_is_a_local_snapshot_and_submit_packs_again(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "private-case.lean"
            path.write_bytes(b"#check Nat")
            flags = ["--classification", "public", "--image", LEAN, "--input", str(path)]
            p = Probe()
            read_fleet = p.fleet_summary

            def drift():
                path.write_bytes(b"#check Bool")
                return read_fleet()

            with patch.object(p, "fleet_summary", side_effect=drift):
                plan = self.invoke(p, ["--bind-input", *flags], pack=CLI.pack_file_tar_gz)
            preview = plan["input_binding"]
            self.assertEqual(preview["file_sha256"], sha256(b"#check Nat").hexdigest())
            submit = CLI.build_parser().parse_args(["submit", *flags])
            spec, src, _ = CLI._build_job_spec(submit, client=p)
            sink = Mock(spec=CLI.PropagatorClient)
            sink.request_upload_url.return_value = {"mode": "local-http"}
            sink.submit_job.side_effect = lambda body: body
            sent = CLI._submit_job_impl(sink, spec, src)["input_blob"]
            self.assertEqual(sent["files"][0]["sha256"], sha256(b"#check Bool").hexdigest())
            self.assertNotEqual(sent["digest"], "sha256:" + preview["archive_sha256"])

    def test_binding_is_independent_of_unreported_options(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "private-case.lean"
            path.write_bytes(b"#check Nat")
            base = ["--bind-input", "--classification", "public", "--backend", PODMAN, "--image", LEAN,
                    "--input", str(path), "--gpus", "1"]
            first = self.invoke(Probe(), [*base, "--gpu-model", "A100"], local=True, pack=CLI.pack_file_tar_gz)
            for flags in (["--gpu-model", "H200"], ["--env", "LABEL=private-value"], ["--queue", "interactive"],
                          ["--ro-cache", "private-cache"], ["--output-glob", "private-glob"],
                          ["--reservation", "private-reservation"], ["--idempotency-key", "private-key"]):
                with self.subTest(flag=flags[0]):
                    args = base if flags[0] == "--gpu-model" else [*base, "--gpu-model", "A100"]
                    plan = self.invoke(Probe(), [*args, *flags], local=True, pack=CLI.pack_file_tar_gz)
                    self.assertEqual(plan, first)

    def test_binding_is_an_exact_plan_only_opt_in(self):
        parser = CLI.build_parser()
        old = parser.parse_args(["plan", "--b", APPLE, "--", "--bind-input"])
        self.assertEqual(old.backend, APPLE)
        self.assertFalse(old.bind_input)
        self.assertEqual(old.command[-1], "--bind-input")
        for verb, flag in (("plan", "--bi"), ("plan", "--bind-in"), ("run", "--bind-input"),
                           ("submit", "--bind-input")):
            with self.subTest(verb=verb, flag=flag), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                parser.parse_args([verb, flag])

    def test_binding_rejects_unsupported_modes_before_reading_settings(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "private-proof.lean"
            path.write_bytes(b"private-content")
            link = root / "private-link.lean"
            link.symlink_to(path)
            p = Probe()
            flags = ["--bind-input", "--image", LEAN, "--classification", "public"]
            file = ["--input", str(path)]
            for args in (
                flags, [*flags, "--", str(path)], [*flags, "--input", str(root), "--", "private-command"],
                [*flags, "--input", str(link)], [*flags, "--input", str(root / "private-missing.lean")],
                [*flags, *file, "--cpus", "0"], [*flags, *file, "--env", "private-malformed"],
                ["--bind-input", "--image", LEAN, *file],
                [*flags, *file, "--classification", "lab_private_nda"],
                [*flags, *file, "--image", "lean-physlib"],
                [*flags, *file, "--image", "private-ref@sha256:" + "0" * 64],
            ):
                self.invoke(p, args, fail=True, local=True)
            self.invoke(p, [*flags, *file], fail=True, as_json=False, local=True)
            os.link(path, root / "private-hardlink.lean")
            self.invoke(p, [*flags, *file], fail=True, local=True, pack=CLI.pack_file_tar_gz)
            self.assertEqual(p.calls, [])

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
