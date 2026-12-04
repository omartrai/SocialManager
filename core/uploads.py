"""Posts made from the owner's own photos / videos ("My content"): store the files, optionally write the caption
with the brand prompt, then the post follows the normal review / schedule / publish flow."""
import re
import shutil
import subprocess

from . import config, db, llm, pipeline, quality

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXT = (".mp4", ".mov", ".m4v")
MAX_IMAGES = 10
MAX_SIDE = 2160


def is_video(post):
    return any(str(m).lower().endswith(".mp4") for m in (post.get("media") or []))


def _save_image(stream, out):
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(stream)).convert("RGB")
    if max(im.size) > MAX_SIDE:
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    im.save(out, quality=93)


def _save_video(stream, out_dir):
    raw = out_dir / "upload_raw"
    with open(raw, "wb") as f:
        shutil.copyfileobj(stream, f)
    # Re-wrap as H.264/AAC mp4 when needed (iPhone .mov / HEVC are refused by some networks).
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                            "-of", "default=nw=1:nk=1", str(raw)], capture_output=True, text=True)
    codec = probe.stdout.strip()
    if not codec:
        raw.unlink(missing_ok=True)
        raise ValueError("This video file could not be read.")
    video = out_dir / "video.mp4"
    if codec == "h264":
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-c:v", "copy", "-c:a", "aac", "-movflags",
               "+faststart", str(video)]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(video)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    raw.unlink(missing_ok=True)
    if p.returncode != 0:
        raise ValueError(f"Could not convert the video: {p.stderr[-300:]}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(video), "-frames:v", "1",
                    "-q:v", "3", str(out_dir / "cover.jpg")], capture_output=True)
    if not (out_dir / "cover.jpg").exists():
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-frames:v", "1",
                        str(out_dir / "cover.jpg")], capture_output=True)


def create(profile_id, files, caption, accounts, mode="review", scheduled_at=None, topic="", post_type="post"):
    """files: werkzeug FileStorage list. mode: review | now | at. Returns the post id."""
    prof = db.get_profile(profile_id)
    if not prof:
        raise ValueError("Unknown profile")
    files = [f for f in files if f and f.filename]
    if not files:
        raise ValueError("Add at least one photo or video")
    vids = [f for f in files if f.filename.lower().endswith(VIDEO_EXT) or (f.mimetype or "").startswith("video")]
    imgs = [f for f in files if f not in vids]
    if vids and (len(vids) > 1 or imgs):
        raise ValueError("Send either one video, or up to 10 photos")
    if len(imgs) > MAX_IMAGES:
        raise ValueError(f"Instagram carousels take {MAX_IMAGES} photos at most")
    if mode != "review" and not accounts:
        raise ValueError("Select at least one channel to publish to")

    status = "draft" if mode == "review" else "scheduled"
    when = (scheduled_at if mode == "at" else None) or (db.utcnow() if mode == "now" else None)
    topic = (topic or caption.strip().split("\n")[0] or "My content")[:120]
    pid = db.insert_post(profile_id=profile_id, format="upload", topic=topic, status="generating", source="upload",
                         accounts=accounts, options={"post_type": post_type if post_type in ("post", "story") else "post"})
    out_dir = config.MEDIA_DIR / f"post_{pid}"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        media = []
        if vids:
            _save_video(vids[0].stream, out_dir)
            media = ["video.mp4"]
        else:
            for i, f in enumerate(imgs, start=1):
                try:
                    _save_image(f.stream, out_dir / f"{i:02d}.jpg")
                except Exception as e:  # noqa: BLE001
                    raise ValueError(f"'{f.filename}' is not a readable image (JPG, PNG or WEBP). {str(e)[:80]}")
                media.append(f"{i:02d}.jpg")
    except Exception:
        db.delete_post(pid)
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    check = quality.lint(caption) if caption.strip() else None
    if check:
        check.update(hashtags=len(re.findall(r"#\w+", caption)), rewritten=False, humanized=0)
    db.update_post(pid, status=status, media=media, caption=caption.strip(), scheduled_at=when,
                   content={"caption_check": check} if check else {})
    return pid


def write_caption(profile_id, about, kind="photo"):
    """Caption + hashtags for the owner's own content, in the brand voice and language."""
    prof = db.get_profile(profile_id)
    if not prof:
        raise ValueError("Unknown profile")
    if not (about or "").strip():
        raise ValueError("Describe the photo or video in a few words first")
    b = prof["brand"]
    v = pipeline.prompt_vars(prof, "image", about, 1)
    system = pipeline.fill(prof["prompts_effective"]["system"], v)
    what = {"video": "a Reel (vertical video)", "carousel": "a carousel of photos", "photo": "a single photo",
            "story": "an Instagram story"}.get(kind, "a post")
    user = (f"I made {what} myself and need its caption.\nWhat it shows / what it is about: {about.strip()}\n\n"
            "Write the caption about exactly this (do not invent another product, place or story). Hook in the first "
            "line, then short human paragraphs, one call to action.\n\n"
            'Return ONLY this JSON: {"caption": "caption, NO hashtags", "hashtags": ["#tag", "... 3-5 specific tags"]}')
    out = llm.chat_json([{"role": "system", "content": system}, {"role": "user", "content": user}],
                        required_keys=("caption",))
    caption, check = quality.finalize_caption(str(out.get("caption") or "").strip(), out.get("hashtags"), b,
                                              rewrite=lambda body, problems: pipeline._rewrite_caption(body, problems, b))
    return caption, check
