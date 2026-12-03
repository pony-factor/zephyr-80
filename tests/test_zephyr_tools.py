"""Offline regression tests for Glove80's opt-in Zephyr tool setup."""
import difflib
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "zephyr_tools", Path(__file__).resolve().parents[1] / "scripts/zephyr_tools.py")
tools = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tools)


class ToolSetupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "user-config/a"
        (self.workspace / "config").mkdir(parents=True)
        (self.workspace / "config/west.yml").write_text(
            "manifest:\n  projects:\n    - name: zmk\n      revision: " +
            tools.SUPPORTED_REVISIONS[0] + "\n")

    def sdk(self, version="0.16.8"):
        sdk = self.root / ("zephyr-sdk-" + version)
        gcc = sdk / "arm-zephyr-eabi/bin/arm-zephyr-eabi-gcc"
        gcc.parent.mkdir(parents=True)
        gcc.write_text("#!/bin/sh\nexit 0\n")
        gcc.chmod(0o755)
        (sdk / "cmake").mkdir()
        return sdk

    def test_pinned_firmware_determines_compatible_sdk(self):
        self.assertEqual(tools.zephyr_version(self.workspace), (3, 5))
        sdk = self.sdk()
        self.assertTrue(tools.compatible_sdk(sdk, (3, 5)))
        self.assertFalse(tools.compatible_sdk(sdk, (4, 0)))
        self.assertFalse(tools.compatible_sdk(self.sdk("0.17.0"), (3, 5)))
        (self.workspace / "zephyr").mkdir()
        (self.workspace / "zephyr/VERSION").write_text("VERSION_MAJOR = 4\nVERSION_MINOR = 1\n")
        self.assertEqual(tools.zephyr_version(self.workspace), (4, 1))

    def test_status_reuses_installed_tools_without_changes(self):
        sdk = self.sdk()
        with patch.object(tools, "sdk_candidate_paths", return_value=iter([sdk])), \
             patch.object(tools, "tools_home", return_value=self.root / "tools"), \
             patch.object(tools, "command_available", return_value=True):
            state = tools.status(self.workspace)
        self.assertTrue(state["ready"])
        self.assertEqual(state["sdk"], str(sdk.resolve()))
        self.assertEqual(state["missing"], [])

    def test_status_detects_incomplete_managed_python_setup(self):
        managed_west = self.root / "tools/venv/bin/west"
        managed_west.parent.mkdir(parents=True)
        managed_west.touch()
        sdk = self.sdk()
        with patch.object(tools, "find_sdk", return_value=sdk), \
             patch.object(tools, "managed_west", return_value=managed_west), \
             patch.object(tools, "command_available", return_value=True):
            state = tools.status(self.workspace)
        self.assertFalse(state["ready"])
        self.assertEqual(state["missing"], ["Zephyr Python packages"])

    def test_no_sdk_install_for_unsupported_zephyr(self):
        (self.workspace / "zephyr").mkdir()
        (self.workspace / "zephyr/VERSION").write_text("VERSION_MAJOR = 4\nVERSION_MINOR = 2\n")
        with patch.object(tools, "find_sdk", return_value=None), \
             patch.object(tools, "verified_download") as download:
            with self.assertRaisesRegex(RuntimeError, "another firmware revision"):
                tools.install_sdk(self.workspace)
            download.assert_not_called()

    def test_tar_rejects_traversal_and_escaping_links(self):
        for name, link in (("../escape", None), ("inside/outside", "../../escape")):
            archive = self.root / "fixture.tar.xz"
            with tarfile.open(archive, "w:xz") as handle:
                if link:
                    item = tarfile.TarInfo(name)
                    item.type = tarfile.SYMTYPE
                    item.linkname = link
                    handle.addfile(item)
                else:
                    data = b"bad"
                    item = tarfile.TarInfo(name)
                    item.size = len(data)
                    handle.addfile(item, io.BytesIO(data))
            with self.assertRaisesRegex(RuntimeError, "Unsafe|escapes"):
                tools.safe_extract(archive, self.root / "unpack")

    def test_older_compatible_sdk_is_not_replaced_by_newest(self):
        sdk = self.sdk("0.16.3")
        with patch.object(tools, "sdk_candidate_paths", return_value=iter([sdk])):
            self.assertEqual(tools.find_sdk((3, 5)), sdk.resolve())


class ImportedPatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.zmk = self.workspace / "zmk"
        self.zmk.mkdir()
        subprocess.run(["git", "init", "-q", str(self.zmk)], check=True)
        self.source = self.zmk / "rgb.h"
        self.source.write_text("stock\n")
        subprocess.run(["git", "-C", str(self.zmk), "add", "rgb.h"], check=True)
        subprocess.run(["git", "-C", str(self.zmk), "-c", "user.name=Test", "-c",
            "user.email=test@example.invalid", "commit", "-qm", "fixture"], check=True)
        self.source.write_text("stock\nshared\n")
        self.support = self.workspace / "config/support"
        self.support.mkdir(parents=True)

    def add_patch(self, name, before, after):
        (self.support / name).write_text("".join(difflib.unified_diff(
            before.splitlines(True), after.splitlines(True),
            fromfile="a/rgb.h", tofile="b/rgb.h")))

    def run_patches(self):
        return subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] /
            "scripts/apply-config-patches.py"), str(self.workspace)], capture_output=True, text=True)

    def test_no_patches(self):
        self.assertEqual(self.run_patches().returncode, 0)
        self.assertEqual(self.source.read_text(), "stock\nshared\n")

    def test_apply_and_retry_after_shared_patch(self):
        self.add_patch("personal.patch", "stock\nshared\n", "stock\nshared\npersonal\n")
        for expected in ("Applied imported", "already applied"):
            result = self.run_patches()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(expected, result.stdout)
            self.assertEqual(self.source.read_text(), "stock\nshared\npersonal\n")

    def test_patches_apply_in_filename_order(self):
        self.add_patch("20-second.patch", "stock\nshared\nfirst\n", "stock\nshared\nfirst\nsecond\n")
        self.add_patch("10-first.patch", "stock\nshared\n", "stock\nshared\nfirst\n")
        for expected in ("Applied imported", "already applied"):
            result = self.run_patches()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.count(expected), 2)
            self.assertEqual(self.source.read_text(), "stock\nshared\nfirst\nsecond\n")
        self.assertEqual(subprocess.check_output(["git", "-C", str(self.zmk),
            "diff", "--cached", "--name-only"], text=True), "")

    def test_incompatible_patch_fails_without_changing_source(self):
        self.add_patch("10-first.patch", "stock\nshared\n", "stock\nshared\nfirst\n")
        self.add_patch("broken.patch", "different\n", "personal\n")
        result = self.run_patches()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("broken.patch does not match", result.stderr)
        self.assertEqual(self.source.read_text(), "stock\nshared\n")


if __name__ == "__main__":
    unittest.main()
