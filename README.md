# Book app v1

| Folder | What it is | Where it runs |
|---|---|---|
| `pipeline/` | Python scripts that build `Catalog.json`: fetch items, have an LLM (Groq free tier by default) break every item into facets, embed and compress | Windows |
| `BookCore/` | The recommendation engine (Swift package): facet matching + multi-interest scoring. Replace your copy with this one. | Windows + Mac |
| `App/` | All the app's Swift files plus `SampleCatalog.json` | Mac (Xcode) |
| `Supabase/schema.sql` | Database tables for sign-in sync | Supabase dashboard |

Order:
1. Replace your `BookCore` folder with this one and run `swift test` (Windows) or Cmd+U (Mac).
2. Follow `SIGN-IN-SETUP.md` to add Sign in with Apple + Supabase, and drag in everything from `App/`
   (replace the files you already have).
3. Follow `pipeline/README.md` to build the real catalog, then drop `Catalog.json` into the app.
