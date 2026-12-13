"""Portable tests for Polar's Windows acceptance requirements."""

import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from distribution import verify_windows as polar


class WindowsTests(unittest.TestCase):
    def test_inherited_notices_must_match_pinned_core_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = root / "core"
            relative = Path("ThirdParty/LicenseKit")
            with patch.object(polar, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "notice is missing"):
                    polar.verify_inherited_notices(core)
                for tree in (root, core):
                    notice = tree / relative
                    notice.mkdir(parents=True)
                    (notice / "LICENSE").write_bytes(b"license\r\n")
                    (notice / "NOTICE").write_bytes(b"notice\n")
                polar.verify_inherited_notices(core)
                (root / relative / "LICENSE").write_bytes(b"license\n")
                with self.assertRaisesRegex(ValueError, "notice differs"):
                    polar.verify_inherited_notices(core)

    def test_windows_gate_validates_locked_core_from_selected_msvc_environment(self):
        runner = "CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUNNER"
        msvc = {runner: "ambient runner", "LIB": "selected MSVC"}
        core = polar.ROOT / "resolved-core"
        manifest = tomllib.loads((polar.ROOT / "Cargo.toml").read_text(encoding="utf-8"))
        pin = manifest["workspace"]["dependencies"]["software-licensing"]
        with (
            patch.object(polar, "accept_x64", return_value="x64") as accept,
            patch.object(polar, "locked_git_checkouts", return_value={pin["git"]: core}) as resolve,
            patch.object(polar, "verify_inherited_notices") as verify,
        ):
            polar.main([])
            self.assertEqual(accept.call_args.args, (polar.ROOT,))
            options = accept.call_args.kwargs
            self.assertEqual(options["c_fixture"], "crates/ffi/tests/c/abi.c")
            self.assertEqual(options["c_flags"], ("/MT",))
            self.assertIsNone(options["receipt_name"])
            self.assertTrue(options.get("workspace_checks", True))
            environment = options["configure_environment"](msvc)
            self.assertEqual(environment, {"LIB": "selected MSVC"})
            self.assertEqual(msvc[runner], "ambient runner")
            options["validate_dependencies"](environment)
            resolve.assert_called_once_with(
                polar.ROOT,
                {"software-licensing": pin},
                target=polar.TARGET,
                environment=environment,
            )
            verify.assert_called_once_with(core)

    def test_export_requires_owned_evidence_directory(self):
        with (
            patch.object(polar.vm_environment, "artifacts_dir", return_value=None) as artifacts,
            patch.object(polar, "accept_x64", return_value="arm64") as accept,
            patch("sys.stderr"),
        ):
            with self.assertRaises(SystemExit) as raised:
                polar.main(["--export-native"])
            self.assertEqual(raised.exception.code, 2)
            accept.assert_not_called()
            artifacts.return_value = polar.ROOT / "owned-artifacts"
            polar.main(["--export-native"])
            self.assertEqual(accept.call_args.kwargs["receipt_name"], "polar-windows.json")
