#!/usr/bin/env python3
"""Build and accept the Windows x64 Polar and pinned core SDKs."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tomllib
from pathlib import Path

from sdk_tooling.adapters import load, pinned_tooling, support_inputs
from sdk_tooling.artifacts import file_sha256 as digest
from sdk_tooling.c_headers import prepare_generated
from sdk_tooling.manifest import LEGACY_MANIFESTS, MANIFEST
from sdk_tooling.native_plan import ffi_product
from sdk_tooling.windows_delivery import (
    RID,
    TARGET,
    X64Acceptance,
    locked_fetch_args,
    publish_versioned_x64,
    stage_verified_library,
)
from sdk_tooling.workspaces import temporary_workspace

from distribution import verify_bindings as bindings

ROOT = Path(__file__).resolve().parents[1]
RECEIPT = "software-licensing-polar-windows.json"
CORE_WINDOWS_BUILD = Path("dependencies/software-licensing")


def acceptance_source(env):
    return load("windows_delivery").acceptance_source(ROOT, match_actions=True, environment=env)


def stage_core(env, destination, *, include_macos=False):
    resolved, revision = bindings.locked_core_source(env, target=None if include_macos else TARGET)
    git_env = dict(env, GIT_NO_REPLACE_OBJECTS="1")
    # Build the core's own locked workspace without writing to Cargo's dependency checkout.
    paths = []
    if not include_macos:
        manifests = subprocess.check_output(
            ["git", "ls-tree", "--name-only", revision, "--", MANIFEST, LEGACY_MANIFESTS["native"]],
            cwd=resolved,
            env=git_env,
            text=True,
        ).splitlines()
        if len(manifests) != 1:
            raise ValueError("Pinned SoftwareLicensing revision must have one native manifest")
        paths = [
            "Cargo.toml",
            "Cargo.lock",
            "rust-toolchain.toml",
            "crates",
            "LICENSE",
            "mise.toml",
            manifests[0],
            "ThirdParty",
            "bindings/dotnet",
            "README.md",
            ".editorconfig",
            ".gitattributes",
        ]
    command = ["git", "archive", revision, *paths]
    with subprocess.Popen(command, cwd=resolved, env=git_env, stdout=subprocess.PIPE) as git:
        with tarfile.open(fileobj=git.stdout, mode="r|") as source:
            source.extractall(destination, filter="data")
        # Drain the tar padding before checking the archive command's result.
        git.communicate()
        if git.returncode:
            raise subprocess.CalledProcessError(git.returncode, command)
    return revision


def export_native(artifact_root, native_products, native_evidence, artifacts):
    artifact_root.mkdir(parents=True, exist_ok=True)
    destination = artifact_root / "sdk-windows"
    if destination.exists() or destination.is_symlink():
        raise ValueError("Polar Windows export requires a new artifact directory")
    with temporary_workspace(artifact_root, prefix="polar-native-") as work:
        staged = work / destination.name
        for name, product in native_products.items():
            output = product.root / ".native-build"
            built = output / "windows" / RID
            selected = staged if name == "vendor" else staged / CORE_WINDOWS_BUILD
            receipt_digest = native_evidence[name][1]["receiptSha256"]
            selected.mkdir(parents=True, exist_ok=True)
            with artifacts.build_lock(output):
                receipt = (built / "native-build.json").read_bytes()
                if hashlib.sha256(receipt).hexdigest() != receipt_digest:
                    raise ValueError("Polar Windows native receipt changed after acceptance")
                inventory = json.loads(receipt.decode("utf-8"))["outputs"]
                runtime = selected / RID
                shutil.copytree(built, runtime, symlinks=True)
                actual = artifacts.hashes(artifacts.files(runtime), runtime)
                if actual != inventory | {"native-build.json": receipt_digest}:
                    raise ValueError("Exported Polar Windows files differ from the accepted build")
        staged.rename(destination)


def verify_notices(cargo, native, env):
    notices = cargo.CargoDependencies(native.root, [native.package], [TARGET], env)
    for directory, record in notices.registry_notices().items():
        for relative, data in record["files"].items():
            committed = native.root / "ThirdParty" / directory / relative
            if committed.is_symlink() or not committed.is_file() or committed.read_bytes() != data:
                raise ValueError(
                    f"Missing or changed Windows x64 registry notice: {directory}/{relative}"
                )


def verify_inherited_notices(core):
    directory = core / "ThirdParty/LicenseKit"
    if not (directory / "LICENSE").is_file() or not (directory / "LICENSE").stat().st_size:
        raise ValueError("Pinned SoftwareLicensing LicenseKit notice is missing")
    for path in directory.rglob("*"):
        if path.is_file():
            inherited = ROOT / "ThirdParty" / path.relative_to(core / "ThirdParty")
            if not inherited.is_file() or inherited.read_bytes() != path.read_bytes():
                raise ValueError("Polar inherited LicenseKit notice differs from SoftwareLicensing")


def source_inputs(native, artifacts):
    inputs = native.build_sources()
    provider = [
        native.root / name
        for name in inputs
        if name == "crates/provider" or name.startswith("crates/provider/")
    ]
    # macOS packaging checks this input inventory without a Windows compiler
    # environment, so it also needs the build's root Cargo configuration here.
    configuration = [
        path
        for name in ("config", "config.toml")
        if (path := native.root / ".cargo" / name).is_file() or path.is_symlink()
    ]
    if any(path.is_symlink() or path.is_junction() for path in [*provider, *configuration]):
        raise ValueError("Workspace Rust inputs must be ordinary files")
    return inputs | artifacts.hashes(configuration, native.root)


def stage_library(native, *, windows, artifacts, cargo, env, tools, output, host):
    def inputs():
        return source_inputs(native, artifacts)

    built = windows.build_library(native, env, tools, "x64", native_host=host, source_inputs=inputs)
    with artifacts.build_lock(native.root / ".native-build"):
        verified, receipt = windows.verify_artifact(
            native, "x64", source_inputs=inputs, environment=env
        )
        if verified != built or receipt.get("toolchain") != {
            "backend": "msvc",
            "host": windows.MSVC_TARGETS[host],
            "target": TARGET,
        }:
            raise ValueError("Windows x64 artifact differs from the selected native host build")
        verify_notices(cargo, native, env)
        library, library_import = stage_verified_library(native, built, output, receipt, artifacts)
        native_receipt = digest(built / "native-build.json")
    exports = windows.verify_library(
        library, native.headers, native.symbol_prefix, tools, env, "x64"
    )
    if sorted(exports) != receipt["exports"]:
        raise ValueError("Staged Windows x64 exports differ from the native build receipt")
    return (
        library,
        library_import,
        {
            "exports": sorted(exports),
            "sha256": receipt["outputs"][library.name],
            "receiptSha256": native_receipt,
        },
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("x64",), default="x64")
    parser.add_argument(
        "--native-aot", action="store_true", help="Publish and run the Native AOT consumer"
    )
    parser.add_argument(
        "--export-native", action="store_true", help="Export both accepted Windows native builds"
    )
    args = parser.parse_args(argv)
    source = acceptance_source(os.environ)
    tool_inputs = support_inputs(ROOT)
    windows = load("windows")
    artifacts = load("artifacts")
    acceptance = X64Acceptance(ROOT)
    host, env, tools, dotnet = acceptance.host, acceptance.env, acceptance.tools, acceptance.dotnet
    compiler_host = acceptance.toolchain["host"]
    # Run the x64 Rust fixtures directly on the worker, including on ARM64.
    env.pop("CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUNNER", None)
    env["DOTNET_GENERATE_ASPNET_CERTIFICATE"] = "false"
    artifact_root = load("vm_environment").artifacts_dir(env)
    if args.export_native and artifact_root is None:
        parser.error("--export-native requires an owned artifact directory")
    compiler = subprocess.check_output(
        ["rustc", "--version", "--verbose"], cwd=ROOT, env=env, text=True
    )
    pinned_rust = tomllib.loads((ROOT / "rust-toolchain.toml").read_text())["toolchain"]["channel"]
    if (
        not compiler.startswith(f"rustc {pinned_rust} ")
        or f"host: {compiler_host}" not in compiler.splitlines()
    ):
        raise ValueError(f"Use the pinned {compiler_host} Rust toolchain")
    windows.require_rust_target_stdlib(
        subprocess.check_output(
            ["rustc", "--print", "target-libdir", "--target", TARGET], cwd=ROOT, env=env, text=True
        ).strip(),
        TARGET,
    )

    output = ROOT / ".native-build"
    output.mkdir(exist_ok=True)
    # The core builds a second Cargo workspace, which needs a short parent path.
    with temporary_workspace(None, prefix="polar-") as candidate:
        core = candidate / "core"
        bindings.run(*locked_fetch_args(), cwd=ROOT, env=env)
        revision = stage_core(env, core)
        bindings.run(*locked_fetch_args(), cwd=core, env=env)
        verify_inherited_notices(core)
        remaps = [
            (ROOT, "/software-licensing-polar"),
            (core, "/software-licensing"),
            (Path.home(), "/developer"),
        ]
        if env.get("CARGO_HOME"):
            remaps.append((env["CARGO_HOME"], "/cargo"))
        env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
            [
                env["CARGO_ENCODED_RUSTFLAGS"],
                *[f"--remap-path-prefix={path}={alias}" for path, alias in remaps],
            ]
        )
        prepare_generated(ROOT, env=env)
        core_tooling = pinned_tooling(core, candidate / "core-tooling")
        core_tooling("c_headers").prepare_generated(core, env=env)
        core_native = core_tooling("native_plan").ffi_product(core)
        vendor_native = ffi_product(ROOT, factory=load("ffi").FfiProduct)
        accepted = {}
        native_output = candidate / "dlls"
        native_products = {"core": core_native, "vendor": vendor_native}
        for name, native in native_products.items():
            producer = core_tooling if name == "core" else load
            # Keep test output separate from the source-bound native build stages.
            test_env = dict(env, CARGO_TARGET_DIR=str(candidate / (name + "-test")))
            commands = ("--workspace", "--target", TARGET, "--locked", "--offline")
            bindings.run(
                "cargo",
                "clippy",
                "--all-targets",
                *commands,
                "--",
                "-D",
                "warnings",
                cwd=native.root,
                env=test_env,
            )
            bindings.run("cargo", "test", *commands, cwd=native.root, env=test_env)
            library, import_library, evidence = stage_library(
                native,
                windows=producer("windows"),
                artifacts=producer("artifacts"),
                cargo=producer("cargo"),
                env=env,
                tools=tools,
                output=native_output,
                host=host,
            )
            executable = native_output / (name + "-abi.exe")
            load("c_compiler").compile_c(
                native.ffi / "tests/c/abi.c",
                output=executable,
                compiler=[tools / "cl.exe"],
                env=env,
                cwd=native.root,
                style="msvc",
                standard="c17",
                include_dirs=[native.ffi / "include"],
                libraries=[import_library],
            )
            # Verify the x64 executable before running the C fixture against the staged DLL.
            windows.require_pe_machine(executable, "x64")
            bindings.run(executable, cwd=native_output, env=env)
            accepted[name] = (library, evidence)

        core_library, core_evidence = accepted["core"]
        vendor_library, vendor_evidence = accepted["vendor"]
        if any(name.startswith(vendor_native.symbol_prefix) for name in core_evidence["exports"]):
            raise ValueError("Core DLL exposes Polar provider operations")
        bindings.managed_tests(
            dotnet,
            core,
            vendor_library,
            core_library,
            env,
            load_tools=load,
            runtime=RID,
        )
        packages = bindings.pack_and_consume(
            dotnet,
            core,
            vendor_library,
            core_library,
            RID,
            env,
            candidate,
            load_tools=load,
            native_aot=args.native_aot,
        )
        if source != acceptance_source(os.environ):
            raise ValueError("Windows x64 acceptance source changed")
        if tool_inputs != support_inputs(ROOT):
            raise ValueError("Windows x64 acceptance tooling changed")
        if any(digest(library) != evidence["sha256"] for library, evidence in accepted.values()):
            raise ValueError("Accepted Windows x64 DLL changed during package validation")
        not_run = ["real License API", "host app integration"]
        if host == "arm64":
            not_run.append("physical Windows x64 host")
        receipt = {
            "source": source[0],
            "workspaceFingerprint": source[1],
            "coreRevision": revision,
            "toolInputs": tool_inputs,
            "dotnetVersion": acceptance.dotnet_version,
            "compiler": compiler.splitlines()[0],
            "target": TARGET,
            "runtime": RID,
            "execution": "x64-emulated-on-arm64" if host == "arm64" else "x64-native",
            "toolchain": acceptance.toolchain,
            "native": {"core": core_evidence, "vendor": vendor_evidence},
            "packages": packages,
            "coverage": [
                "Rust workspace tests",
                "C ownership for both DLLs",
                "managed callback and cancellation",
                "independent NuGet lifecycle",
            ],
            "notRun": not_run,
        }
        if args.native_aot:
            receipt["nativeAotFixtureExecuted"] = True
        if args.export_native:
            export_native(artifact_root, native_products, accepted, artifacts)
        else:
            publish_versioned_x64(
                candidate / "packages",
                receipt,
                version=vendor_native.version,
                receipt_name=RECEIPT,
                output_dir=output,
                artifact_root=artifact_root,
                tooling=artifacts,
            )
    print(f"Windows x64 Polar and SoftwareLicensing acceptance passed on Windows {host}.")


if __name__ == "__main__":
    main()
