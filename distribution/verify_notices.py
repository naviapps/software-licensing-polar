#!/usr/bin/env python3
"""Verify the inherited LicenseKit notice against the pinned SoftwareLicensing source."""

import tomllib
from pathlib import Path

from sdk_tooling.cargo import locked_git_checkouts


def verify_inherited_notices(root, core):
    directory = core / "ThirdParty/LicenseKit"
    if not (directory / "LICENSE").is_file() or not (directory / "LICENSE").stat().st_size:
        raise ValueError("Pinned SoftwareLicensing LicenseKit notice is missing")
    for path in directory.rglob("*"):
        if path.is_file():
            inherited = root / "ThirdParty" / path.relative_to(core / "ThirdParty")
            if not inherited.is_file() or inherited.read_bytes() != path.read_bytes():
                raise ValueError("Polar inherited LicenseKit notice differs from SoftwareLicensing")


def main():
    root = Path(__file__).resolve().parents[1]
    manifest = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))
    pin = manifest["workspace"]["dependencies"]["software-licensing"]
    sources = locked_git_checkouts(root, {"software-licensing": pin}, target="host-tuple")
    verify_inherited_notices(root, sources[pin["git"]])
    print(f"Inherited LicenseKit notices match the locked Core {pin['rev']}.")


if __name__ == "__main__":
    main()
