import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = ROOT / "fonts"

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
MEDIA_DIR = DATA_DIR / "media"
MUSIC_DIR = DATA_DIR / "music"
PRODUCTS_DIR = DATA_DIR / "products"
MOCKUPS_DIR = DATA_DIR / "mockups"
DB_PATH = DATA_DIR / "studio.db"
for d in (DATA_DIR, MEDIA_DIR, MUSIC_DIR, PRODUCTS_DIR, MOCKUPS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def env(key, default=""):
    v = (os.getenv(key) or "").strip().strip('"').strip("'").strip()
    if v.lower().startswith("bearer "):
        v = v[7:].strip()
    return v or default


def mask(v):
    return f"{v[:9]}…{v[-4:]} ({len(v)} chars)" if v else "not set"


APP_NAME = env("APP_NAME", "Social Manager")
APP_PASSWORD = env("APP_PASSWORD")
SECRET_KEY = env("SECRET_KEY", "change-me-" + (APP_PASSWORD or "dev"))
TIMEZONE = env("TIMEZONE", "Africa/Casablanca")

# Text generation (any OpenAI-compatible endpoint; OpenRouter by default)
LLM_BASE_URL = env("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
LLM_API_KEY = env("LLM_API_KEY", env("OPENROUTER_API_KEY"))
LLM_MODEL = env("LLM_MODEL", "openrouter/free")

# Image generation: pollinations | fal | openrouter | none
IMAGE_PROVIDER = env("IMAGE_PROVIDER", "pollinations").lower()
POLLINATIONS_TOKEN = env("POLLINATIONS_TOKEN")
POLLINATIONS_MODEL = env("POLLINATIONS_MODEL", "flux")
FAL_KEY = env("FAL_KEY")
FAL_MODEL = env("FAL_MODEL", "fal-ai/flux/schnell")
FAL_VIDEO_MODEL = env("FAL_VIDEO_MODEL", "fal-ai/kling-video/v2.5-turbo/standard/image-to-video")
FAL_EDIT_MODEL = env("FAL_EDIT_MODEL", "fal-ai/nano-banana-2/edit")  # stages real product photos
OPENROUTER_API_KEY = env("OPENROUTER_API_KEY", LLM_API_KEY)
OPENROUTER_IMAGE_MODEL = env("OPENROUTER_IMAGE_MODEL", "google/gemini-3.1-flash-image")

# Publishing via Postiz public API
POSTIZ_API_KEY = env("POSTIZ_API_KEY")
# Self-hosted: https://<your-postiz-domain>/api/public/v1  |  Cloud: https://api.postiz.com/public/v1
POSTIZ_BASE_URL = env("POSTIZ_BASE_URL", "https://api.postiz.com/public/v1").rstrip("/")
TIKTOK_PRIVACY = env("TIKTOK_PRIVACY", "PUBLIC_TO_EVERYONE")
TIKTOK_POSTING_METHOD = env("TIKTOK_POSTING_METHOD", "DIRECT_POST")  # or UPLOAD (TikTok inbox)
TIKTOK_AI_LABEL = env("TIKTOK_AI_LABEL", "true").lower() == "true"

TTS_VOICE = env("TTS_VOICE", "en-US-AndrewNeural")
FORMATS = ("image", "carousel", "video", "poster", "product")

DEFAULT_BRAND = {
    "name": "Noria Prints",
    "handle": "@noria",
    "niche": "",
    "description": "",
    "audience": "",
    "tone": "warm, confident, concise, no fluff",
    "language": "English",
    "pillars": ["practical tips", "inspiration", "behind the scenes", "product highlights", "myths vs facts"],
    "cta": "Follow for more",
    "hashtags": [],
    "colors": {"bg": "#10202E", "accent": "#E8B04B", "text": "#FFFFFF"},
    "font": "montserrat",
    "image_style": "cinematic editorial photography, soft natural light, rich colors, shallow depth of field",
    "avoid": "text, letters, logos, watermarks",
    "voice": TTS_VOICE,
    "music": True,
    "inspire_from_products": True,
    "default_format": "poster",
    "rotation": ["city", "sky", "couple", "race"],
    "places": ["Casablanca", "Rabat", "Marrakech", "Fès", "Tanger", "Agadir", "Essaouira", "Chefchaouen", "Meknès",
               "Tétouan", "Ouarzazate", "Oujda", "El Jadida", "Asilah", "Dakhla", "Ifrane", "Kénitra", "Safi",
               "Taghazout", "Mohammedia", "Salé", "Al Hoceïma", "Larache", "Azemmour", "Taroudant"],
}

# ---------------------------------------------------------------- editable prompts
# Placeholders use {{name}}. The JSON output schema is appended automatically (not editable),
# so edits can never break parsing.
PROMPT_VARS = {
    "name": "Brand / account name",
    "handle": "@handle",
    "niche": "Niche",
    "description": "What the brand is / sells",
    "audience": "Target audience",
    "tone": "Tone of voice",
    "language": "Output language",
    "pillars": "Content pillars, comma separated",
    "cta": "Call to action",
    "topic": "Requested topic (may be empty)",
    "topic_line": "Topic instruction (requested topic, or 'pick a fresh one, avoid recent: …')",
    "recent_topics": "Last 25 topics of this profile",
    "count": "Number of slides / scenes",
    "format": "image | carousel | video",
    "date": "Today's date",
    "weekday": "Today's weekday",
    "image_style": "Image style",
    "avoid": "Things to avoid in images",
    "places": "Cities for map posters (Brand tab)",
    "events": "Race calendar with countdowns (Brand tab)",
    "peaks": "Mountains / peaks for topo posters (Brand tab)",
    "trails": "Hiking trails & mountain routes (Brand tab)",
    "products": "Product library: id, name, description",
    "routes": "Marathons / trails in the routes library",
    "themes": "Poster colour themes (ids)",
    "layouts": "Poster layouts (ids)",
    "scenes": "Mockup room scenes (ids)",
}

DEFAULT_PROMPTS = {
    "system": """You are a senior social media strategist and copywriter for Instagram and TikTok.
You write specific, valuable, non-generic content that earns saves and shares. You reply with JSON only.

Brand: {{name}} ({{handle}})
Brand naming rule: When naming the shop in captions or copy, always write the full brand name exactly as "Noria Prints". Never shorten it to "Noria" or invent another spelling.
Niche: {{niche}}
What it is: {{description}}
Audience: {{audience}}
Tone of voice: {{tone}}
Content pillars: {{pillars}}
Call to action: {{cta}}
Write ALL text in: {{language}}

Upcoming races and events (use them for timely posts, never invent dates):
{{events}}
Mountains & trails you can talk about (hiking, summits, trail running): {{trails}}

What we sell (every post must connect to these products: a city, a love story, a race, a night sky, a gift):
{{products}}
Visuals should feature or evoke these posters (framed in homes, gifts, runners, couples, Moroccan cities),
never generic stock imagery unrelated to them.

Instagram caption rules (2026):
- The first line is the hook and must land within 125 characters: concrete (a place, a name, a number, a date),
  no greeting, never starts with a hashtag, a mention or an emoji.
- Then 2-5 short paragraphs separated by a blank line. Plain, human, specific. No em dashes, no clichés.
- Exactly ONE call to action.
- Weave in 2-3 search phrases people would actually type, as normal words.
- Hashtags: at most 5 specific topic tags (never #viral, #fyp, #explore). Only in the "hashtags" field.""",
    "image": """Create a single-image Instagram post.
{{topic_line}}
The hook must stop the scroll in under 2 seconds. The caption tells a mini story or gives one concrete takeaway, then ends with the CTA.""",
    "carousel": """Create a {{count}}-slide Instagram carousel.
{{topic_line}}
Slide 1 = the cover: a bold hook of 6 words max promising a clear payoff. Slide 2 = why it matters (the stake). Slides 2 to {{count}}-1 = one concrete, actionable point each (no filler).
Last slide = CTA. Keep titles short and punchy.""",
    "video": """Create a {{count}}-scene vertical short video (Reels / TikTok).
{{topic_line}}
Scene 1 is the hook (pattern interrupt). Each scene: short on-screen text + 1-2 sentence voiceover.
Total narration about {{count}}x5 seconds. Last scene = CTA.""",
    "poster": """Create an Instagram post that showcases one {{name}} map poster.
Choose ONE subject:
- a city from: {{places}}
- or a mountain / peak (topographic poster with contour lines) from: {{peaks}}
- or a race / trail route from: {{routes}}
{{topic_line}}
Pick the colour theme that fits the subject from: {{themes}}
(e.g. marrakech_red for Marrakech, ocean / navy_ink / blueprint for coastal cities, sage / emerald for Chefchaouen or Ifrane,
sandstone / terracotta for desert cities, race_white / race_grey / noir for marathons, topo_cream for mountain trails).
Pick a layout from: {{layouts}} and a mockup scene from: {{scenes}}. Vary themes, layouts and scenes from post to post.
The caption speaks to people who love this place or this race (memories, home, the finish line), then invites them to
create their own poster: {{cta}}. Never invent race dates, finishing times or statistics.""",
    "product": """Create an Instagram post featuring ONE real, existing {{name}} product from this library
(id: name — description):
{{products}}
{{topic_line}}
Use only the product selected by the constraints. The uploaded poster artwork is the exact artwork shown in the final
images. It is NOT being redesigned or personalised: do not invent another city, names, dates, race, map, colours,
text or any other details that are not in the selected product's name and description.
Describe two distinct, photorealistic Moroccan interior settings for lifestyle photography of this exact poster.
Focus scene descriptions only on the room, wall, furniture, lighting and surrounding decor. Do not describe a different
poster or add any writing, labels, logos or decorative text to the artwork.
The caption must describe the real product that viewers see, not an imagined personalised version. Do not claim
that a city, couple, race, date or star map appears unless it is explicitly stated in the selected product's name
or description. Invite people to order this design or contact {{name}}: {{cta}}.""",
    "topic_new": "Choose a fresh, specific, high-engagement topic from the content pillars. Do NOT repeat these recent topics: {{recent_topics}}",
    "topic_given": "Topic / angle requested: {{topic}}",
    "image_suffix": "Style: {{image_style}}. Avoid: {{avoid}}. Vertical composition, high detail, photorealistic.",
}

SCHEMAS = {
    "image": """{
  "topic": "short topic label (3-6 words)",
  "hook": "scroll-stopping headline, max 8 words",
  "subtext": "supporting line, max 16 words",
  "image_prompt": "detailed English prompt for a photo that fits the post, NO text in image",
  "caption": "caption, line breaks allowed, ends with the CTA, NO hashtags",
  "hashtags": ["#tag", "... 3-5 specific topic hashtags, no generic ones"]
}""",
    "carousel": """{
  "topic": "short topic label (3-6 words)",
  "slides": [
    {"title": "hook headline, max 8 words", "body": "teaser line, max 14 words", "image_prompt": "English photo prompt, NO text"},
    {"title": "point title, max 7 words", "body": "1-3 short sentences, max 35 words", "image_prompt": "English photo prompt, NO text"},
    {"title": "closing CTA headline, max 7 words", "body": "max 18 words", "image_prompt": ""}
  ],
  "caption": "caption, ends with the CTA, NO hashtags",
  "hashtags": ["#tag", "... 3-5 specific topic hashtags, no generic ones"]
}""",
    "video": """{
  "topic": "short topic label (3-6 words)",
  "title": "on-screen hook for the first seconds, max 8 words",
  "scenes": [
    {"text": "on-screen caption, max 9 words", "narration": "voiceover, 1-2 short sentences", "image_prompt": "English vertical photo prompt, NO text"}
  ],
  "caption": "short punchy caption, ends with the CTA, NO hashtags",
  "hashtags": ["#tag", "... 3-5 specific topic hashtags, no generic ones"]
}""",
}

SCHEMAS["poster"] = """{
  "topic": "short label, e.g. 'Essaouira city map' or 'Marrakech Marathon'",
  "subject_type": "city, peak or route",
  "peak": "peak name exactly as listed (when subject_type is peak)",
  "place": "city name exactly as listed (when subject_type is city)",
  "route": "route name exactly as listed (when subject_type is route)",
  "title": "title printed on the poster (usually the city or race name)",
  "theme": "theme id from the list",
  "layout": "layout id from the list",
  "scene": "scene id from the list",
  "tagline": "short line printed on race posters, max 8 words",
  "cta_title": "headline for the last carousel slide, max 6 words",
  "reel_texts": ["on-screen text 1, max 7 words", "text 2", "text 3"],
  "caption": "caption, 2-4 short paragraphs, ends with the CTA, NO hashtags",
  "hashtags": ["#tag", "... 3-5 specific topic hashtags, no generic ones"]
}"""

SCHEMAS["product"] = """{
  "topic": "short label, e.g. 'Couple star map - Fès anniversary'",
  "product_id": 1,
  "variant": {"title": "main text printed on the poster (city, race or couple names)",
              "subtitle": "second line (e.g. 'Là où tout a commencé', race name, country)",
              "date": "date printed on the poster, e.g. '14 février 2025'",
              "details": "one short line printed on the poster (runner name + time, or a tender phrase) - never a description of the design"},
  "frame": "oak, black, white or walnut",
  "scenes": ["scene 1: room, light, props, where the frame stands or hangs", "scene 2: a different room or moment"],
  "cta_title": "headline for the last carousel slide, max 6 words",
  "reel_texts": ["on-screen text 1, max 7 words", "text 2", "text 3"],
  "caption": "caption, 2-4 short paragraphs, ends with the CTA, NO hashtags",
  "hashtags": ["#tag", "... 3-5 specific topic hashtags, no generic ones"]
}"""

DEFAULT_AUTOPILOT = {"enabled": False, "auto_approve": False, "slots": []}
