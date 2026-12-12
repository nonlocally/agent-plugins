"""Offline routing receipts. Build real job specs with only two read-only API responses."""
import hashlib
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/compute/scripts/nlprop"
CLI = SimpleNamespace(**runpy.run_path(str(SCRIPT)))
APPLE = "apple-container"
PODMAN = "podman-local"


def pin(name):
    return f"ghcr.io/nonlocally/{name}@sha256:" + hashlib.sha256(name.encode()).hexdigest()


PHOTONICS = pin("photonics")
LEAN = pin("lean-physlib")
CUDA = pin("pytorch-cu128")
REGISTRY = {"photonics": PHOTONICS, "photonics-gds": PHOTONICS, "lean-physlib": LEAN, "pytorch-cu128": CUDA}


def worker(backend, images, **overrides):
    return {
        "trust_zone": "lab-vetted", "backend_kind": backend, "status": "online",
        "slots_idle": 1, "slots_busy": 0, "supported_images": images, **overrides,
    }


class Probe(CLI.PropagatorClient):
    """Block all transport, including accidental submits and uploads."""

    def __init__(self):
        self.calls = []
        self.workers = [
            worker(APPLE, ["photonics-gds", "lean-4.35", "pytorch-cu128"], slots_idle=2),
            worker(PODMAN, list(REGISTRY), gpus=[{"status": "idle"}]),
        ]
        self.identity = {"account_id": "self", "curated_images": REGISTRY}

    def _request_json(self, method, path, **kwargs):
        self.calls.append((method, path))
        if method == "GET" and path == "/v1/fleet/summary":
            return {"workers": self.workers}
        if method == "GET" and path == "/v1/whoami":
            if isinstance(self.identity, Exception):
                raise self.identity
            return self.identity
        raise AssertionError(self.calls)

    def dry_run(self, image, *flags, classification="public"):
        args = CLI.build_parser().parse_args([
            "run", "--classification", classification, "--image", image, *flags, "--", "python3", "demo.py",
        ])
        spec, _, routed = CLI._build_job_spec(args, client=self)
        return spec, routed


class RoutingTests(unittest.TestCase):
    def test_same_pin_same_backend_preserves_each_job(self):
        for image in ("photonics", "photonics-gds", PHOTONICS):
            with self.subTest(image=image):
                p = Probe()
                spec, routed = p.dry_run(image, "--backend", "auto", "--gpus", "0", "--cpus", "3")
                self.assertEqual((spec["backend_kind"], routed), (APPLE, True))
                self.assertEqual((spec["image"], spec["command"]), (image, ["python3", "demo.py"]))
                self.assertEqual(spec["resources"]["cpu_cores"], 3)
                self.assertEqual(spec["data_classification"], "public")
                self.assertLessEqual(p.calls.count(("GET", "/v1/whoami")), 1)

    def test_only_verified_full_pins_confer_support(self):
        for invalid in ("other:latest", "ghcr.io/nonlocally/image@sha256:" + "ab" * 32, None):
            with self.subTest(invalid=invalid):
                p = Probe()
                p.identity["curated_images"] = {"photonics": invalid, "photonics-gds": invalid}
                self.assertEqual(p.dry_run("photonics")[0]["backend_kind"], PODMAN)
        for other in (pin("different"), PHOTONICS.replace("/photonics@", "/different@")):
            p = Probe()
            p.identity["curated_images"] = {**REGISTRY, "photonics-gds": other}
            self.assertEqual(p.dry_run("photonics")[0]["backend_kind"], PODMAN)

    def test_list_registry_and_worker_claiming_the_actual_ref(self):
        p = Probe()
        p.identity["curated_images"] = [
            {"alias": name, "ref": ref} for name, ref in REGISTRY.items()
        ] + [None, {"alias": 3, "ref": False}]
        p.workers[0]["supported_images"] = [PHOTONICS]
        spec, routed = p.dry_run("photonics", classification="mit_low_risk_research")
        self.assertEqual((spec["backend_kind"], routed), (APPLE, True))

    def test_matching_literal_claims_without_apple_need_no_extra_lookup(self):
        p = Probe()
        p.workers = [worker(PODMAN, ["photonics-gds"])]
        self.assertEqual(p.dry_run("photonics-gds")[0]["backend_kind"], PODMAN)
        self.assertEqual(p.calls, [("GET", "/v1/fleet/summary")])

    def test_server_can_remap_even_a_builtin_alias(self):
        for ref, expected in ((PHOTONICS, APPLE), (CUDA, PODMAN)):
            with self.subTest(backend=expected):
                p = Probe()
                p.identity["curated_images"] = {**REGISTRY, "photonics-gds": ref}
                spec, routed = p.dry_run("photonics-gds")
                self.assertEqual((spec["backend_kind"], routed), (expected, True))
                self.assertEqual(p.calls, [("GET", "/v1/fleet/summary"), ("GET", "/v1/whoami")])

    def test_sensitive_profiles_keep_literal_image_matching(self):
        for tier in ("lab_private_nda", "restricted"):
            p = Probe()
            spec, _ = p.dry_run("photonics", classification=tier)
            self.assertEqual((spec["data_classification"], spec["backend_kind"]), (tier, PODMAN))
            self.assertEqual(p.calls, [("GET", "/v1/fleet/summary")])

    def test_lean_needs_a_matching_pin_for_apple_preference(self):
        for image in ("lean-physlib", LEAN):
            with self.subTest(image=image):
                self.assertEqual(Probe().dry_run(image)[0]["backend_kind"], PODMAN)
        p = Probe()
        p.workers[0]["supported_images"].append(LEAN)
        self.assertEqual(p.dry_run("lean-physlib")[0]["backend_kind"], APPLE)

    def test_gpu_and_amd64_only_image_are_never_auto_routed_to_apple(self):
        for image, count in (("pytorch-cu128", 0), (CUDA, 0), ("photonics", 1)):
            with self.subTest(image=image, count=count):
                spec, _ = Probe().dry_run(image, "--gpus", str(count))
                self.assertEqual((spec["backend_kind"], spec["resources"]["gpu_count"]), (PODMAN, count))

    def test_disjoint_claims_do_not_route_an_unadvertised_cpu_pin(self):
        unknown = pin("custom-eval")
        for image in (unknown, LEAN, "lean-physlib"):
            with self.subTest(image=image):
                p = Probe()
                p.workers = [worker(APPLE, ["python-sci-cpu"])]
                spec, routed = p.dry_run(image, "--gpus", "0")
                self.assertEqual((spec["backend_kind"], routed), (PODMAN, False))
                self.assertEqual((spec["image"], spec["trust_zone"]), (image, "lab-vetted"))

    def test_literal_digest_and_legacy_fleet_remain_usable(self):
        image = pin("custom-eval")
        for claim in ([image], [], None):
            with self.subTest(claim=claim):
                p = Probe()
                p.identity = OSError("offline")
                apple = worker(APPLE, claim)
                if claim is None:
                    del apple["supported_images"]
                p.workers = [apple]
                spec, routed = p.dry_run(image)
                self.assertEqual((spec["backend_kind"], routed), (APPLE, True))
                self.assertEqual(spec["image"], image)

    def test_cpu_alias_of_amd64_image_even_when_all_workers_name_it(self):
        alias = "alternate"
        for tier in ("public", "mit_low_risk_research"):
            for original in ("pytorch-cu128", "nlop-train"):
                with self.subTest(tier=tier, original=original):
                    p = Probe()
                    ref = pin(original)
                    p.identity["curated_images"] = {original: ref, alias: ref}
                    p.workers = [worker(APPLE, [alias]), worker(PODMAN, [alias])]
                    spec, routed = p.dry_run(alias, "--gpus", "0", classification=tier)
                    self.assertEqual((spec["backend_kind"], routed), (PODMAN, True))
                    self.assertEqual(spec["image"], alias)
                    self.assertEqual(spec["resources"]["gpu_count"], 0)
                    self.assertEqual(p.calls.count(("GET", "/v1/whoami")), 1)

    def test_apple_only_alias_uses_registry_when_available(self):
        alias = "alternate"
        for response, backend in (
            ({"curated_images": [{"alias": alias, "ref": CUDA},
                                 {"alias": "pytorch-cu128", "ref": CUDA}]}, PODMAN),
            ({"curated_images": {alias: pin("other"), "pytorch-cu128": CUDA}}, APPLE),
            ({}, APPLE),
            (OSError("offline"), APPLE),
        ):
            with self.subTest(response=response):
                p = Probe()
                p.identity = response
                p.workers = [worker(APPLE, [])]
                spec, routed = p.dry_run(alias)
                self.assertEqual((spec["backend_kind"], routed), (backend, backend == APPLE))

    def test_nonmember_or_unknown_account_does_not_score_a_restricted_worker(self):
        for identity in ({"account_id": "other"}, {}, OSError("offline")):
            with self.subTest(identity=identity):
                p = Probe()
                p.identity = identity
                p.workers[0]["allowed_account_ids"] = ["self"]
                self.assertEqual(p.dry_run("photonics-gds")[0]["backend_kind"], PODMAN)

    def test_member_can_still_route_to_the_matching_worker(self):
        p = Probe()
        p.workers[0]["allowed_account_ids"] = ["self"]
        self.assertEqual(p.dry_run("photonics")[0]["backend_kind"], APPLE)
        self.assertEqual(p.calls.count(("GET", "/v1/whoami")), 1)

    def test_restricted_workers_alone_do_not_claim_a_route(self):
        for acl in (["other"], [], "self", {"self": True}):
            p = Probe()
            p.workers = [worker(PODMAN, ["photonics"], allowed_account_ids=acl)]
            spec, routed = p.dry_run("photonics")
            self.assertEqual((spec["backend_kind"], routed), (PODMAN, False))

    def test_missing_or_older_whoami_keeps_literal_scoring(self):
        for response in ({}, OSError("offline"), CLI.PropagatorNetworkError("offline")):
            p = Probe()
            p.identity = response
            self.assertEqual(p.dry_run("photonics")[0]["backend_kind"], PODMAN)

    def test_malformed_lab_claim_cannot_select_a_federated_or_cloud_backend(self):
        for classification in CLI.DATA_CLASSIFICATIONS:
            for backend in ("cloud-run-job", "slurm-aicr", "slurm-engaging"):
                with self.subTest(classification=classification, backend=backend):
                    p = Probe()
                    p.workers = [worker(backend, ["photonics"])]
                    spec, routed = p.dry_run("photonics", classification=classification)
                    self.assertEqual(
                        (spec["trust_zone"], spec["backend_kind"], routed), ("lab-vetted", PODMAN, False)
                    )
                    self.assertEqual(spec["data_classification"], classification)

    def test_nonlab_explicit_and_private_routing_guards(self):
        for flags in (("--trust-zone", "cloud-isolated"), ("--backend", "slurm-aicr")):
            for tier in ("lab_private_nda", "restricted"):
                p = Probe()
                with self.assertRaises(CLI.PolicyViolationError):
                    p.dry_run("photonics", *flags, classification=tier)
                self.assertEqual(p.calls, [])
        for flags, expected in (
            (("--backend", PODMAN), PODMAN), (("--backend", APPLE), APPLE),
            (("--backend", "slurm-aicr"), "slurm-aicr"),
            (("--trust-zone", "engaging-federated"), "slurm-engaging"),
            (("--trust-zone", "cloud-isolated"), "cloud-run-job"),
        ):
            p = Probe()
            spec, routed = p.dry_run("photonics", *flags)
            self.assertEqual((spec["backend_kind"], routed, p.calls), (expected, False, []))


if __name__ == "__main__":
    unittest.main()
