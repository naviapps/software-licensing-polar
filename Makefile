SDK_TOOLING ?= mise run sdk-tooling --
.DEFAULT_GOAL := check
.PHONY: check check-source test-managed check-distribution native prepare-native native-verify check-header generate-header lint test test-rust test-distribution-tools test-c test-dotnet test-consumer test-installed-consumers format clean

check: check-source test test-consumer

check-source: lint check-header test-rust test-managed

check-distribution: test-distribution-tools
	$(SDK_TOOLING) python -m distribution.verify_bindings --verify-native
	python3 -B -m distribution.verify_bindings --verify-swift-pin

native:
	$(SDK_TOOLING) xcframework

prepare-native:
	$(SDK_TOOLING) xcframework --ensure

generate-header:
	$(SDK_TOOLING) c-headers generate

lint:
	$(SDK_TOOLING) quality check --dotnet
	cargo clippy --workspace --all-targets --locked --offline -- -D warnings

format:
	$(SDK_TOOLING) quality format --dotnet

test:
	swift test -Xswiftc -warnings-as-errors

test-consumer:
	$(SDK_TOOLING) swift-consumer

test-installed-consumers:
	$(SDK_TOOLING) python -m distribution.verify_bindings --verify-installed-consumers macos

test-rust:
	cargo test --workspace --locked --offline

ifneq ($(filter check-distribution,$(MAKECMDGOALS)),)
# Distribution verifies the same framework and runs both binding fixtures.
native-verify check-header test-c test-dotnet test-managed: check-distribution
else
ifneq ($(filter native-verify,$(MAKECMDGOALS)),)
check-header: native-verify
else
check-header:
	$(SDK_TOOLING) c-headers check
endif

ifneq ($(filter test-c,$(MAKECMDGOALS)),)
native-verify: test-c
else
native-verify:
	$(SDK_TOOLING) xcframework --verify
endif

test-c:
	$(SDK_TOOLING) python -m distribution.verify_bindings $(if $(filter native-verify,$(MAKECMDGOALS)),--verify-native c,--c-only)

test-dotnet:
	$(SDK_TOOLING) python -m distribution.verify_bindings --dotnet-only

ifneq ($(filter test-dotnet,$(MAKECMDGOALS)),)
# The native .NET suite also runs the managed scenarios from the same project.
test-managed: test-dotnet
else
test-managed:
	python3 -B -m distribution.verify_bindings --source-only
endif
endif

test-distribution-tools:
	$(SDK_TOOLING) python -m unittest discover -s distribution/tests -v

clean:
	$(SDK_TOOLING) clean target .build .native-build build fixtures/consumers/swift/.build \
		bindings/dotnet/src/NaviApps.SoftwareLicensing.Polar/bin \
		bindings/dotnet/src/NaviApps.SoftwareLicensing.Polar/obj \
		bindings/dotnet/tests/SoftwareLicensing.Polar.Tests/bin \
		bindings/dotnet/tests/SoftwareLicensing.Polar.Tests/obj
