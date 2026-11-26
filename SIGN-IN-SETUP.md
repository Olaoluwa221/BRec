# v1 setup: Sign in with Apple + Supabase sync

## 1. Apple Developer Program
Sign in with Apple only works with a paid membership ($99/year). Enroll at
developer.apple.com/programs, then in Xcode pick that team (not "Personal Team")
under your target > Signing & Capabilities.

## 2. Add the capability
Target > Signing & Capabilities > + Capability > **Sign in with Apple**.

## 3. Create the Supabase project (free tier is fine)
1. supabase.com > New project. Save the database password somewhere safe.
2. **SQL Editor** > New query > paste all of `Supabase/schema.sql` > Run.
3. **Authentication > Sign In / Providers > Apple**: turn it on, and put your app's
   bundle ID (e.g. `com.yourname.BookApp`) in **Client IDs**. For an iOS-only app
   you can leave the secret key / OAuth fields empty. Save.
4. **Project Settings > API Keys** (and **Data API** for the URL): copy the
   project URL and the **publishable** key into `App/Backend.swift`.
   Never use the secret / service_role key in the app.

## 4. Add the Supabase package in Xcode
File > Add Package Dependencies > `https://github.com/supabase/supabase-swift`
> Up to Next Major > add the **Supabase** product to your app target.

## 5. Add the files
Drag everything in `App/` into the app folder in Xcode (Copy items if needed,
app target checked). When asked, **replace** the existing `ContentView.swift`,
`RecommendationStore.swift`, `RecommendationsView.swift`, `FavoritesView.swift`,
`MediaType+Display.swift` and `SampleCatalog.json`.

## 6. Try it
- Run on your iPhone, or a Simulator that is signed in to an Apple Account
  (Simulator > Settings > Sign in).
- Sign in, heart a few things, then sign in on a second device or simulator:
  the same favorites and lists appear.
- Check the data in Supabase: **Table Editor > ratings / list_items**.

## Before submitting to the App Store
- **Revoke Apple tokens on account deletion.** Apple requires apps that use Sign in
  with Apple to revoke the user's tokens through Apple's REST API when they delete
  their account. That call needs a server-side secret, so it belongs in a Supabase
  Edge Function. Not needed for development.
- **Privacy policy URL** and the App Privacy answers in App Store Connect
  (you store a user ID, email, and their ratings/lists).
- If `delete_user` ever fails with a permissions error, move account deletion to an
  Edge Function that calls `auth.admin.deleteUser` with the service role key.
