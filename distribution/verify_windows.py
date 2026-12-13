#!/usr/bin/env python3
"""Build and exercise the native Windows x64 Polar SDK on an owned worker."""

import argparse
import tomllib
from pathlib import Path

from sdk_tooling import vm_environment
from sdk_tooling.cargo import locked_git_checkouts
from sdk_tooling.manifest import read_section
from sdk_tooling.windows_delivery import TARGET, accept_x64

ROOT = Path(__file__).resolve().parents[1]


def verify_inherited_notices(core):
    directory = core / "ThirdParty/LicenseKit"
    if not (directory / "LICENSE").is_file() or not (directory / "LICENSE").stat().st_size:
        raise ValueError("Pinned SoftwareLicensing LicenseKit notice is missing")
    for path in directory.rglob("*"):
        if path.is_file():
            inherited = ROOT / "ThirdParty" / path.relative_to(core / "ThirdParty")
            if not inherited.is_file() or inherited.read_bytes() != path.read_bytes():
                raise ValueError("Polar inherited LicenseKit notice differs from SoftwareLicensing")


def configure_environment(environment):
    env = dict(environment)
    env.pop("CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUNNER", None)
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--export-native", action="store_true", help="Export the accepted Windows x64 build"
    )
    args = parser.parse_args(argv)
    if args.export_native and vm_environment.artifacts_dir() is None:
        parser.error("--export-native requires an owned artifact directory")

    def validate_dependencies(env):
        manifest = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))
        pin = manifest["workspace"]["dependencies"]["software-licensing"]
        sources = locked_git_checkouts(
            ROOT,
            {"software-licensing": pin},
            target=TARGET,
            environment=env,
        )
        verify_inherited_notices(sources[pin["git"]])
        print(f"Inherited LicenseKit notices match the locked Core {pin['rev']}.")

    fixture = read_section(ROOT, "checks")["rust_c"]["c"]["c_fixture"]
    host = accept_x64(
        ROOT,
        c_fixture=fixture,
        c_flags=("/MT",),
        configure_environment=configure_environment,
        validate_dependencies=validate_dependencies,
        receipt_name="polar-windows.json" if args.export_native else None,
    )
    print(f"Windows x64 Polar Rust and C acceptance passed on {host}.")


if __name__ == "__main__":
    main()
