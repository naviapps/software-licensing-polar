import Foundation
import SoftwareLicensing
import Testing

@testable import SoftwareLicensingPolar

@Suite(.serialized)
struct ProviderTests {
  private let organizationID = "11111111-1111-4111-8111-111111111111"
  private let benefitID = "22222222-2222-4222-8222-222222222222"

  private var scope: PolarLicenseProvider.LicenseScope {
    .init(organizationID: organizationID, benefitIDs: [benefitID])
  }

  private func makeProvider() throws -> PolarLicenseProvider {
    try PolarLicenseProvider(
      configuration: .init(
        activationInstanceName: "Fixture", licenseScope: scope, environment: .sandbox))
  }

  @Test func testNativeInvalidScopeReturnsTypedConfigurationError() {
    let error = #expect(throws: LicenseError.self) {
      try PolarLicenseProvider(
        configuration: .init(
          activationInstanceName: "Fixture",
          licenseScope: .init(organizationID: organizationID, benefitIDs: []), environment: .sandbox
        ))
    }
    #expect(error?.code == .invalidProviderConfiguration)
  }

  @Test(arguments: [PolarLicenseProvider.Environment.production, .sandbox])
  func testBothExplicitEnvironmentsConstructWithoutRequests(
    _ environment: PolarLicenseProvider.Environment
  ) throws {
    _ = try PolarLicenseProvider(
      configuration: .init(
        activationInstanceName: "Fixture", licenseScope: scope, environment: environment))
  }

  @Test func testConfigurationEncodesPolarScopeAndExplicitEnvironment() throws {
    let configuration = PolarLicenseProvider.Configuration(
      activationInstanceName: "Fixture", licenseScope: scope, environment: .sandbox)
    let encoded = try JSONEncoder().encode(configuration)
    let object = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
    let licenseScope = try #require(object["licenseScope"] as? [String: Any])
    #expect(object["environment"] as? String == "sandbox")
    #expect(licenseScope["organizationId"] as? String == organizationID)
    #expect(licenseScope["benefitIds"] as? [String] == [benefitID])
    #expect(licenseScope["productId"] == nil)
    for key in [
      "maximumRequestAttempts", "baseRetryDelay", "maximumRetryDelay",
      "requestTimeoutSeconds", "operationTimeoutSeconds",
    ] {
      #expect(object[key] == nil, "Rust supplies the default for \(key)")
    }
    #expect(
      try JSONDecoder().decode(PolarLicenseProvider.Configuration.self, from: encoded)
        == configuration)
  }

  @Test func testExplicitRetryAndTimeoutOverridesRoundTrip() throws {
    let configuration = PolarLicenseProvider.Configuration(
      activationInstanceName: "Fixture", licenseScope: scope, environment: .sandbox,
      maximumRequestAttempts: 2, baseRetryDelay: 0.5, maximumRetryDelay: 20,
      requestTimeoutSeconds: 45, operationTimeoutSeconds: 90)
    let encoded = try JSONEncoder().encode(configuration)
    let object = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
    #expect(object["maximumRequestAttempts"] as? Int == 2)
    #expect(object["baseRetryDelay"] as? Double == 0.5)
    #expect(object["maximumRetryDelay"] as? Double == 20)
    #expect(object["requestTimeoutSeconds"] as? Double == 45)
    #expect(object["operationTimeoutSeconds"] as? Double == 90)
    #expect(
      try JSONDecoder().decode(PolarLicenseProvider.Configuration.self, from: encoded)
        == configuration)
    _ = try PolarLicenseProvider(configuration: configuration)
  }

  @Test func testValidationProjectsTypedForeignProviderRejection() async throws {
    let provider = try makeProvider()
    let activation = try #require(
      LicenseActivation(
        source: LicenseSource(identifier: "fixture-provider")!,
        planIdentifier: benefitID, activatedAt: Date(timeIntervalSince1970: 1000),
        licenseKey: "fixture-key", activationIdentifier: "33333333-3333-4333-8333-333333333333"))
    let error = await #expect(throws: LicenseError.self) {
      try await provider.validate(activation)
    }
    #expect(error?.code == .invalidLicense)
    #expect(error?.mutationOutcome == nil)
  }

  @Test func testInvalidLocalActivationEncodingReportsNotApplied() async throws {
    let provider = try makeProvider()
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .custom { _ in Date(timeIntervalSince1970: .nan) }
    let activation = try decoder.decode(
      LicenseActivation.self,
      from: Data(#"{"source":"fixture-provider","planIdentifier":"fixture","activatedAt":0}"#.utf8))
    let failure = LicenseError(.invalidData, mutationOutcome: .notApplied)

    await #expect(throws: failure) { try await provider.validate(activation) }
    await #expect(throws: failure) { try await provider.deactivate(activation) }
  }

  @Test(arguments: [-1, Int.max])
  func testAttemptCountsOutsideNativeUInt32ReturnConfigurationError(_ attempts: Int) {
    let error = #expect(throws: LicenseError.self) {
      try PolarLicenseProvider(
        configuration: .init(
          activationInstanceName: "Fixture", licenseScope: scope, environment: .sandbox,
          maximumRequestAttempts: attempts))
    }
    #expect(error?.code == .invalidProviderConfiguration)
  }

  @Test func testNonfiniteConfigurationIsRejectedWithoutNetwork() {
    let error = #expect(throws: LicenseError.self) {
      try PolarLicenseProvider(
        configuration: .init(
          activationInstanceName: "Fixture", licenseScope: scope, environment: .sandbox,
          operationTimeoutSeconds: .infinity))
    }
    #expect(error?.code == .invalidProviderConfiguration)
  }

  @Test func testAutomaticActivationIsRejectedByTheLicenseAPIProvider() async throws {
    let provider = try makeProvider()
    let error = await #expect(throws: LicenseError.self) {
      try await provider.activate(.automatic)
    }
    #expect(error?.code == .invalidLicenseKey)
  }

  @Test func testPrecancelledTaskReportsTypedNotAppliedWithoutStartingARequest() async throws {
    let provider = try makeProvider()
    let operation = Task {
      withUnsafeCurrentTask { $0?.cancel() }
      return try await provider.activate(.licenseKey("must-not-be-sent"))
    }
    await #expect(throws: LicenseError(.cancelled, mutationOutcome: .notApplied)) {
      try await operation.value
    }
  }

  @Test func testCancellationBeforePreparationReportsTypedNotApplied() async {
    let call = NativeCall()
    call.cancel()
    await #expect(throws: LicenseError(.cancelled, mutationOutcome: .notApplied)) {
      let _: NativeCall.Reply = try await withCheckedThrowingContinuation { continuation in
        let prepared = call.prepare(continuation)
        #expect(!prepared)
        if prepared { call.complete(.failure(LicenseError(.unexpectedProviderResponse))) }
      }
    }
  }

  @Test func testNativeFailureMetadataSurvivesHostCancellation() async {
    for (code, outcome) in [
      (LicenseError.Code.cancelled, LicenseMutationOutcome.notApplied),
      (.cancelled, .unknown), (.rateLimited, .notApplied),
    ] {
      let data = Data(
        """
        {"code":"\(code.rawValue)","statusCode":429,"retryAfterSeconds":18446744073709551615,"mutationOutcome":"\(outcome.rawValue)"}
        """.utf8)
      let call = NativeCall()
      await #expect(
        throws: LicenseError(
          code, statusCode: 429, retryAfterSeconds: UInt64.max, mutationOutcome: outcome)
      ) {
        let _: NativeCall.Reply = try await withCheckedThrowingContinuation { continuation in
          #expect(call.prepare(continuation))
          call.cancel()
          call.complete(
            Result { try PolarLicenseProvider.decodeResult(data, code: 1) })
        }
      }
    }
  }

  @Test func testSerializedNativeCancellationDoesNotInventAnOutcome() {
    let cancelled = Data(#"{"code":"cancelled"}"#.utf8)
    let error = #expect(throws: LicenseError.self) {
      try PolarLicenseProvider.decodeResult(cancelled, code: 1)
    }
    #expect(error?.code == .cancelled)
    #expect(error?.mutationOutcome == nil)
  }

  @Test func testConcurrentEarlyCompletionsKeepOwnersIndependent() async throws {
    let provider = try makeProvider()
    await withTaskGroup(of: Void.self) { group in
      for _ in 0..<100 {
        group.addTask {
          let error = await #expect(throws: LicenseError.self) {
            try await provider.activate(.licenseKey(""))
          }
          #expect(error?.code == .invalidLicenseKey)
        }
      }
    }
  }

  @Test func testCancellationDoesNotDiscardAConfirmedProviderReply() async throws {
    let call = NativeCall()
    let confirmed = Data(
      #"{"kind":"activated","activation":{"source":"polar","planIdentifier":"fixture","activatedAt":1700000000}}"#
        .utf8)
    let value: NativeCall.Reply = try await withCheckedThrowingContinuation { continuation in
      #expect(call.prepare(continuation))
      call.cancel()
      call.complete(Result { try PolarLicenseProvider.decodeResult(confirmed, code: 0) })
    }
    #expect(value.kind == .activated)
    #expect(value.activation?.activatedAt == Date(timeIntervalSince1970: 1_700_000_000))
  }
}
