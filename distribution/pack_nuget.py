#!/usr/bin/env python3
"""Build the Polar and pinned Software Licensing NuGet package pair."""

import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from sdk_tooling import artifacts, nuget
from sdk_tooling.c_headers import prepare_generated
from sdk_tooling.dotnet import subprocess_environment
from sdk_tooling.native_plan import ffi_product
from sdk_tooling.windows_delivery import RID
from sdk_tooling.workspaces import temporary_workspace
from sdk_tooling.xcframework import xcframework

from distribution import verify_bindings as bindings
from distribution.verify_windows import CORE_WINDOWS_BUILD, source_inputs, stage_core

RUNTIMES = (*bindings.MACOS_RUNTIMES, RID)


def pack_pair(root, runtimes):
    if sys.platform != "darwin":
        raise ValueError("Pack the Polar and Software Licensing packages on macOS")
    env = subprocess_environment()
    env.pop(bindings.LEGACY_CORE_NATIVE_OVERRIDE, None)
    prepare_generated(root, env=env)
    provider = xcframework(root)
    managed = root / "bindings/dotnet"
    project = bindings.managed_project(root, bindings.VENDOR_PACKAGE)
    with temporary_workspace(None, prefix="polar-nuget-") as work:
        core = work.resolve() / "software-licensing"
        stage_core(env, core, include_macos=True)
        core_version = ffi_product(core).version
        requirements = [
            node.get("Version")
            for node in ET.parse(project).findall("ItemGroup/PackageReference")
            if node.get("Include") == bindings.CORE_PACKAGE
        ]
        if requirements != [f"[{core_version}]"]:
            raise ValueError("Polar NuGet dependency must match the locked core version")
        options = {}
        if RID in runtimes:
            path = Path(".native-build/windows")
            (core / path).mkdir(parents=True)
            shutil.copytree(root / path / CORE_WINDOWS_BUILD / RID, core / path / RID)
            options["windows_source_inputs"] = lambda: source_inputs(provider, artifacts)

        # The base owns its package files and its producer's Tooling revision.
        env["NUGET_PACKAGES"] = str(work / "restore")
        bindings.run(
            "mise",
            "run",
            "sdk-tooling",
            "--",
            "distribution",
            "pack-nuget",
            *(arg for runtime in runtimes for arg in ("--runtime", runtime)),
            cwd=core,
            env=env | {"MISE_TRUSTED_CONFIG_PATHS": str(core)},
        )
        base = core / ".native-build/packages" / f"{bindings.CORE_PACKAGE}.{core_version}.nupkg"
        package = nuget.pack_native(
            provider,
            project=project,
            package_files=bindings.package_files(root, nuget),
            nuget_config=managed / "NuGet.Config",
            input_files=[
                Path(__file__),
                root / "distribution/verify_windows.py",
                root / "distribution/verify_bindings.py",
                root / "mise.toml",
            ],
            runtimes=runtimes,
            sources=[base.parent],
            environment=env,
            **options,
        )
        (retained,) = nuget.publish_package_set((base,), package.parent, runtimes=runtimes)
        return package, retained


def main(argv=None):
    def pack(runtimes):
        """Build the Polar and pinned Software Licensing NuGet package pair."""
        return pack_pair(bindings.ROOT, runtimes)

    nuget.pack_native_cli(pack, argv, runtimes=RUNTIMES, require_all=True, multiple=True)


if __name__ == "__main__":
    main()
