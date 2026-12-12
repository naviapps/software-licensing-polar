#!/usr/bin/env python3
"""Build managed sources and check bindings against existing native artifacts."""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
VENDOR_PACKAGE = "NaviApps.SoftwareLicensing.Polar"
CORE_PACKAGE = "NaviApps.SoftwareLicensing"
LEGACY_CORE_NATIVE_OVERRIDE = "SOFTWARE_LICENSING_NATIVE_LIBRARY"
CORE_URL = "https://github.com/naviapps/software-licensing.git"
MACOS_RUNTIMES = ("osx-arm64", "osx-x64")
MANAGED_TESTS = (
    "bindings/dotnet/tests/SoftwareLicensing.Polar.Tests/SoftwareLicensing.Polar.Tests.csproj"
)


def managed_project(root, package):
    return root / "bindings/dotnet/src" / package / f"{package}.csproj"


def package_files(root, nuget):
    return {
        "LICENSE": root / "LICENSE",
        "README.md": root / "bindings/dotnet/README.md",
        **nuget.retained_notice_files(root / "ThirdParty", "licenses"),
    }


def nuget_fixture_sources(root, load_tools):
    fixtures = load_tools("manifest").read_section(root, "checks")["nuget"]["fixtures"]
    if not isinstance(fixtures, list) or not fixtures:
        raise ValueError("Select at least one NuGet consumer fixture")
    ordinary_file = load_tools("distribution").ordinary_file
    return [ordinary_file(root, fixture).read_text(encoding="utf-8") for fixture in fixtures]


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
    dependency = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["dependencies"][
        "software-licensing"
    ]
    if "path" in dependency:
        candidate = (ROOT / dependency["path"]).resolve()
    else:
        command = [
            "cargo",
            "metadata",
            "--locked",
            "--offline",
            "--format-version",
            "1",
            "--filter-platform",
            target if target is not None else "host-tuple",
        ]
        metadata = json.loads(
            subprocess.check_output(
                command,
                cwd=ROOT,
                env=env,
                text=True,
            )
        )
        matches = [p for p in metadata["packages"] if p["name"] == "software-licensing"]
        if len(matches) != 1:
            raise SystemExit("The resolved software-licensing source is ambiguous")
        candidate = Path(matches[0]["manifest_path"]).resolve().parent
    for directory in (candidate, *candidate.parents):
        if managed_project(directory, CORE_PACKAGE).is_file():
            return directory
    raise SystemExit("Resolved core source has no managed project")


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


def pack_and_consume(
    dotnet,
    core,
    vendor_library,
    core_library,
    rid,
    env,
    output,
    *,
    load_tools,
    native_aot=False,
    reuse_managed_build=False,
):
    """Pack and audit both accepted native libraries."""
    fixtures = nuget_fixture_sources(ROOT, load_tools)
    windows = rid.startswith("win-")
    prefix, suffix = ("", ".dll") if windows else ("lib", ".dylib")
    vendor_name = prefix + "software_licensing_polar" + suffix
    core_name = prefix + "software_licensing" + suffix
    stage_native = load_tools("artifacts").stage_native
    packages = output / "packages"
    pack_project = load_tools("dotnet").pack_project
    nuget = load_tools("nuget")
    built, versions, hashes = [], {}, {}
    with load_tools("workspaces").temporary_workspace(output, prefix="package-runtimes-") as assets:
        stage_native(core_library, assets / "core" / rid / "native" / core_name)
        # Windows acceptance already stages and rechecks the exact Polar DLL.
        staged_vendor = (
            vendor_library
            if windows
            else stage_native(vendor_library, assets / "vendor" / vendor_name)
        )
        projects = (
            (
                CORE_PACKAGE,
                core,
                core_name,
                core_library,
                {"SdkNativeRuntimeAssets": str(assets / "core")},
            ),
            (
                VENDOR_PACKAGE,
                ROOT,
                vendor_name,
                staged_vendor,
                {
                    "SoftwareLicensingProject": str(managed_project(core, CORE_PACKAGE)),
                    "PolarRuntimeIdentifier": rid,
                    "PolarNativeFileName": vendor_name,
                    "PolarNativeLibrary": str(staged_vendor),
                },
            ),
        )
        for name, source_root, _, _, pack_properties in projects:
            project = managed_project(source_root, name)
            version = ET.parse(project).findtext("PropertyGroup/Version")
            if not version:
                raise SystemExit("Managed package projects must declare their versions")
            versions[name] = version
            pack_project(
                dotnet,
                project,
                output=packages,
                env=env,
                cwd=ROOT,
                properties=pack_properties,
                no_build=reuse_managed_build,
            )
            built.append(packages / f"{name}.{version}.nupkg")
        for package, (_, source_root, filename, accepted, _) in zip(built, projects, strict=True):
            retained = package_files(source_root, nuget)
            if source_root != ROOT:
                retained = {name: path for name, path in retained.items() if path.is_file()}
            hashes[package.name] = nuget.audit_package(
                package,
                expected_files=retained,
                runtime_files={f"runtimes/{rid}/native/{filename}": accepted},
                forbidden_nuspec_elements=("repository",),
            )
    properties = {
        "Nullable": "enable",
        "TreatWarningsAsErrors": "true",
        "JsonSerializerIsReflectionEnabledByDefault": "false",
    }
    if native_aot:
        properties.update(DefineConstants="NATIVE_AOT_FIXTURE", ILLinkTreatWarningsAsErrors="true")
    for source in fixtures:
        nuget.run_isolated_consumer(
            dotnet,
            packages=built,
            references={VENDOR_PACKAGE: versions[VENDOR_PACKAGE]},
            source=source,
            work_parent=output,
            env=env,
            runtime=rid,
            properties=properties,
            native_aot=native_aot,
            clear_environment=(LEGACY_CORE_NATIVE_OVERRIDE,),
            exclude_paths=(
                ROOT / "target",
                core / "target",
                vendor_library.parent,
                core_library.parent,
            ),
        )
    return hashes


def managed_tests(dotnet, core, library, core_library, env, *, load_tools, runtime=None):
    core_project = managed_project(core, CORE_PACKAGE)
    # The pinned core still recognizes a legacy runtime override.
    env = {key: value for key, value in env.items() if key.upper() != LEGACY_CORE_NATIVE_OVERRIDE}
    load_tools("dotnet").run_managed(
        dotnet,
        ROOT / MANAGED_TESTS,
        env=env,
        cwd=ROOT,
        properties={
            "SoftwareLicensingProject": str(core_project),
            "SoftwareLicensingNativeLibrary": str(core_library),
            "PolarNativeLibrary": str(library),
        },
        arguments=("--native",),
        verify_style=True,
        runtime=runtime,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--build-managed",
        action="store_true",
        help="Build the managed binding from source and the Cargo-locked core",
    )
    mode.add_argument("--source-only", action="store_true", help="Run the managed source tests")
    mode.add_argument("--c-only", action="store_true")
    mode.add_argument("--dotnet-only", action="store_true")
    mode.add_argument(
        "--verify-native",
        choices=("all", "c"),
        nargs="?",
        const="all",
        help="Verify the built framework before both bindings or only C",
    )
    mode.add_argument("--verify-swift-pin", action="store_true")
    mode.add_argument(
        "--verify-installed-consumers",
        choices=("macos", "win-x64"),
        help="Run independent consumers using the locked core Git delivery",
    )
    args = parser.parse_args()
    if args.build_managed or args.source_only:
        env = dict(os.environ)
        if not any(
            key.casefold() == "softwarelicensingproject" and value for key, value in env.items()
        ):
            core = core_root(env, target=env.get("CARGO_BUILD_TARGET") or None)
            project = managed_project(core, CORE_PACKAGE)
            env = env | {"SoftwareLicensingProject": str(project)}
        command = (
            ("run", "--project", ROOT / MANAGED_TESTS)
            if args.source_only
            else ("build", managed_project(ROOT, VENDOR_PACKAGE))
        )
        # Keep .NET servers from retaining Make's jobserver pipe.
        run(
            "dotnet",
            *command,
            "--disable-build-servers",
            "--configuration",
            "Release",
            cwd=ROOT,
            env=env,
        )
        return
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
    from sdk_tooling.dotnet import subprocess_environment

    env = subprocess_environment()
    env["DOTNET_CLI_UI_LANGUAGE"] = "en"
    library = framework_binary(ROOT, load)
    if not library.is_file():
        raise SystemExit(
            "Parent-built Polar framework is missing; bindings validation does not build native code"
        )
    output = ROOT / "build/bindings"
    output.mkdir(parents=True, exist_ok=True)
    if not args.dotnet_only:
        from sdk_tooling.binding_checks import check_c
        from sdk_tooling.c_headers import prepare_generated
        from sdk_tooling.xcframework import xcframework

        prepare_generated(ROOT, env=env, verify=args.verify_native is not None)
        if args.verify_native:
            verify_framework(xcframework(ROOT), library)
        check_c(
            source=ROOT / "crates/ffi/tests/c/abi.c",
            include_dirs=(ROOT / "crates/ffi/include",),
            library=library,
            work_parent=output,
            argv=[],
        )
    if not args.c_only and args.verify_native != "c":
        from sdk_tooling.check_options import macos_dotnet_rid, select_dotnet_host

        try:
            dotnet, _, _ = select_dotnet_host(env, None)
            rid = macos_dotnet_rid(dotnet, cwd=ROOT, env=env)
        except ValueError as error:
            raise SystemExit(str(error)) from None
        core = core_root(env)
        core_library = framework_binary(core, load)
        if not core_library.is_file():
            raise SystemExit("The resolved core's tracked framework is missing")
        managed_tests(dotnet, core, library, core_library, env, load_tools=load)
        # The macOS fixture already restored and built both projects in Release without a RID.
        packages = pack_and_consume(
            dotnet,
            core,
            library,
            core_library,
            rid,
            env,
            output,
            load_tools=load,
            reuse_managed_build=True,
        )
        file_sha256 = load("artifacts").file_sha256
        (output / "acceptance.json").write_text(
            json.dumps(
                {
                    "runtime": rid,
                    "nativeSha256": file_sha256(library),
                    "coreNativeSha256": file_sha256(core_library),
                    "packages": packages,
                    "coverage": [
                        "managed ownership races",
                        "native configuration and preflight rejection",
                        "clean NuGet consumer with native Polar rejection and core recovery",
                    ],
                    "notRun": ["real License API", "Windows runtime"],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    print(
        "Bindings acceptance passed against unchanged parent-built framework artifacts; no License API requests."
    )


if __name__ == "__main__":
    main()
