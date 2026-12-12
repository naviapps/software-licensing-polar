"""Check the native framework and immutable Core source selection."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sdk_tooling import adapters
from sdk_tooling.windows_delivery import TARGET

from distribution import verify_bindings as bindings


class MacOSRuntimeTests(unittest.TestCase):
    def test_bindings_follow_the_sdk_framework_declaration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "sdk-tooling.toml").write_text(
                '[checks.rust_c.c]\nframework = "Renamed/CLicensing.framework"\n'
            )
            self.assertEqual(
                bindings.framework_binary(root, adapters.load),
                root / "Renamed/CLicensing.framework/CLicensing",
            )

    def test_framework_verification_requires_the_library_selected_by_the_receipt(self):
        native = Mock(artifact=Path("Fixture.xcframework"), module="CFixture")
        library = native.artifact / "macos-arm64_x86_64/CFixture.framework/CFixture"
        with self.assertRaisesRegex(ValueError, "differs from the verified native artifact"):
            bindings.verify_framework(native, Path("Other.framework/Other"))
        native.verify.assert_not_called()
        bindings.verify_framework(native, library)
        native.verify.assert_called_once_with()


class DependencySourceTests(unittest.TestCase):
    def test_installed_consumers_keep_the_host_and_delivery_selections(self):
        core = Path.cwd() / "cargo-checkout"
        manifest = Path.cwd() / "source-manifest.json"
        for windows_x64 in (False, True):
            for captured in (False, True):
                options = (
                    ["--language", "rust", "--windows-architecture", "x64"] if windows_x64 else []
                )
                env = {"VM_RUNNER_SOURCE_MANIFEST": str(manifest)} if captured else {}
                if not captured:
                    options.extend(("--git-dependency-source", f"{bindings.CORE_URL}={core}"))
                with (
                    self.subTest(windows_x64=windows_x64, captured=captured),
                    patch.object(
                        bindings, "locked_core_source", return_value=(core, "a" * 40)
                    ) as resolve,
                    patch.object(
                        adapters, "tooling_command", return_value=("tooling-launcher",)
                    ) as command,
                    patch.object(bindings, "run") as run,
                ):
                    bindings.verify_installed_consumers(env, windows_x64=windows_x64)
                    if captured:
                        resolve.assert_not_called()
                    else:
                        resolve.assert_called_once_with(env, target=TARGET if windows_x64 else None)
                    command.assert_called_once_with(
                        "rust-c-consumers", *options, root=bindings.ROOT
                    )
                    run.assert_called_once_with("tooling-launcher", cwd=bindings.ROOT, env=env)

    def test_pinned_dependency_resolves_sdk_checkout_from_cargo_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vendor = root / "vendor"
            vendor.mkdir()
            (vendor / "Cargo.toml").write_text(
                '[workspace.dependencies]\nsoftware-licensing = {git="https://example.invalid/core", rev="fixture"}\n'
            )
            core = root / "resolved-core"
            manifest = core / "crates/core/Cargo.toml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('[package]\nname = "software-licensing"\n')
            (core / "sdk-tooling.toml").write_text(
                '[[native.artifacts]]\nid = "sdk"\nsymbol_prefix = "software_licensing_"\n'
            )
            (core / "Cargo.lock").write_text("version = 4\n")
            metadata = {
                "packages": [
                    {
                        "name": "software-licensing",
                        "manifest_path": str(manifest),
                    }
                ]
            }
            with (
                patch.object(bindings, "ROOT", vendor),
                patch.object(
                    bindings.subprocess, "check_output", return_value=json.dumps(metadata)
                ) as command,
            ):
                self.assertEqual(bindings.core_root({}), core.resolve())
                target = "x86_64-pc-windows-msvc"
                self.assertEqual(bindings.core_root({}, target=target), core.resolve())
            metadata_command = [
                "cargo",
                "metadata",
                "--locked",
                "--offline",
                "--format-version",
                "1",
            ]
            self.assertEqual(
                command.call_args_list[0].args[0],
                [*metadata_command, "--filter-platform", "host-tuple"],
            )
            self.assertEqual(
                command.call_args_list[1].args[0], [*metadata_command, "--filter-platform", target]
            )

    def test_resolved_checkout_must_match_the_locked_core_revision(self):
        revision = "a" * 40
        source = Path("cargo-checkout")
        with (
            patch.object(bindings, "locked_core_revision", return_value=revision),
            patch.object(bindings, "core_root", return_value=source),
            patch.object(bindings.subprocess, "check_output", return_value="b" * 40) as git,
            self.assertRaisesRegex(ValueError, "differs from the pinned revision"),
        ):
            bindings.locked_core_source({}, target=TARGET)
        git.assert_called_once_with(
            ["git", "rev-parse", "HEAD"],
            cwd=source,
            env={"GIT_NO_REPLACE_OBJECTS": "1"},
            text=True,
        )


if __name__ == "__main__":
    unittest.main()
