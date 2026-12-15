import Foundation
#if canImport(Security)
import Security
#endif

public protocol TokenStore: Sendable {
    func token() throws -> String?
    func setToken(_ token: String?) throws
}

/// Test double (also usable in SwiftUI previews).
public final class InMemoryTokenStore: TokenStore, @unchecked Sendable {
    private let lock = NSLock()
    private var value: String?
    public init(_ initial: String? = nil) { value = initial }
    public func token() throws -> String? { lock.lock(); defer { lock.unlock() }; return value }
    public func setToken(_ token: String?) throws { lock.lock(); defer { lock.unlock() }; value = token }
}

#if canImport(Security)
public struct KeychainError: Error, Equatable { public let status: OSStatus }

/// Keychain-backed token (generic password, this device only, after first unlock).
public struct KeychainTokenStore: TokenStore {
    private let service: String
    private let account: String
    public init(service: String = "com.example.msas.token", account: String = "api") {
        self.service = service; self.account = account
    }

    private var base: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }

    public func token() throws -> String? {
        var q = base
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        let st = SecItemCopyMatching(q as CFDictionary, &out)
        if st == errSecItemNotFound { return nil }
        guard st == errSecSuccess else { throw KeychainError(status: st) }
        return (out as? Data).flatMap { String(data: $0, encoding: .utf8) }
    }

    public func setToken(_ token: String?) throws {
        let del = SecItemDelete(base as CFDictionary)
        guard del == errSecSuccess || del == errSecItemNotFound else { throw KeychainError(status: del) }
        guard let token, !token.isEmpty else { return }
        var add = base
        add[kSecValueData as String] = Data(token.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let st = SecItemAdd(add as CFDictionary, nil)
        guard st == errSecSuccess else { throw KeychainError(status: st) }
    }
}
#endif
