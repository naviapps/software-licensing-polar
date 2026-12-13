# SoftwareLicensing Polar

A provider for Polar's public customer-portal license API with Rust and C
interfaces. The Rust implementation uses
[SoftwareLicensing](https://github.com/naviapps/software-licensing) types for activation,
validation, deactivation and failures. SoftwareLicensing owns license state, offline
grace and recovery. The host owns secure storage, commercial policy and the choice
of provider.

Earlier bindings remain available at the pinned revisions for the
[Swift package](https://github.com/naviapps/software-licensing-polar/blob/f45107ecf21f74b775786e1f1f0c2d9c95925ceb/README.md#swift)
and [.NET library](https://github.com/naviapps/software-licensing-polar/blob/d65c91b8fb9bca7acf32ed96f315af097db4e80c/bindings/dotnet/README.md).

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

## C

Use the generated `software_licensing_polar.h` for [ABI 3](crates/ffi/src/lib.rs)
from the same revision as the native library. On macOS, link
`CSoftwareLicensingPolar.framework` from the XCFramework built by
`mise run prepare-native`. On Windows, link the x64 import library and keep the
matching `software_licensing_polar.dll` available at runtime. The
[C fixture](crates/ffi/tests/c/abi.c) demonstrates callback timing, ownership and
cancellation with synthetic inputs.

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

The repository pins Rust in [rust-toolchain.toml](rust-toolchain.toml). Review
[mise.toml](mise.toml) before trusting it. The source task checks formatting,
runs Clippy and tests the workspace with Cargo.

```sh
mise trust mise.toml
cargo fetch --locked
mise run --skip-tools check-source
```

For the full macOS check, install the tools from [mise.toml](mise.toml) and
prepare the framework:

```sh
mise trust mise.toml
mise install
mise exec -- rustup target add aarch64-apple-darwin x86_64-apple-darwin
mise exec -- cargo fetch --locked
mise run check
```

`mise run check` runs the Rust checks and `check-bindings`, which runs lint and a C
fixture against the generated framework. Protocol tests use synthetic inputs and
transport tests use loopback servers. The [SDK checks](.github/workflows/check.yml)
also run Rust tests on Windows x64.

`mise run prepare-native` reuses a verified framework and otherwise builds it with
pinned SDK Tooling. `mise run sdk-tooling -- xcframework` rebuilds the framework.
The XCFramework and its receipt are local outputs under `Artifacts/`. The native
build uses the pinned `cbindgen` to generate the C header and module map, which
the XCFramework includes. Run `mise run sdk-tooling -- c-headers generate` to
generate both files under `crates/ffi`.

## Distribution checks

[`sdk-tooling.toml`](sdk-tooling.toml) declares the hosted distribution checks.
On macOS, run them from a clean, committed checkout. The C fixture links a
verified copy of the framework. The standalone Rust consumer builds from
separate Git mirrors of the exact SDK and SoftwareLicensing revisions.

```sh
mise run check-distribution
```

Run `mise run check-bindings` to prepare the framework, lint the SDK and exercise
ownership and cancellation with the C ABI fixture.

The Windows x64 distribution check runs Rust tests and a C executable against the
verified Polar DLL. It checks the inherited notices against the pinned Core
source. To run it locally, use a clean, committed checkout at a short path such
as `C:\src\polar` on an owned Windows worker. Install the host-native Rust version
from [`rust-toolchain.toml`](rust-toolchain.toml) and the Visual Studio C++ tools
for the x64 target.

```powershell
mise trust mise.toml
mise install python uv "cargo:cbindgen"
rustup target add x86_64-pc-windows-msvc
mise run sdk-tooling -- windows -m distribution.verify_windows
```

Windows ARM64 runs the x64 fixtures under emulation.

If Cargo reports that a dependency checkout path is too long, set `CARGO_HOME`
to a short writable path before running the driver. Use short writable `TEMP` and `TMP`
paths if the long path belongs to the temporary build or independent consumer.

To run just the Rust consumer, use the same locked Git inputs:

```sh
mise run sdk-tooling -- rust-c-consumers --language rust --git-dependencies-from-lock
```

Add `--windows-architecture x64` on Windows. The Rust fixture checks the resolved
dependency identities and verifies that invalid keys and saved activations fail
before network access.

## License

SoftwareLicensing Polar is available under the [MIT License](LICENSE).
[`ThirdParty/`](ThirdParty/) contains Rust text notices, their provenance and the
inherited LicenseKit notice. SDK Tooling reads registry dependency notices from
verified Cargo archives and `COPYRIGHT-library.html` from the pinned compiler.
The macOS framework includes the original notices in
`Resources/ThirdPartyNotices.txt` and the Windows native build includes them in
its `ThirdParty/` directory.
