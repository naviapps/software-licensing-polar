SDK_TOOLING ?= mise run sdk-tooling --
.DEFAULT_GOAL := check
.PHONY: check check-source check-distribution check-core-pin native prepare-native native-verify check-header generate-header lint test test-rust test-distribution-tools test-c test-consumer test-installed-consumers format clean

check: check-source test test-consumer

check-source: lint check-header test-rust

check-distribution: test-distribution-tools check-core-pin test-installed-consumers

check-core-pin:
	python3 -B -m distribution.core_pin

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

test:
	swift test -Xswiftc -warnings-as-errors

test-consumer:
	$(SDK_TOOLING) swift-consumer

test-installed-consumers:
	$(SDK_TOOLING) rust-c-consumers --git-dependencies-from-lock

test-rust:
	cargo test --workspace --locked --offline

check-header:
	$(SDK_TOOLING) c-headers check

native-verify:
	$(SDK_TOOLING) xcframework --verify

test-c: native-verify
	$(SDK_TOOLING) check-binding c

test-distribution-tools:
	$(SDK_TOOLING) python -m unittest discover -s distribution/tests -v

clean:
	$(SDK_TOOLING) clean target .build .native-build build fixtures/consumers/swift/.build
