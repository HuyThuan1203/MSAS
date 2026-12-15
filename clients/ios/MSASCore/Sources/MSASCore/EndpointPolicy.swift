import Foundation

public enum EndpointError: Error, Equatable, Sendable {
    case invalidURL, insecureScheme, credentialsInURL
}

/// Transport-security policy for the server URL: TLS required, plain http only for
/// loopback unless the explicit debug flag is set. The bearer token is never put in the URL.
public enum EndpointPolicy {
    public static func isLoopback(_ host: String) -> Bool {
        ["localhost", "127.0.0.1", "::1", "[::1]"].contains(host.lowercased())
    }

    public static func validate(_ url: URL, allowInsecureDebug: Bool = false) throws -> URL {
        guard let scheme = url.scheme?.lowercased(), let host = url.host, !host.isEmpty else { throw EndpointError.invalidURL }
        if url.user != nil || url.password != nil { throw EndpointError.credentialsInURL }
        switch scheme {
        case "https": return url
        case "http":
            if isLoopback(host) || allowInsecureDebug { return url }
            throw EndpointError.insecureScheme
        default: throw EndpointError.invalidURL
        }
    }

    public static func parse(_ text: String, allowInsecureDebug: Bool = false) throws -> URL {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)) else { throw EndpointError.invalidURL }
        return try validate(url, allowInsecureDebug: allowInsecureDebug)
    }
}
