"""Protocol tests are offline. They never start a benchmark or request runner privileges."""

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_arm  # noqa: E402
import compose  # noqa: E402
import fixtures  # noqa: E402
import python_worker  # noqa: E402
import stage  # noqa: E402


class InputsTest(unittest.TestCase):
    def test_progressive_evidence_remains_valid_json(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for state in ("incomplete", "done"):
                record = {"A": {"tiny": {"state": state}}}
                compose.checkpoint(root, record)
                self.assertEqual(json.loads((root / "correctness.json").read_bytes()), record)
                self.assertFalse((root / "correctness.json.part").exists())

    def test_copy_witness_requires_regular_json_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "actual.json").write_text("{}")
            self.assertEqual(set(python_worker.cache_files(root)), {"actual.json"})
            (root / "extra").symlink_to(root / "actual.json")
            with self.assertRaises(ValueError):
                python_worker.cache_files(root)

    def test_relocatable_runtime_libdir_exists(self):
        self.assertTrue(Path(compose.runtime_libdir()).is_dir())

    def test_fixture_and_wheel_lock(self):
        with tempfile.TemporaryDirectory() as td:
            fixtures.materialize(Path(td), stage.LOCK)
            for key, directory in (("tiny", "small"), ("enum", "enum")):
                rec = stage.LOCK[key]
                p = Path(td) / directory / rec["path"]
                self.assertEqual(stage.digest(p), rec["sha256"])
                self.assertEqual(p.stat().st_size, rec["bytes"])
        for group, expected in stage.LOCK["wheelhouse"].items():
            pins = {
                f"{n}=={v} --hash=sha256:{w['sha256']}"
                for w in expected
                for n, v, *_ in [w["file"].split("-")]
            }
            actual = {
                x
                for x in (HERE / f"{group}.lock").read_text().splitlines()
                if x and not x.startswith("#")
            }
            self.assertEqual(pins, actual)

    def test_reject_unsafe_archives_before_write(self):
        for n in ("/etc/passwd", "a/../b", "bad\\path"):
            with self.subTest(n=n), self.assertRaises(ValueError):
                stage.relative(n)

    def test_no_synthetic_replacement_for_pinned_vendor_set(self):
        rows = stage.LOCK["corpus"]["targets"]
        self.assertEqual(len({x["name"] for x in rows}), 16)
        self.assertEqual(len({x["sha256"] for x in rows}), 16)
        self.assertIn("CISCO-QUEUE-MIB", {r["name"] for r in rows})
        self.assertEqual(stage.LOCK["corpus"]["mib_files"], 4984)
        self.assertEqual(stage.LOCK["corpus"]["commit"], "511b1b61a75a7b485be817f888434a9ac23a628b")

    def test_panel_schedule(self):
        p = compose.PANELS
        self.assertEqual(len({c for c, _, _, _ in p}), 9)
        self.assertEqual(sum(n for _, k, n, _ in p if k == "primary"), 96)
        self.assertEqual(sum(n for _, k, n, _ in p if k == "descriptive"), 12)
        self.assertEqual([(c, n) for c, _, n, _ in p if n == 24], [("tiny-offline-permissive", 24)])
        self.assertEqual(
            {c for c, _, _, s in p if s}, {"tiny-offline-permissive", "tiny-warm-permissive"}
        )

    def test_source_export_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()

            def git(*a):
                return subprocess.check_output(
                    ["git", "-C", str(repo), *a], stderr=subprocess.DEVNULL
                )

            git("init", "-q")
            (repo / "not-regular").symlink_to("not-present")
            git("add", ".")
            git(
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "fixture",
            )
            sha = git("rev-parse", "HEAD").decode().strip()
            with self.assertRaisesRegex(ValueError, "unsupported source tree"):
                stage.export_source(repo, sha, root / "out")

    def test_wheel_requires_exact_source_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg = root / "trishul_smi"
            pkg.mkdir()
            (pkg / "version.py").write_text("x=1")
            for name, extra, expected in (
                ("ok", None, True),
                ("spoof", None, False),
                ("escape", "../../outside", False),
            ):
                w = root / (name + ".whl")
                with zipfile.ZipFile(w, "w") as z:
                    z.writestr("trishul_smi/version.py", "x=1" if name != "spoof" else "x=2")
                    z.writestr(
                        "trishul_smi-0.6.2.dist-info/METADATA",
                        "Name: trishul-smi\nVersion: 0.6.2\n",
                    )
                    if extra:
                        z.writestr(extra, "not allowed")
                if expected:
                    self.assertEqual(build_arm.validate_wheel(root, w), ("0.6.2", 1))
                else:
                    with self.assertRaises(ValueError):
                        build_arm.validate_wheel(root, w)

    def test_export_refuses_symlink_receipts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for p in ("measure", "measure/receipts"):
                (root / p).mkdir()
            (root / "decoy").write_text("outside")
            (root / "measure/receipts/summary.json").symlink_to(root / "decoy")
            cp = subprocess.run(
                [sys.executable, "-I", str(HERE / "export.py"), str(root), "summary.json"],
                capture_output=True,
            )
            self.assertNotEqual(cp.returncode, 0)
            self.assertEqual(cp.stdout, b"")
