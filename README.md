# SoftwareLicensing Polar

A provider for Polar's public customer-portal license API with Rust, Swift and
.NET interfaces. A single Rust implementation uses
[SoftwareLicensing](https://github.com/naviapps/software-licensing) types for activation,
validation, deactivation and failures. SoftwareLicensing owns license state, offline
grace and recovery. The host owns secure storage, commercial policy and the choice
of provider.

## Swift

Use Swift 6.3 or later on macOS 26 or later. Clone this repository, check out the
Polar revision you want, and follow [Development](#development) through
`make prepare-native`. This builds the universal framework for Apple Silicon
and Intel. Find the matching SoftwareLicensing revision in that Polar
checkout's `Package.swift`.

Create a `PolarConsumer` directory beside the Polar checkout and save the
following as `Package.swift`.

```swift
// swift-tools-version: 6.3
import PackageDescription

let package = Package(
  name: "PolarConsumer",
  platforms: [.macOS(.v26)],
  dependencies: [
    .package(name: "software-licensing-polar", path: "../software-licensing-polar"),
    .package(
      url: "https://github.com/naviapps/software-licensing.git",
      revision: "<core-commit-used-by-polar>"),
  ],
  targets: [
    .executableTarget(
      name: "PolarConsumer",
      dependencies: [
        .product(name: "SoftwareLicensingPolar", package: "software-licensing-polar"),
        .product(name: "SoftwareLicensing", package: "software-licensing"),
      ])
  ]
)
```

Save the [standalone Swift consumer](fixtures/consumers/swift/Sources/PolarConsumer/Consumer.swift)
from the selected revision to `Sources/PolarConsumer/Consumer.swift`, then run
`swift run PolarConsumer`. The consumer checks cancellation and storage recovery
using synthetic inputs without contacting Polar.

For Git installation of the previously bundled XCFramework, pin Polar to
[`fbc910a3100afb7963e1eae5f8496879fc653d6f`](https://github.com/naviapps/software-licensing-polar/tree/fbc910a3100afb7963e1eae5f8496879fc653d6f#swift).

In your app, pass the configured `PolarLicenseProvider` to `try LicenseManager(...)`.
Configure a separate secure storage namespace for each environment. Keep the core
bindings and native artifacts at matching revisions. `LicenseError.Code.incompatibleABIVersion`
identifies a native ABI mismatch. `unsupportedVersion` identifies a saved-record
version the core cannot read. Use `LicenseRefreshOutcome` when handling refresh and
release decisions.

## .NET

The `NaviApps.SoftwareLicensing.Polar` package provides a Polar implementation of
`ILicenseProvider` for .NET 10. See the [.NET package guide](bindings/dotnet/README.md)
for installing the matched package pair and connecting it to SoftwareLicensing.

## Rust

Use Rust 1.99 or later. Depend on this Git repository at an exact published
revision. The `software-licensing-polar` crate runs on the host's Tokio runtime.
If your host also depends on SoftwareLicensing, use the revision in the provider's
[Cargo manifest](Cargo.toml) so both use the same Rust types.

```toml
[dependencies]
software-licensing-polar = { git = "https://github.com/naviapps/software-licensing-polar.git", rev = "<published-commit-sha>" }
software-licensing = { git = "https://github.com/naviapps/software-licensing.git", rev = "<core-commit-used-by-polar>" }
tokio = { version = "1", features = ["macros", "rt"] }
```

For a first run, copy the [standalone Rust consumer](fixtures/consumers/rust/src/main.rs)
from the selected revision to `src/main.rs` in a Cargo binary project and run
`cargo run`. Keep the consumer's `Cargo.lock`.

Construct a `PolarLicenseProvider` with a `PolarLicenseConfig` and an explicit
`Environment::Sandbox` or `Environment::Production`. The configuration requires
a device label, a Polar organization UUID and a nonempty allowlist of license
benefit UUIDs from the same environment. The constructor validates configuration
without contacting Polar. Keep sandbox and production license records in separate
storage namespaces.

The async `activate`, `validate` and `deactivate` methods accept and return
SoftwareLicensing's public types. `execute_with_cancellation` takes a typed
`Intent` and returns mutation outcome evidence when cancelled. Dropping the future
stops local work and discards that evidence.

## Protocol and security contract

The client sends `Polar-Version: 2026-10` to exactly one selected HTTPS origin:
`https://api.polar.sh` or `https://sandbox-api.polar.sh`. There is no public arbitrary
endpoint override, bearer token, TLS bypass, redirect following or automatic
transport replay. OS certificate verification and system proxies remain enabled.
Responses, per-request time, the total operation and retry delays are bounded.
A response establishes its API version only with a single matching
`Polar-Version` field. Repeated or comma-combined values leave the version
unconfirmed.

Every accepted activation/validation must match the configured organization and a
nonempty allowlist of license-benefit UUIDs. Organization, benefit and activation
identities are canonical lowercase UUID4s. The returned key, license identifier,
activation identifier and activation foreign key are checked. Configuration
validation rejects duplicate or empty benefit scopes before any HTTP request.
The stored issuer is `polar`; `planIdentifier` is the verified benefit UUID. A
validation response with a mismatched key, organization, benefit or activation is
an unexpected provider response. A saved grant can use the core's existing bounded
grace policy from its last successful validation.
Malformed JSON or duplicate recognized response fields prevent the body from
establishing license or activation evidence. The same field names are reserved
in each license and activation object. Other well-formed fields are ignored.

The explicit nullable `expires_at` field is required. **A null expiry does not mean
Lifetime:** Polar's subscription keys have no expiry while active and become
revoked when the subscription ends. The host must map allowlisted benefit IDs to
its product plans. Successful validation must still say `granted`. Do not infer
subscription billing periods or migration eligibility from key expiry.

Activate, validate and deactivate use the public
`/v1/customer-portal/license-keys/` endpoints. Validation never sets
`increment_usage`. Deactivation requires the saved activation ID; only its proper
204 response confirms success. A 404 is not proof that a previous deactivation
succeeded. A generic 404 can also indicate a removed API version; it must not be
converted into an authoritative revocation of an existing entitlement. A 403 does
not by itself distinguish expiry, revocation and an exhausted activation limit.
Provider bodies, license keys and arbitrary network error messages are never SDK
failure diagnostics. Error bodies can contain submitted secrets.

### Failure and recovery

Cancellation stops local work. The server may still apply a request it received.
Activation and deactivation failures carry `mutationOutcome: notApplied` or
`unknown`. If the server may have accepted a mutation but its reply was lost or
malformed, the provider preserves the unknown outcome and stops that operation.
A connection failure before sending the request yields `notApplied`. A 4xx
response without the matching `Polar-Version` preserves the status
and retry advice but leaves a mutation outcome unknown. A 429 can authorize a
retry of a mutation only when the response carries the matching version.
Validation can retry 429 and 5xx responses within the configured attempt and
deadline bounds. All retries respect `Retry-After`. Known rejections and their
retry advice survive cancellation or a deadline while waiting. Transport
failures are not replayed.

A local clock outside the supported range leaves clock-independent response
evidence intact. Validation with an expiry requires a usable clock. If the
provider cannot convert an absolute `Retry-After` date to a delay, it returns
the HTTP failure without another attempt during that operation.

A host must preserve SoftwareLicensing's pending activation/deactivation records
until an authoritative resolution is available. Preserve the issuing source and
secure-storage namespace of existing records. Customer and subscription
administration belong to the merchant's operator workflow.

## Development

The repository pins Rust in [rust-toolchain.toml](rust-toolchain.toml). Install
the tools from [mise.toml](mise.toml), fetch the locked dependencies, and prepare
the framework on macOS:

```sh
mise trust mise.toml
mise install
mise exec -- rustup target add aarch64-apple-darwin x86_64-apple-darwin
mise exec -- cargo fetch --locked
mise exec -- make prepare-native
mise exec -- make check
```

`make check` runs lint, Clippy, C header verification, Rust and binding tests,
and the standalone Swift consumer. Protocol tests use synthetic inputs and
transport tests use loopback servers. The [SDK checks](.github/workflows/check.yml)
run Swift tests on macOS 26 and 27 and Rust and managed source tests on Windows x64.

`prepare-native` reuses a verified framework and otherwise builds it with pinned
SDK Tooling. `mise exec -- make native` explicitly rebuilds the framework. The
XCFramework and its receipt are local outputs under `Artifacts/`. The native
build uses the pinned `cbindgen` to generate the C header and module map. Run
`mise exec -- make generate-header` to generate both files under `crates/ffi`.
SwiftPM consumers use the copies included in the XCFramework.

### Build the .NET binding from source

After fetching the locked dependencies, build the binding from the repository root:

```sh
mise exec -- python3 -B -m distribution.verify_bindings --build-managed
```

Each build uses the core project resolved by Cargo. To develop against a local
core checkout, set the `SoftwareLicensingProject` environment variable to its
absolute project path. The source build and `make test-managed` both use that
override. For direct .NET commands, pass the same path as
`-p:SoftwareLicensingProject=...`. Platform packaging stages the native assets.

## Distribution checks

[`sdk-tooling.toml`](sdk-tooling.toml) declares the distribution checks. Hosted
macOS checks rebuild the XCFramework and verify it with a SwiftPM consumer.
Hosted packaging uses the accepted Windows DLLs and macOS frameworks for Polar
and its pinned core. Restore the pair tested on both platforms using the
[.NET installation guide](bindings/dotnet/README.md#installation).

On macOS, `mise exec -- make check-distribution` verifies the built framework,
bindings, distribution drivers and Swift/Rust dependency pins. Use `make test-c`
or `make test-dotnet` to focus on one binding against the existing framework.
C uses the compiler's default target. The managed package follows the selected
.NET SDK. On Apple Silicon, set `DOTNET_BIN` to the pinned x64 SDK for Rosetta.
The managed fixture checks callback ownership, cancellation and DTO framing.
Native execution and clean restore check provider preflight, cancellation and
storage recovery with synthetic inputs. Use separate feeds for local and combined
packages.

The Windows x64 distribution check generates the Polar C header and runs the Native
AOT package fixture with JSON reflection disabled. To run it locally, use a clean,
committed checkout at a short path such as `C:\src\polar` on an owned Windows
worker. The driver builds the pinned core in a separate temporary Cargo
workspace. Install the host-native Rust version from
[`rust-toolchain.toml`](rust-toolchain.toml), Visual Studio C++ tools for the x64
target, and the x64 .NET SDK from [`global.json`](global.json).
Set `DOTNET_BIN` to the absolute path of that SDK's executable. This example
uses the default installation path on an x64 host.

```powershell
$env:DOTNET_BIN = 'C:\Program Files\dotnet\dotnet.exe'
mise trust mise.toml
mise install python uv "cargo:cbindgen"
rustup target add x86_64-pc-windows-msvc
mise run sdk-tooling -- python -m distribution.verify_windows --native-aot
```

On ARM64, select `DOTNET_BIN` using the
[Windows on Arm setup](https://github.com/naviapps/sdk-tooling#windows-on-arm)
and omit `--native-aot` to run the standard x64 fixture under emulation.

If Cargo reports that a dependency checkout path is too long, set `CARGO_HOME`
to a short writable path before running the driver. Cargo checks out the pinned
core's macOS framework even on Windows. Use short writable `TEMP` and `TMP`
paths if the long path belongs to the temporary build or independent consumer.

From a clean, committed macOS checkout, run the independent Rust and C checks.
They use the locked core Git checkout from Cargo and verify it in a separate mirror:

```sh
mise exec -- cargo fetch --locked
mise exec -- make test-installed-consumers
```

On Windows, use the pinned Rust toolchain and Visual Studio C++ build tools.
The x64 acceptance driver above fetches the locked core before this check:

```powershell
mise run sdk-tooling -- python -m distribution.verify_bindings --verify-installed-consumers win-x64
```

The direct Rust consumer command also accepts a complete checkout or bundle of the
pinned SoftwareLicensing repository:

```sh
mise run sdk-tooling -- rust-c-consumers --language rust \
  --git-dependency-source naviapps/software-licensing=/absolute/path/to/software-licensing
```

Add `--windows-architecture x64` on Windows. The Rust fixture checks the resolved
dependency identities and verifies that invalid keys and saved activations fail
before network access.

## License

SoftwareLicensing Polar is available under the [MIT License](LICENSE).
[ThirdParty](ThirdParty) contains upstream notices.
