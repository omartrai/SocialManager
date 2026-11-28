# Social Manager

Flask app that **generates** Instagram content (carousels, single images, 9:16 reels with AI voiceover) and **auto-posts** it through a self-hosted [Postiz](https://github.com/gitroomhq/postiz-app). It handles many Instagram accounts (plus TikTok, FB, YT, X… if connected in Postiz).

```
Profile (brand + editable prompts + channels)
  -> LLM (your prompt templates + locked JSON format)
  -> Image AI -> Pillow slides / FFmpeg reels
  -> Review queue -> scheduler -> Postiz public API -> Instagram accounts
Autopilot: weekly slots per profile
```

## Concepts

- **Channel**: an account connected in Postiz (e.g. 5 Instagram accounts). Synced in *Setup*.
- **Profile**: brand + look + prompts + default channels. One profile per Instagram account, or one profile posting to several accounts.
- **Prompts** (*Profiles & Prompts -> Prompts*), editable for each profile:
  - `system` (brand brief), `carousel`, `video`, `image`, `topic_new`, `topic_given` and `image_suffix`
  - Placeholders like `{{name}}`, `{{niche}}`, `{{count}}`, `{{topic_line}}` and `{{recent_topics}}` can be clicked in to insert them.
  - The JSON output format is appended automatically, so a prompt edit can't break parsing.
  - Only the parts you change are stored. *Reset to default* restores one prompt.
  - **Run test** tries your unsaved prompt on the text AI and shows the rendered prompt plus the result. It makes no images and uses no credits.

## Deploy on Railway

1. **Postiz**: deploy a Railway Postiz template that **includes Temporal** (Postiz >= v2.12 needs it to publish). Connect your Instagram accounts in Postiz (Meta app keys in Postiz env). Keep Postiz on a public domain so Instagram can fetch the media. Copy the key from *Settings -> Public API*.
2. **This app**: push to GitHub -> Railway *Deploy from repo* (Dockerfile) -> add a **volume at `/data`** -> set variables from `.env.example` -> generate a domain.
   Same Railway project as Postiz? `POSTIZ_BASE_URL=http://<postiz-service>.railway.internal:5000/api/public/v1` works.
3. Open the app -> *Setup -> Sync from Postiz* -> *Profiles & Prompts*: create a profile per account, tick its channels, edit the prompts -> *Create* or *Autopilot*.

Keep **1 replica** (the scheduler runs in-process).

## Notes

- Postiz limits: about 90 post requests per hour (`API_LIMIT` on Postiz) and 30 channel syncs per hour. One post to N accounts = 1 request.
- "Sent" means accepted by Postiz. The Postiz calendar shows per-account success.
- Free stack: `openrouter/free` + Pollinations + Edge TTS. For better quality, use `LLM_MODEL=google/gemini-2.5-flash` and `IMAGE_PROVIDER=fal`.
- Upgrading from the previous version: the database file is now `studio.db`. Old posts are not migrated.

## Caption & hook quality gate

Every caption goes through `core/quality.py`, built on tools vendored unmodified from
[instagram-agent-skill](https://github.com/Jakeschincariol/instagram-agent-skill) (MIT, `core/igkit/LICENSE`):
humanizer (invisible characters, em dashes, AI clichés in English), hashtag cap of 5 (Instagram's limit since
18 Dec 2025, generic tags removed), the 125-character feed-window linter, and one automatic LLM rewrite when a
check fails. Reels get 3 hook candidates from its 26 formulas; the best-scoring one becomes the on-screen hook.
