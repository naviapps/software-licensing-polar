"""Verify the provider's managed dependency and package policy."""

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from itertools import product
from pathlib import Path
from unittest.mock import Mock, patch

from sdk_tooling import adapters
from sdk_tooling.windows_delivery import TARGET

from distribution import pack_nuget as pack
from distribution import verify_bindings as bindings


class MacOSRuntimeTests(unittest.TestCase):
    def test_bindings_follow_the_sdk_framework_declaration_in_both_manifest_layouts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for manifest, section in (
                ("sdk-tooling.toml", "checks.rust_c.c"),
                ("sdk-checks.toml", "rust_c.c"),
            ):
                with self.subTest(manifest=manifest):
                    settings = root / manifest
                    settings.write_text(
                        f'[{section}]\nframework = "Renamed/CLicensing.framework"\n'
                    )
                    self.assertEqual(
                        bindings.framework_binary(root, adapters.load),
                        root / "Renamed/CLicensing.framework/CLicensing",
                    )
                    settings.unlink()

    def test_framework_verification_requires_the_library_selected_by_the_receipt(self):
        native = Mock(artifact=Path("Fixture.xcframework"), module="CFixture")
        library = native.artifact / "macos-arm64_x86_64/CFixture.framework/CFixture"
        with self.assertRaisesRegex(ValueError, "differs from the verified native artifact"):
            bindings.verify_framework(native, Path("Other.framework/Other"))
        native.verify.assert_not_called()
        bindings.verify_framework(native, library)
        native.verify.assert_called_once_with()


class NuGetFixtureTests(unittest.TestCase):
    def test_result_path_is_validated_before_packing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / "existing"
            existing.write_text("keep", encoding="utf-8")
            runtime_args = [arg for runtime in pack.RUNTIMES for arg in ("--runtime", runtime)]
            for path in (existing, root / "missing" / "result"):
                with (
                    self.subTest(path=path),
                    patch.object(pack.sys, "platform", "darwin"),
                    patch.object(pack, "pack_pair", side_effect=AssertionError("packing started")),
                    redirect_stderr(StringIO()) as message,
                ):
                    with self.assertRaises(SystemExit) as error:
                        pack.main([*runtime_args, "--result", str(path)])
                    self.assertEqual(error.exception.code, 2)
                    self.assertIn("must name a new file", message.getvalue())
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep")

    def test_declared_consumers_stay_inside_the_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary).resolve()
            root = parent / "checkout"
            root.mkdir()
            (root / "First.cs").write_text("first", encoding="utf-8")
            (root / "Second.cs").write_text("second", encoding="utf-8")
            (parent / "Outside.cs").write_text("outside", encoding="utf-8")
            manifest = root / "sdk-tooling.toml"
            manifest.write_text(
                '[checks.nuget]\nfixtures = ["Second.cs", "First.cs"]\n', encoding="utf-8"
            )
            self.assertEqual(
                bindings.nuget_fixture_sources(root, adapters.load), ["second", "first"]
            )
            manifest.write_text('[checks.nuget]\nfixtures = ["../Outside.cs"]\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "inside the checkout"):
                bindings.nuget_fixture_sources(root, adapters.load)


class DependencySourceTests(unittest.TestCase):
    def test_managed_source_commands_select_a_core_project(self):
        root = Path.cwd() / "relocated"
        core = root / "immutable & core"
        project = bindings.managed_project(core, bindings.CORE_PACKAGE)
        explicit = str(root / "explicit core.csproj")
        commands = (
            ("--source-only", ("run", "--project", root / bindings.MANAGED_TESTS)),
            ("--build-managed", ("build", bindings.managed_project(root, bindings.VENDOR_PACKAGE))),
        )
        overrides = (
            ({}, True),
            ({"CARGO_BUILD_TARGET": TARGET}, True),
            ({"SoftwareLicensingProject": ""}, True),
            ({"SoftwareLicensingProject": explicit}, False),
            ({"SOFTWARELICENSINGPROJECT": explicit}, False),
        )
        for (mode, arguments), (override, resolves_core) in product(commands, overrides):
            env = {"PATH": "selected-tools", **override}
            with (
                self.subTest(mode=mode, override=override),
                patch.object(bindings, "ROOT", root),
                patch.object(bindings.sys, "argv", ["verify_bindings", mode]),
                patch.dict(os.environ, env, clear=True),
                patch.object(bindings, "core_root", return_value=core) as resolve,
                patch.object(bindings, "run") as run,
            ):
                bindings.main()
            expected = env
            if resolves_core:
                resolve.assert_called_once_with(env, target=env.get("CARGO_BUILD_TARGET"))
                expected = env | {"SoftwareLicensingProject": str(project)}
            else:
                resolve.assert_not_called()
            run.assert_called_once_with(
                "dotnet",
                *arguments,
                "--disable-build-servers",
                "--configuration",
                "Release",
                cwd=root,
                env=expected,
            )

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
                    options.extend(("--git-dependency-source", str(core)))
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

    def test_pinned_dependency_resolves_managed_source_from_cargo_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vendor = root / "vendor"
            vendor.mkdir()
            (vendor / "Cargo.toml").write_text(
                '[workspace.dependencies]\nsoftware-licensing = {git="https://example.invalid/core", rev="fixture"}\n'
            )
            core = root / "resolved-core"
            project = (
                core
                / "bindings/dotnet/src/NaviApps.SoftwareLicensing/NaviApps.SoftwareLicensing.csproj"
            )
            project.parent.mkdir(parents=True)
            project.write_text('<Project Sdk="Microsoft.NET.Sdk" />')
            metadata = {
                "packages": [
                    {
                        "name": "software-licensing",
                        "manifest_path": str(core / "crates/core/Cargo.toml"),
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


if __name__ == "__main__":
    unittest.main()
