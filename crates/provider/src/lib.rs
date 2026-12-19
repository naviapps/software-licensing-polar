//! Polar License API provider. HTTP and retry decisions stay in Rust.
//!
//! Construct with [`PolarLicenseProvider::new`], then await
//! [`PolarLicenseProvider::execute`] on the caller's Tokio runtime.
//! Dropping that future stops local work, but cannot undo server-side effects.
mod protocol;
mod transport;

pub use protocol::{API_VERSION, Environment, LicenseScope, PolarLicenseConfig};
pub use software_licensing::ProviderIntent;
pub use transport::PolarLicenseProvider;

#[cfg(test)]
mod protocol_tests;
#[cfg(test)]
mod test_fixtures;
#[cfg(test)]
mod transport_tests;
