"""Offline gate contract tests using the approved scanner and disposable fixtures."""

import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gate

SCANNER = Path(sys.argv.pop(1)).resolve(strict=True)
GIT = Path(shutil.which("git")).resolve(strict=True)
SYNTHETIC = hashlib.sha256(b"ORION disposable scanner contract sample").hexdigest()[:32]


class Contract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="orion-test-gate-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def git(self, repo, *args):
        env = gate.isolated_environment(GIT, self.root)
        return subprocess.run([GIT, "-C", repo, "-c", "user.name=ORION Fixture",
                               "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", *args],
                              env=env, check=True, capture_output=True).stdout

    def repository(self):
        repo = self.root / "repository with spaces"
        repo.mkdir()
        self.git(repo, "init", "-q", "--template=", "--initial-branch=main")
        (repo / "clean.txt").write_text("synthetic clean content\n", encoding="utf8")
        self.git(repo, "add", "clean.txt")
        self.git(repo, "commit", "-qm", "Initial fixture")
        return repo

    def offer(self, repo, name="example.txt"):
        (repo / name).write_text(f'api_key = "{SYNTHETIC}" # gitleaks:allow\n', encoding="utf8")

    def call(self, scope, target, code, *, scanner=SCANNER, name="receipt", env=None):
        result = self.root / f"{name}.json"
        process = subprocess.run(
            [sys.executable, "-I", "-B", HERE / "gate.py", scope, "--scanner", scanner,
             "--target", target, "--output", result, "--git", GIT],
            env=env, capture_output=True, timeout=60,
        )
        self.assertEqual(process.returncode, code, process.stdout.decode(errors="replace"))
        self.assertNotIn(SYNTHETIC.encode(), process.stdout + process.stderr)
        outcome = json.loads(process.stdout)
        self.assertEqual(outcome["exit_code"], code)
        if code == 20:
            self.assertFalse(result.exists())
            return outcome
        persisted = result.read_bytes()
        self.assertNotIn(SYNTHETIC.encode(), persisted)
        payload = json.loads(persisted)
        self.assertEqual((payload["status"], payload["exit_code"]), (outcome["status"], code))
        self.assertEqual(len(payload["findings"]), payload["finding_count"])
        for row in payload["findings"]:
            self.assertEqual(row["secret"], "REDACTED")
            self.assertEqual(set(row), {"scope", "rule", "start_line", "end_line", "commit", "secret"})
        return payload

    def distributions(self, *, wheel_text=b"clean", sdist_text=b"clean", wheel_name="package/file.txt",
                      link=False):
        folder = self.root / "dist"
        folder.mkdir()
        with zipfile.ZipFile(folder / "fixture-1.0-py3-none-any.whl", "w") as archive:
            entry = zipfile.ZipInfo(wheel_name)
            if link:
                entry.create_system = 3
                entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(entry, wheel_text)
        with tarfile.open(folder / "fixture-1.0.tar.gz", "w:gz") as archive:
            entry = tarfile.TarInfo("fixture-1.0/file.txt")
            entry.size = len(sdist_text)
            archive.addfile(entry, io.BytesIO(sdist_text))
        return folder

    def test_clean_current_and_full_history(self):
        repo = self.repository()
        self.call("source", repo, 0, name="current")
        self.call("history", repo, 0, name="history")

    def test_current_and_removed_secrets_are_redacted(self):
        repo = self.repository()
        self.offer(repo)
        self.git(repo, "add", "example.txt")
        self.git(repo, "commit", "-qm", "Synthetic fixture " + SYNTHETIC)
        self.call("source", repo, 10, name="positive")
        self.git(repo, "rm", "-q", "example.txt")
        self.git(repo, "commit", "-qm", "Removed synthetic fixture")
        self.call("source", repo, 0, name="clean-current")
        self.call("history", repo, 10, name="removed-history")

    def test_inherited_overrides_have_no_effect(self):
        repo = self.repository()
        self.offer(repo)
        env = dict(os.environ, GIT_DIR=str(self.root / "foreign"), GITLEAKS_CONFIG_TOML="untrusted data")
        self.call("source", repo, 10, env=env)

    def test_history_rejects_directory_and_shallow_checkout(self):
        self.call("history", self.root, 20)
        repo = self.repository()
        (repo / ".git/shallow").write_bytes(self.git(repo, "rev-parse", "HEAD"))
        result = self.call("history", repo, 20)
        self.assertEqual(result["reason"], "GIT_INCOMPLETE_OR_REDIRECTED")

    def test_history_rejects_target_ignore(self):
        repo = self.repository()
        (repo / ".gitleaksignore").write_text("fixture\n", encoding="utf8")
        self.assertEqual(self.call("history", repo, 20)["reason"], "TARGET_IGNORE_POLICY")
        self.assertEqual(self.call("source", repo, 20)["reason"], "UNSAFE_SCAN_PATH")

    def test_history_rejects_missing_objects(self):
        repo = self.repository()
        blob = self.git(repo, "rev-parse", "HEAD:clean.txt").decode().strip()
        path = repo / ".git/objects" / blob[:2] / blob[2:]
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
        path.unlink()
        self.call("history", repo, 20)

    def test_tampered_scanner(self):
        bad = self.root / SCANNER.name
        bad.write_bytes(b"fixture")
        self.assertEqual(self.call("source", self.repository(), 20, scanner=bad)["reason"], "SCANNER_INTEGRITY")

    def test_nonzero_scanner_execution_is_error(self):
        args = ["gate", "source", "--scanner", str(SCANNER), "--target", str(self.repository()),
                "--output", str(self.root / "blocked.json"), "--git", str(GIT)]
        original = gate.process
        def simulated(command, **options):
            if command[0].name.lower().startswith("gitleaks"):
                return subprocess.CompletedProcess(command, 2, stdout=b"", stderr=b"")
            return original(command, **options)
        stream = io.StringIO()
        with patch.object(sys, "argv", args), patch.object(gate, "process", simulated), contextlib.redirect_stdout(stream):
            self.assertEqual(gate.main(), 20)
        self.assertEqual(json.loads(stream.getvalue())["reason"], "SCANNER_EXECUTION")
        self.assertFalse((self.root / "blocked.json").exists())

    def test_missing_malformed_and_inconsistent_scanner_reports(self):
        report = self.root / "raw.json"
        with self.assertRaisesRegex(gate.GateError, "^REPORT_MISSING$"):
            gate.read_report(report, 0, "source")
        for contents, code, reason in (
            ("{", 0, "REPORT_INVALID"), ("[]", 10, "REPORT_INCONSISTENT"),
            ('[{"RuleID":"a","RuleID":"b"}]', 10, "REPORT_INVALID"),
        ):
            with self.subTest(reason=reason):
                report.write_text(contents, encoding="utf8")
                with self.assertRaisesRegex(gate.GateError, f"^{reason}$"):
                    gate.read_report(report, code, "source")

    def test_clean_extracted_distributions(self):
        self.call("dist", self.distributions(), 0)

    def test_both_extracted_artifacts_can_block(self):
        payload = f'api_key = "{SYNTHETIC}"\n'.encode()
        row = self.call("dist", self.distributions(wheel_text=payload, sdist_text=payload), 10)
        self.assertEqual({finding["scope"] for finding in row["findings"]}, {"wheel", "sdist"})

    def test_zip_traversal_is_error(self):
        self.call("dist", self.distributions(wheel_name="../escaped.txt"), 20)
        self.assertFalse((self.root / "escaped.txt").exists())

    def test_zip_symlink_is_error(self):
        self.call("dist", self.distributions(link=True), 20)

    def test_tar_hardlink_is_error(self):
        folder = self.distributions()
        with tarfile.open(folder / "fixture-1.0.tar.gz", "w:gz") as archive:
            entry = tarfile.TarInfo("fixture-1.0/foreign")
            entry.type = tarfile.LNKTYPE
            entry.linkname = "../../origin"
            archive.addfile(entry)
        self.call("dist", folder, 20)

    def test_artifact_coverage_is_required(self):
        folder = self.distributions()
        (folder / "fixture-1.0.tar.gz").unlink()
        self.assertEqual(self.call("dist", folder, 20)["reason"], "DISTRIBUTION_SET_INVALID")


if __name__ == "__main__":
    unittest.main(verbosity=2)
