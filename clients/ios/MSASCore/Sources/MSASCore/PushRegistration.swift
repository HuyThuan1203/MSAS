import Foundation

/// APNs plumbing only. Real push is BLOCKED: it needs an Apple Developer account,
/// an APNs key and a server-side sender (notifications/apns.py), none available here.
public protocol PushRegistrar: Sendable {
    func register(deviceToken: Data) async throws
    func unregister() async throws
}

/// Default: does nothing. TODO(owner): implement against the server's device-registration
/// endpoint once it exists and APNs credentials are configured; never log the token.
public struct NoopPushRegistrar: PushRegistrar {
    public init() {}
    public func register(deviceToken: Data) async throws {}
    public func unregister() async throws {}
}
