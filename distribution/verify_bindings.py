#!/usr/bin/env python3
"""Verify the Polar C, Swift and standalone Rust consumers."""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CORE_URL = "https://github.com/naviapps/software-licensing.git"


def run(*args, env, cwd=ROOT):
    subprocess.run([str(a) for a in args], cwd=cwd, env=env, check=True)


def locked_core_revision():
    dependency = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["dependencies"][
        "software-licensing"
    ]
    revision = dependency.get("rev", "")
    packages = tomllib.loads((ROOT / "Cargo.lock").read_text())["package"]
    sources = [p.get("source") for p in packages if p["name"] == "software-licensing"]
    if (
        dependency.get("git") != CORE_URL
        or not re.fullmatch(r"[a-f0-9]{40}", revision)
        or sources != [f"git+{CORE_URL}?rev={revision}#{revision}"]
    ):
        raise ValueError("Polar requires one immutable SoftwareLicensing dependency in Cargo")
    return revision


def verify_swift_core_pin(env):
    revision = locked_core_revision()
    env = {key: value for key, value in env.items() if key != "SOFTWARE_LICENSING_PACKAGE_PATH"}
    for package in (ROOT, ROOT / "fixtures/consumers/swift"):
        with TemporaryDirectory(prefix="polar-swift-pin-") as scratch:
            manifest = json.loads(
                subprocess.check_output(
                    ["swift", "package", "--scratch-path", scratch, "dump-package"],
                    cwd=package,
                    env=env,
                    text=True,
                )
            )
        sources = [
            source
            for dependency in manifest["dependencies"]
            for source in dependency.get("sourceControl", [])
            if source["identity"] == "software-licensing"
        ]
        if (
            len(sources) != 1
            or sources[0]["location"].get("remote") != [{"urlString": CORE_URL}]
            or sources[0]["requirement"] != {"revision": [revision]}
        ):
            raise ValueError(f"{package / 'Package.swift'} must use the Cargo-locked core revision")


def core_root(env, *, target=None):
    metadata = json.loads(
        subprocess.check_output(
            [
                "cargo",
                "metadata",
                "--locked",
                "--offline",
                "--format-version",
                "1",
                "--filter-platform",
                target if target is not None else "host-tuple",
            ],
            cwd=ROOT,
            env=env,
            text=True,
        )
    )
    manifests = [
        Path(package["manifest_path"]).resolve()
        for package in metadata["packages"]
        if package["name"] == "software-licensing"
    ]
    if len(manifests) != 1:
        raise ValueError("The resolved software-licensing source is ambiguous")
    for directory in manifests[0].parents:
        files = (directory / "Cargo.lock", directory / "sdk-tooling.toml")
        if all(file.is_file() and not file.is_symlink() for file in files):
            return directory
    raise ValueError("Resolved SoftwareLicensing source has no SDK workspace")


def locked_core_source(env, *, target=None):
    revision = locked_core_revision()
    source = core_root(env, target=target)
    if (
        subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=source,
            env=dict(env, GIT_NO_REPLACE_OBJECTS="1"),
            text=True,
        ).strip()
        != revision
    ):
        raise ValueError("Resolved SoftwareLicensing checkout differs from the pinned revision")
    return source, revision


def verify_installed_consumers(env, *, windows_x64=False):
    from sdk_tooling.adapters import tooling_command
    from sdk_tooling.vm_environment import source_manifest
    from sdk_tooling.windows_delivery import TARGET

    options = ["--language", "rust", "--windows-architecture", "x64"] if windows_x64 else []
    if source_manifest(env) is None:
        # Tooling checks the delivered commit in a fresh, isolated Git mirror.
        source, _ = locked_core_source(env, target=TARGET if windows_x64 else None)
        options.extend(("--git-dependency-source", f"{CORE_URL}={source}"))
    run(*tooling_command("rust-c-consumers", *options, root=ROOT), cwd=ROOT, env=env)


def framework_binary(root, load_tools):
    root = root.resolve(strict=True)
    settings = load_tools("manifest").read_section(root, "checks")["rust_c"]["c"]
    sdk_relative_path = load_tools("native_plan").sdk_relative_path
    relative = Path(sdk_relative_path(root, settings["framework"], "C framework"))
    if relative.suffix != ".framework":
        raise ValueError("Select a C framework bundle in the SDK checks")
    return root / sdk_relative_path(
        root, (relative / relative.stem).as_posix(), "C framework binary"
    )


def verify_framework(native, library):
    declaration = (
        native.artifact / "macos-arm64_x86_64" / f"{native.module}.framework" / native.module
    )
    if declaration != library:
        raise ValueError("Declared C framework differs from the verified native artifact")
    native.verify()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--verify-native", action="store_true", help="Verify and exercise the macOS C framework"
    )
    mode.add_argument("--verify-swift-pin", action="store_true")
    mode.add_argument(
        "--verify-installed-consumers",
        choices=("macos", "win-x64"),
        help="Run independent consumers using the locked core Git delivery",
    )
    args = parser.parse_args()
    if args.verify_swift_pin:
        verify_swift_core_pin(os.environ)
        return
    if args.verify_installed_consumers:
        verify_installed_consumers(
            os.environ, windows_x64=args.verify_installed_consumers == "win-x64"
        )
        return
    if sys.platform != "darwin":
        raise SystemExit("Run the Windows distribution fixture on an existing worker for x64")

    from sdk_tooling.adapters import load
    from sdk_tooling.binding_checks import check_c
    from sdk_tooling.xcframework import xcframework

    library = framework_binary(ROOT, load)
    verify_framework(xcframework(ROOT), library)
    output = ROOT / "build/bindings"
    output.mkdir(parents=True, exist_ok=True)
    check_c(
        source=ROOT / "crates/ffi/tests/c/abi.c",
        include_dirs=(ROOT / "crates/ffi/include",),
        library=library,
        work_parent=output,
        argv=[],
    )
    print("Polar C ABI acceptance passed against the verified macOS framework.")


if __name__ == "__main__":
    main()
