#!/usr/bin/env python3
"""Build and exercise the native Windows x64 Polar SDK on an owned worker."""

import argparse
import subprocess
from pathlib import Path

from sdk_tooling import artifacts, c_compiler, vm_environment, windows
from sdk_tooling.adapters import support_inputs
from sdk_tooling.c_headers import prepare_generated
from sdk_tooling.native_plan import ffi_product
from sdk_tooling.windows_delivery import (
    TARGET,
    export_native,
    locked_fetch_args,
    stage_verified_library,
)
from sdk_tooling.windows_delivery import (
    acceptance_source as read_acceptance_source,
)
from sdk_tooling.workspaces import temporary_workspace

from distribution import verify_bindings as bindings

ROOT = Path(__file__).resolve().parents[1]


def acceptance_source(env):
    return read_acceptance_source(ROOT, match_actions=True, environment=env)


def verify_inherited_notices(core):
    directory = core / "ThirdParty/LicenseKit"
    if not (directory / "LICENSE").is_file() or not (directory / "LICENSE").stat().st_size:
        raise ValueError("Pinned SoftwareLicensing LicenseKit notice is missing")
    for path in directory.rglob("*"):
        if path.is_file():
            inherited = ROOT / "ThirdParty" / path.relative_to(core / "ThirdParty")
            if not inherited.is_file() or inherited.read_bytes() != path.read_bytes():
                raise ValueError("Polar inherited LicenseKit notice differs from SoftwareLicensing")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--export-native", action="store_true", help="Export the accepted Windows x64 build"
    )
    args = parser.parse_args(argv)
    host = windows.host_architecture()
    env, tools = windows.native_msvc_environment(host, target_architecture="x64")
    env["RUSTUP_AUTO_INSTALL"] = "0"
    env.pop("CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUNNER", None)
    artifact_root = vm_environment.artifacts_dir(env)
    if args.export_native and artifact_root is None:
        parser.error("--export-native requires an owned artifact directory")

    def inputs():
        return acceptance_source(env), support_inputs(ROOT)

    before = inputs()
    subprocess.run(locked_fetch_args(), cwd=ROOT, env=env, check=True)
    core, revision = bindings.locked_core_source(env, target=TARGET)
    verify_inherited_notices(core)
    prepare_generated(ROOT, env=env)
    native = ffi_product(ROOT)
    built = windows.build_library(native, env, tools, "x64", native_host=host)
    workspace = ("--workspace", "--target", TARGET, "--locked", "--offline")
    subprocess.run(
        ("cargo", "clippy", *workspace, "--all-targets", "--", "-D", "warnings"),
        cwd=ROOT,
        env=env,
        check=True,
    )
    subprocess.run(("cargo", "test", *workspace), cwd=ROOT, env=env, check=True)

    native_root = ROOT / ".native-build"
    with (
        artifacts.build_lock(native_root),
        temporary_workspace(native_root, prefix="polar-acceptance-") as candidate,
    ):
        verified, receipt = windows.verify_artifact(native, "x64", environment=env)
        toolchain = {"backend": "msvc", "host": windows.MSVC_TARGETS[host], "target": TARGET}
        if verified != built or receipt.get("toolchain") != toolchain:
            raise ValueError("Windows x64 library differs from the selected host build")
        library, import_library = stage_verified_library(native, built, candidate, receipt)
        fixture = candidate / "abi.exe"
        c_compiler.compile_c(
            native.ffi / "tests/c/abi.c",
            output=fixture,
            compiler=[tools / "cl.exe"],
            include_dirs=[native.ffi / "include"],
            libraries=[import_library],
            flags=("/MT",),
            style="msvc",
            standard="c17",
            cwd=candidate,
            env=env,
        )
        windows.require_pe_machine(fixture, "x64")
        subprocess.run((fixture,), cwd=candidate, env=env, check=True)
        expected = {file.name: receipt["outputs"][file.name] for file in (library, import_library)}
        if artifacts.hashes((library, import_library), candidate) != expected:
            raise ValueError("Staged Windows files changed during acceptance")
        if before != inputs():
            raise ValueError("Polar sources or tools changed during Windows acceptance")
        if windows.verify_artifact(native, "x64", environment=env) != (built, receipt):
            raise ValueError("The Windows native build changed during acceptance")
        if args.export_native:
            inventory = receipt["outputs"] | {
                "native-build.json": artifacts.file_sha256(built / "native-build.json")
            }
            export_native(built, inventory, artifact_root)
    print(f"Windows x64 Polar Rust and C acceptance passed on {host} with Core {revision}.")


if __name__ == "__main__":
    main()
