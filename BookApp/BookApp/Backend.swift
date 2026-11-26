import Foundation
import Supabase

/// Connection to your Supabase project.
/// Find both values in the Supabase dashboard: Project Settings > API Keys / Data API.
/// The publishable key is safe to ship in the app; row level security protects the data.
/// Never put the secret (service_role) key in the app.
enum Backend {
    static let url = URL(string: "https://YOUR-PROJECT-ID.supabase.co")!
    static let publishableKey = "sb_publishable_YOUR_KEY"

    static let client = SupabaseClient(supabaseURL: url, supabaseKey: publishableKey)
}
