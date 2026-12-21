# SoftwareLicensing Polar

A Rust client for activating, validating, and deactivating Polar customer license
keys. [SoftwareLicensing](https://github.com/naviapps/software-licensing) manages
the license lifecycle, offline grace, and recovery. The app supplies product
scope, secure storage, scheduling, and UI.

## Install and try the client

Use Rust 1.99 or later. Pin the provider to a full published Git commit and keep
your project's `Cargo.lock`.

```toml
[dependencies]
software-licensing-polar = { git = "https://github.com/naviapps/software-licensing-polar.git", rev = "<published-commit-sha>" }
tokio = { version = "1", features = ["macros", "rt"] }
```

Install [rustup](https://rust-lang.org/tools/install/). On Windows, use the
MSVC toolchain with the Visual Studio C++ Build Tools and Windows SDK.
Follow the [MSVC setup guide](https://rust-lang.github.io/rustup/installation/windows-msvc.html).

Create a directory outside the SDK checkout and any existing Cargo workspace.

```sh
mkdir polar-example
cd polar-example
```

With rustup, save a `rust-toolchain.toml` with the Rust release [pinned by the
selected provider revision](rust-toolchain.toml) before initializing the project.

```toml
[toolchain]
channel = "1.100.1"
profile = "minimal"
```

Put rustup's Cargo bin directory first on your terminal's `PATH`. On macOS and
Linux, set it in your shell.

```sh
export PATH="${CARGO_HOME:-$HOME/.cargo}/bin:$PATH"
```

On Windows, run this in PowerShell.

```powershell
$cargoHome = if ($env:CARGO_HOME) {
    $env:CARGO_HOME
} else {
    Join-Path $env:USERPROFILE '.cargo'
}
$env:Path = "$(Join-Path $cargoHome 'bin');$env:Path"
```

Initialize the project.

```sh
cargo init --bin --edition 2024
```

Add the dependencies above to the existing `[dependencies]` table in
`Cargo.toml`. Copy the
[standalone consumer](fixtures/consumers/rust/src/main.rs) from the selected
provider revision to `src/main.rs` and run `cargo run` from that project. The
example creates a provider, checks typed errors for invalid input, and cancels a
synthetic activation before any HTTP request.

The provider runs on your Tokio runtime. It can be constructed outside the
runtime, and clones share the client and its configuration. The crate re-exports
the shared types used at its API boundary. If the app also depends on the
SoftwareLicensing session or storage crates, match the SoftwareLicensing Git URL
and revision in the provider's [Cargo manifest](Cargo.toml) so the types agree.

## Configure an environment and product scope

Choose `Environment::Sandbox` or `Environment::Production`. Pass a device label,
the Polar organization UUID, and the license-key benefit UUIDs this app accepts.
Use canonical lowercase UUIDv4 values from that environment and a list of 1 to
128 unique benefits. Keep sandbox and production records in separate secure
storage namespaces. Keep merchant API tokens out of client configuration.

```rust
use software_licensing_polar::{
    Environment, Failure, LicenseScope, PolarLicenseConfig, PolarLicenseProvider,
};

fn sandbox_provider() -> Result<PolarLicenseProvider, Failure> {
    PolarLicenseProvider::new(PolarLicenseConfig::new(
        Environment::Sandbox,
        "Example desktop app",
        LicenseScope {
            organization_id: "11111111-1111-4111-8111-111111111111".into(),
            benefit_ids: vec!["22222222-2222-4222-8222-222222222222".into()],
        },
    ))
}
```

Replace the fixture IDs with your scope before handling customer keys.
`PolarLicenseConfig::validated()` checks configuration on its own.
`PolarLicenseProvider::new` also validates it before building the client. Invalid
configuration returns `ErrorCode::InvalidProviderConfiguration`.

Apps that deserialize configuration with Serde must supply `environment`
(`"sandbox"` or `"production"`), `activationInstanceName`, and
`licenseScope` with `organizationId` and `benefitIds`. The optional fields use
the same defaults as the Rust constructor.

| Rust field                  | Serde field               | Default | Limits                                                |
| --------------------------- | ------------------------- | ------- | ----------------------------------------------------- |
| `request_timeout_seconds`   | `requestTimeoutSeconds`   | 30 s    | Positive, up to 300 s and within the operation budget |
| `operation_timeout_seconds` | `operationTimeoutSeconds` | 60 s    | Positive, up to 600 s                                 |
| `maximum_request_attempts`  | `maximumRequestAttempts`  | 3       | 1 to 5, including the first request                   |
| `base_retry_delay`          | `baseRetryDelay`          | 0.2 s   | Positive and at most the maximum delay                |
| `maximum_retry_delay`       | `maximumRetryDelay`       | 30 s    | Positive, up to 300 s                                 |

The request deadline includes reading the response body. The operation deadline
covers all attempts and retry waits.

## Use the provider

- `activate(key).await` can allocate a remote seat and returns an `Activation`
  for secure persistence.
- `validate(activation).await` rechecks a saved activation and returns its
  current `Validation`. It leaves the Polar usage counter unchanged.
- `deactivate(activation).await` releases the saved remote instance and returns
  `Ok(())` on success.
- `execute(intent).await` runs a `ProviderIntent` and returns
  `ProviderReply::Activated`, `Validated`, or `Deactivated`.
- `execute_with_cancellation(intent, cancelled).await` also takes a host
  cancellation future that resolves to `()`.

Pass the saved `Activation` to validation and deactivation. Both require its
license key, Polar activation ID, and an allowlisted benefit. Preserve the issuer
and environment of installed records when changing app configuration. Use the
original issuer for older licenses.

An issued activation stores `source: "polar"` and the verified benefit ID as
`plan_identifier`. Map that ID to your product plan. Polar can return
`expires_at: null` for subscriptions and perpetual purchases, so use the
benefit mapping to identify the plan. Keep validating the grant while it is in
use.

### Connect the SoftwareLicensing session

Use the [SoftwareLicensing session guide](https://github.com/naviapps/software-licensing#drive-the-session)
for restore, scheduling, persistence, and access decisions. When the session
issues `Effect::Provider { id, intent }` for Polar, await
`provider.execute_with_cancellation(intent, cancelled)`. Convert `Err(failure)`
to `ProviderReply::Failed { failure }` and retain the result with
`session.stage_provider_completion(id, reply)`. Then call
`session.complete_provider_effect(id, now, was_cancelled)` with the cancellation
state observed by the host. Process its next effect even if cancellation left a
known activation or release result to save.

For `Effect::Persist { id, record }`, encode the record with `Record::encode`
and save it atomically to secure storage. Acknowledge the same ID with
`session.complete_effect(id, EffectCompletion::Persisted(success), now)`. Report
encoding or storage failures with `success = false`.

For both completions, pass the current Unix time in seconds wrapped in `Some`,
or `None` when the clock is unavailable. Check `has_deferred_completion` and
call `session.resume_completion(now, was_cancelled)` when the clock recovers.
Use the session state for UI.

### Handle failures and recovery

A `Failure` carries an SDK error code, an optional HTTP status, and optional
`retry_after_seconds`. For activation and deactivation it also carries
`mutation_outcome`. Log only the structured diagnostics. Keep license keys,
activation IDs, and provider bodies out of logs and telemetry.

- `MutationOutcome::NotApplied` establishes that the remote operation did not
  apply. Honor any retry delay before another attempt.
- `MutationOutcome::Unknown` requires preserving the pending record. Resolve an
  uncertain activation through authoritative verification. Keep the saved
  instance for deactivation recovery.
- Pass validation failures to the session for revocation or bounded offline
  grace. A mismatched validation identity is an unexpected response.

Cancellation stops local work. A mutation the server received might still apply.
Await the cancellation-aware call to keep its evidence. Dropping the future
discards the result. Retain any completed mutation reply and let the session
process it even if the UI has cancelled.

The client uses a fixed Polar HTTPS origin selected by the environment, with
OS certificates, system proxies, and the crate's `API_VERSION`. Success requires
a single matching response `Polar-Version`. Only a version-confirmed empty
HTTP 204 confirms deactivation. Use the SDK's error classification for 403 and
404 responses. The status alone cannot establish revocation or release.

The provider may retry validation on HTTP 429 and 5xx. Mutations may retry
only on a version-confirmed 429. The provider honors usable `Retry-After`
guidance and ends the call if a delay exceeds its limits. A clock that
cannot resolve an absolute `Retry-After` date ends the call with the
received HTTP failure. A known rejection is retained if cancellation or the
deadline ends its retry wait. Transport failures end the current call.

## Development checks

Use the [pinned Rust toolchain](rust-toolchain.toml) and
[developer tools](mise.toml). From the SDK root, run the Rust formatting,
unused dependency, Clippy, offline test, and GitHub Actions checks.

```sh
mise trust mise.toml
mise install
mise exec -- cargo fetch --locked
mise run check
```

Use `mise run check-source` for the Rust checks alone after fetching the
lockfile dependencies. The quality task installs its pinned lint tools when
needed. Tests use synthetic fixtures or owned loopback servers.
The [source check workflow](.github/workflows/check.yml) covers macOS and
Windows x64 and checks documentation.

For the [distribution plan's](sdk-tooling.toml) independent Rust consumer check,
run these commands from a clean, committed checkout. On Windows, add
`--windows-architecture x64` and install the x64 Rust target and Visual Studio C++
tools.

```sh
mise exec -- cargo fetch --locked
mise run sdk-tooling -- rust-consumers --git-dependencies-from-lock
```

This check builds an independent client from exact Git mirrors of the provider
and SoftwareLicensing.
The initial `cargo fetch --locked` makes the producer's Git dependencies
available locally. The client uses a fresh Cargo home and needs access to
crates.io for registry dependencies.

## License

SoftwareLicensing Polar uses the [MIT License](LICENSE).
