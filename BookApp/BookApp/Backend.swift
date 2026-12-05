import Foundation
import Supabase

enum Backend {
    static let url = URL(string: "https://YOUR-PROJECT-ID.supabase.co")!
    static let publishableKey = "sb_publishable_YOUR_KEY"

    static let client = SupabaseClient(supabaseURL: url, supabaseKey: publishableKey)
}
