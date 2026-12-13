#!/usr/bin/env python3
"""Verify Polar's immutable SoftwareLicensing dependency pin."""

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CORE_URL = "https://github.com/naviapps/software-licensing.git"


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


if __name__ == "__main__":
    verify_swift_core_pin(os.environ)
