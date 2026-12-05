import AuthenticationServices
import SwiftUI

struct SignInView: View {
    let auth: AuthManager

    var body: some View {
        VStack(spacing: 24) {
            Spacer()
            Image(systemName: "books.vertical.fill")
                .font(.system(size: 64))
                .foregroundStyle(.tint)
            VStack(spacing: 8) {
                Text("Find your next book")
                    .font(.largeTitle.bold())
                Text("Tell us the movies, shows, anime and games you love, and we'll match you with books.")
                    .font(.body)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            Spacer()
            VStack(spacing: 12) {
                AppleSignInButton(auth: auth)
                Text("Sign in to keep your favorites and lists on all your devices.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                Button("Continue without an account") {
                    auth.continueAsGuest()
                }
                .font(.subheadline)
                .padding(.top, 4)
            }
            if let error = auth.errorMessage {
                Text(error)
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .multilineTextAlignment(.center)
            }
        }
        .padding(32)
    }
}

struct AppleSignInButton: View {
    let auth: AuthManager
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        SignInWithAppleButton(.signIn) { request in
            auth.prepare(request)
        } onCompletion: { result in
            Task { await auth.complete(result) }
        }
        .signInWithAppleButtonStyle(colorScheme == .dark ? .white : .black)
        .frame(height: 50)
    }
}
