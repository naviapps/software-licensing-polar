"""Portable tests for the Windows x64 Polar Rust and C acceptance driver."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sdk_tooling import artifacts

from distribution import verify_windows as polar


class WindowsTests(unittest.TestCase):
    def test_captured_source_requires_commit_fingerprint_and_matching_actions_source(self):
        approved = "b" * 40
        fingerprint = "d" * 64
        env = {"VM_RUNNER_SOURCE_COMMIT": approved, "VM_RUNNER_SOURCE_FINGERPRINT": fingerprint}
        self.assertEqual(polar.acceptance_source(env), (approved, fingerprint))
        with self.assertRaisesRegex(ValueError, "workspace SHA-256"):
            polar.acceptance_source({"VM_RUNNER_SOURCE_COMMIT": approved})
        with self.assertRaisesRegex(ValueError, "Actions revision"):
            polar.acceptance_source(dict(env, GITHUB_SHA="c" * 40))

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

    def test_missing_core_notice_stops_before_building_the_vendor_library(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            commit = "b" * 40
            env = {"VM_RUNNER_SOURCE_COMMIT": commit, "VM_RUNNER_SOURCE_FINGERPRINT": "d" * 64}
            with (
                patch.object(polar, "ROOT", root),
                patch.object(polar.windows, "host_architecture", return_value="x64"),
                patch.object(
                    polar.windows, "native_msvc_environment", return_value=(env, root / "tools")
                ),
                patch.object(polar.bindings, "locked_core_source", return_value=(root, commit)),
                patch.object(polar.subprocess, "run"),
                patch.object(polar.windows, "build_library") as build,
                self.assertRaisesRegex(ValueError, "notice is missing"),
            ):
                polar.main([])
            build.assert_not_called()

    def test_export_requires_a_passing_c_fixture_against_the_verified_vendor_library(self):
        for failure in (None, "C fixture", "staged DLL", "source"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                destination = root / "artifacts"
                built = root / ".native-build/windows/win-x64"
                built.mkdir(parents=True)
                native = SimpleNamespace(root=root, ffi=root / "crates/ffi", library="polar")
                files = {"polar.dll": b"vendor DLL", "polar.dll.lib": b"import library"}
                for name, data in files.items():
                    (built / name).write_bytes(data)
                receipt = {
                    "outputs": artifacts.hashes((built / name for name in files), built),
                    "toolchain": {
                        "backend": "msvc",
                        "host": polar.windows.MSVC_TARGETS["arm64"],
                        "target": polar.TARGET,
                    },
                }
                receipt_bytes = json.dumps(receipt).encode()
                (built / "native-build.json").write_bytes(receipt_bytes)
                commit = "b" * 40
                env = {
                    "VM_RUNNER_ARTIFACTS_DIR": str(destination),
                    "VM_RUNNER_SOURCE_COMMIT": commit,
                    "VM_RUNNER_SOURCE_FINGERPRINT": "d" * 64,
                    "GITHUB_SHA": commit,
                }
                exports = destination / "sdk-windows/win-x64"

                def run(command, *, cwd, **_):
                    if len(command) != 1:
                        return
                    executable = compile_c.call_args.kwargs["output"]
                    self.assertEqual(Path(command[0]), executable)
                    self.assertEqual(cwd, executable.parent)
                    pe_machine.assert_called_once_with(executable, "x64")
                    library = cwd / "polar.dll"
                    self.assertEqual(library.read_bytes(), files[library.name])
                    self.assertFalse(exports.exists())
                    if failure == "C fixture":
                        raise subprocess.CalledProcessError(1, command)
                    if failure == "staged DLL":
                        library.write_bytes(b"changed during C acceptance")
                    if failure == "source":
                        env["VM_RUNNER_SOURCE_FINGERPRINT"] = "e" * 64

                with (
                    patch.object(polar, "ROOT", root),
                    patch.object(polar.windows, "host_architecture", return_value="arm64"),
                    patch.object(
                        polar.windows, "native_msvc_environment", return_value=(env, root / "tools")
                    ),
                    patch.object(polar.bindings, "locked_core_source", return_value=(root, commit)),
                    patch.object(polar, "verify_inherited_notices"),
                    patch.object(polar, "prepare_generated"),
                    patch.object(polar, "ffi_product", return_value=native),
                    patch.object(polar.windows, "build_library", return_value=built),
                    patch.object(polar.windows, "verify_artifact", return_value=(built, receipt)),
                    patch.object(polar.windows, "require_pe_machine") as pe_machine,
                    patch.object(polar.c_compiler, "compile_c") as compile_c,
                    patch.object(polar.subprocess, "run", side_effect=run),
                ):
                    if failure == "C fixture":
                        with self.assertRaises(subprocess.CalledProcessError):
                            polar.main(["--export-native"])
                    elif failure:
                        with self.assertRaisesRegex(ValueError, "changed during.*acceptance"):
                            polar.main(["--export-native"])
                    else:
                        polar.main(["--export-native"])
                        self.assertEqual(
                            {file.name: file.read_bytes() for file in exports.iterdir()},
                            files | {"native-build.json": receipt_bytes},
                        )
                    if failure:
                        self.assertFalse(exports.exists())
                    self.assertEqual(compile_c.call_args.args, (native.ffi / "tests/c/abi.c",))
