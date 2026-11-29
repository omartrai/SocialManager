"""Story-reel scenarios: 4 shots that tell a small story around one poster.
Each shot = image prompt (fal image-edit keeps the poster from the reference, and the previous shot keeps people
and place consistent) + an optional motion prompt (fal image-to-video)."""

SCENARIOS = {
    "summit": {
        "label": "Summit story (mountains)",
        "story": "a hiker climbs a Moroccan Atlas peak at dawn, reaches the summit, then the peak's topo poster hangs at home",
        "shots": [
            ("a hiker with a backpack walking out of a Berber village (Imlil style) at dawn, terraced fields, "
             "snowy High Atlas peaks behind, blue hour light", "the hiker walks away up the mule path, slow follow shot"),
            ("hiker on a rocky ridge above the clouds, sunrise warming the Atlas mountains, wide cinematic shot",
             "slow pan along the ridge, clouds drifting"),
            ("hiker at the summit with arms raised next to a metal summit marker, sea of clouds below, golden light",
             "the hiker raises their arms, wind in the jacket"),
            ("the framed topographic poster of that peak hanging in a cosy living room, a pair of hiking boots and a "
             "backpack resting below it, warm evening light", "slow dolly in toward the poster"),
        ],
    },
    "creation": {
        "label": "Creating the poster",
        "story": "someone designs their personalised poster online, it gets printed and framed, then hung at home",
        "shots": [
            ("hands on a laptop on a wooden desk, the screen shows the poster being customised in a web editor, "
             "a cup of mint tea next to it, warm morning light", "slow push-in on the laptop screen, fingers typing"),
            ("close-up of a large-format printer printing the poster, the print sliding out onto the tray",
             "the print slowly slides out of the printer"),
            ("hands placing the print into an oak frame on a craftsman's workbench, glass and corner pieces around",
             "hands gently press the print into the frame"),
            ("the framed poster hanging on a living-room wall, golden hour light, plants and a sofa",
             "slow camera dolly back revealing the room"),
        ],
    },
    "delivery": {
        "label": "Delivery & unboxing",
        "story": "the order arrives at the door, gets unboxed with excitement and hung on the wall",
        "shots": [
            ("a delivery courier handing a flat kraft-paper parcel with a small Noria sticker at the door of a "
             "Moroccan apartment, zellige floor in the entrance", "the parcel is handed over, slight camera movement"),
            ("hands opening the kraft parcel on a coffee table, tissue paper, the framed poster revealed inside",
             "hands lift the tissue paper revealing the poster"),
            ("a person holding the framed poster at arm's length, smiling, in a bright living room (face partly visible)",
             "the person turns the poster toward the camera"),
            ("the framed poster hung above a sideboard, styled with a vase and books", "slow pan across the wall"),
        ],
    },
    "home": {
        "label": "Poster at home",
        "story": "a calm day at home, the poster is the heart of the room",
        "shots": [
            ("wide shot of a cosy Moroccan-modern living room, the framed poster above the sofa, morning sun",
             "slow dolly in toward the poster"),
            ("close-up detail of the poster's map lines and typography behind the glass, soft reflections",
             "very slow pan across the poster details"),
            ("someone reading on the sofa beneath the poster with a glass of mint tea", "steam rises from the tea, gentle movement"),
            ("evening, warm lamp light on the poster, the room quiet and inviting", "light slowly warms, subtle zoom out"),
        ],
    },
    "gift": {
        "label": "The perfect gift",
        "story": "a gift for a friend or parent: wrapping, giving, the emotional reveal",
        "shots": [
            ("hands wrapping the framed poster in kraft paper with a twine bow and a handwritten tag on a table",
             "hands tie the bow"),
            ("a birthday gathering at home, the wrapped gift handed to an older parent or friend, smiles",
             "the gift is passed with both hands"),
            ("the paper torn open revealing the poster, a moved reaction (hand over the heart)",
             "paper falls away revealing the poster"),
            ("the gift recipient hanging the poster in their home, family around", "slow camera move toward the wall"),
        ],
    },
    "love": {
        "label": "Love gift / anniversary",
        "story": "an anniversary surprise: the poster of where they met and the sky of that night",
        "shots": [
            ("a candle-lit anniversary dinner table on a riad terrace at dusk, a wrapped frame leaning against a chair",
             "candle flames flicker, slow push-in"),
            ("one partner hands the wrapped frame to the other across the table", "the frame is handed over gently"),
            ("the partner unwraps it, the poster of their city and date is revealed, emotional smile, hands touching",
             "unwrapping, then a soft hand touch"),
            ("the couple standing together in front of the framed poster at home, seen from behind, arm in arm",
             "slow camera pull back"),
        ],
    },
    "runner": {
        "label": "Runner's finish line",
        "story": "a runner finishes a race in a Moroccan city and frames the route at home",
        "shots": [
            ("a runner crossing the finish line of a city marathon in Morocco, arms raised, crowd and arch behind",
             "the runner crosses the line, slow motion"),
            ("close-up of a finisher medal held in the runner's hand, sweat, sunlight", "the medal turns slowly"),
            ("the runner at home unboxing the framed race poster with their route on it", "hands lift the poster"),
            ("the race poster hung on the wall with the medal hanging from its corner and running shoes below",
             "slow pan from the shoes up to the poster"),
        ],
    },
    "new_home": {
        "label": "First thing on the new wall",
        "story": "moving into a new home: the first thing they hang is the poster of their city",
        "shots": [
            ("new apartment keys on a cardboard moving box, an empty white wall behind", "keys picked up from the box"),
            ("a couple carrying the framed poster through boxes in a bright empty room", "they walk into the room"),
            ("hands hammering a nail and hanging the poster, level being checked", "the poster is hung and straightened"),
            ("the finished room, first evening, pizza boxes and the poster on the wall", "slow push-in, warm light"),
        ],
    },
    "diaspora": {
        "label": "Home is a map (diaspora)",
        "story": "living abroad, the poster of their Moroccan hometown keeps them close to home",
        "shots": [
            ("a rainy window in a European city apartment, grey sky, a person looking outside with a coffee",
             "rain drops on the window, slow movement"),
            ("the person turns toward the framed poster of their Moroccan hometown on the wall", "slow turn toward the wall"),
            ("close-up of fingers touching the glass over a street on the poster, nostalgic", "fingers trace a street"),
            ("video call with family on a phone, the poster visible behind, everyone smiling",
             "the phone is raised, family waving"),
        ],
    },
}


def shot_prompt(shot, brand_name, aspect="9:16"):
    return (f"Photorealistic vertical {aspect} lifestyle photo, part of a short story video for {brand_name}. "
            "The poster from the first reference image appears in the scene, framed; keep its artwork exactly: same "
            "layout, map, colours and text, sharp and undistorted. If a second reference image is given, keep the same "
            f"people, clothes, room and light as in it. Scene: {shot}. Moroccan setting where natural, cinematic natural "
            "light, shallow depth of field, no on-screen text, no watermarks, no logos, no website or URL text anywhere (keep the poster text exactly as in the reference).")


def story_instruction(key):
    s = SCENARIOS[key]
    beats = "\n".join(f"{i + 1}) {img.split(',')[0]}" for i, (img, _) in enumerate(s["shots"]))
    return (f"This post is a story reel. Scenario: {s['label']} ({s['story']}). Shots:\n{beats}\n"
            "Also return \"story_texts\": a list of 4 short on-screen lines (max 6 words each) that tell this story "
            "shot by shot, in the brand language, emotional and concrete. The caption tells the same story.")
