import Foundation
import Supabase

enum Backend {
    static let url: URL = {
        guard let value = configuredValue("SUPABASE_URL"),
              let url = URL(string: value),
              url.scheme == "https" else {
            fatalError("Missing or invalid SUPABASE_URL. Configure Supabase.local.xcconfig.")
        }
        return url
    }()

    static let publishableKey = configuredValue("SUPABASE_PUBLISHABLE_KEY")

    static let client = SupabaseClient(supabaseURL: url, supabaseKey: publishableKey)

    private static func configuredValue(_ key: String) -> String {
        guard let value = Bundle.main.object(forInfoDictionaryKey: key) as? String,
              !value.isEmpty,
              !value.hasPrefix("$(") else {
            fatalError("Missing \(key). Configure Supabase.local.xcconfig.")
        }
        return value
    }
}
