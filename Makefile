SDK_TOOLING ?= mise run sdk-tooling --
.DEFAULT_GOAL := check
.PHONY: check check-source check-distribution native prepare-native native-verify check-header generate-header lint test-rust test-distribution-tools test-c test-installed-consumers format clean

check: check-source

check-source: lint test-rust test-c

check-distribution: test-distribution-tools test-installed-consumers

native:
	$(SDK_TOOLING) xcframework

prepare-native:
	$(SDK_TOOLING) xcframework --ensure

generate-header:
	$(SDK_TOOLING) c-headers generate

lint:
	$(SDK_TOOLING) quality check
	cargo clippy --workspace --all-targets --locked --offline -- -D warnings

format:
	$(SDK_TOOLING) quality format

test-installed-consumers: prepare-native
	$(SDK_TOOLING) rust-c-consumers --git-dependencies-from-lock

test-rust:
	cargo test --workspace --locked --offline

check-header:
	$(SDK_TOOLING) c-headers check

native-verify:
	$(SDK_TOOLING) xcframework --verify

test-c: prepare-native
	$(SDK_TOOLING) check-binding c

test-distribution-tools:
	$(SDK_TOOLING) python -m unittest discover -s distribution/tests -v

clean:
	$(SDK_TOOLING) clean target .native-build build Artifacts
