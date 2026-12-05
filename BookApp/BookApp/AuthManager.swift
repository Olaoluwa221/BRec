import AuthenticationServices
import CryptoKit
import Foundation
import Observation
import Supabase

@MainActor
@Observable
final class AuthManager {
    enum State: Equatable {
        case loading
        case signedOut
        case guest
        case signedIn(userID: UUID, email: String?)
    }

    private(set) var state: State = .loading
    var errorMessage: String?

    let client: SupabaseClient
    private var currentNonce: String?
    private static let guestKey = "continuedAsGuest"

    init(client: SupabaseClient = Backend.client) {
        self.client = client
    }

    func restore() async {
        do {
            let session = try await client.auth.session
            state = .signedIn(userID: session.user.id, email: session.user.email)
        } catch {
            state = UserDefaults.standard.bool(forKey: Self.guestKey) ? .guest : .signedOut
        }
    }

    func prepare(_ request: ASAuthorizationAppleIDRequest) {
        let nonce = Self.randomNonce()
        currentNonce = nonce
        request.requestedScopes = [.email, .fullName]
        request.nonce = Self.sha256(nonce)
    }

    func complete(_ result: Result<ASAuthorization, any Error>) async {
        errorMessage = nil
        switch result {
        case .failure(let error):
            if let authError = error as? ASAuthorizationError, authError.code == .canceled { return }
            errorMessage = error.localizedDescription

        case .success(let authorization):
            guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
                  let tokenData = credential.identityToken,
                  let idToken = String(data: tokenData, encoding: .utf8),
                  let nonce = currentNonce
            else {
                errorMessage = "Apple didn't return a sign-in token. Please try again."
                return
            }
            do {
                let session = try await client.auth.signInWithIdToken(
                    credentials: .init(provider: .apple, idToken: idToken, nonce: nonce)
                )
                if let name = credential.fullName, name.givenName != nil || name.familyName != nil {
                    let fullName = PersonNameComponentsFormatter().string(from: name)
                    _ = try? await client.auth.update(user: UserAttributes(data: ["full_name": .string(fullName)]))
                }
                UserDefaults.standard.removeObject(forKey: Self.guestKey)
                state = .signedIn(userID: session.user.id, email: session.user.email)
            } catch {
                errorMessage = "Sign in failed: \(error.localizedDescription)"
            }
        }
    }

    func continueAsGuest() {
        UserDefaults.standard.set(true, forKey: Self.guestKey)
        state = .guest
    }

    func signOut() async {
        try? await client.auth.signOut()
        state = .signedOut
    }

    func deleteAccount() async {
        do {
            try await client.rpc("delete_user").execute()
            try? await client.auth.signOut()
            UserDefaults.standard.removeObject(forKey: Self.guestKey)
            state = .signedOut
        } catch {
            errorMessage = "Couldn't delete your account: \(error.localizedDescription)"
        }
    }

    private static func randomNonce(length: Int = 32) -> String {
        let characters = Array("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-._")
        var generator = SystemRandomNumberGenerator()
        return String((0..<length).map { _ in characters.randomElement(using: &generator)! })
    }

    private static func sha256(_ input: String) -> String {
        SHA256.hash(data: Data(input.utf8))
            .map { String(format: "%02x", $0) }
            .joined()
    }
}
