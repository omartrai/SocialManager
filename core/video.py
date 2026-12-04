"""9:16 video assembly: Ken Burns scenes + caption overlays + optional TTS voiceover + background music."""
import asyncio
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import render

FPS = 30


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:6])}...\n{p.stderr[-1500:]}")
    return p


def duration(path):
    p = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)])
    return float(p.stdout.strip())


def tts(text, voice, out_path):
    import edge_tts

    async def _go():
        await edge_tts.Communicate(text, voice).save(str(out_path))

    asyncio.run(_go())
    if not Path(out_path).exists() or Path(out_path).stat().st_size < 1000:
        raise RuntimeError("TTS produced no audio")


VOICES = {  # Edge TTS neural voices per brand language (used when the brand voice doesn't match the language)
    "french": "fr-FR-HenriNeural", "français": "fr-FR-HenriNeural", "francais": "fr-FR-HenriNeural",
    "arabic": "ar-MA-JamalNeural", "darija": "ar-MA-JamalNeural", "english": "en-US-AndrewNeural",
    "spanish": "es-ES-AlvaroNeural",
}


def voice_for(brand):
    """Brand voice, unless it was left on the English default while the brand writes in another language."""
    v = (brand.get("voice") or "").strip()
    lang = (brand.get("language") or "").strip().lower()
    want = VOICES.get(lang)
    if want and (not v or v.split("-")[0].lower() != want.split("-")[0].lower()):
        return want
    return v or "en-US-AndrewNeural"


def _ease(t):
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def reveal_clip(canvas, out_path, focus=(0.5, 0.42), z0=3.4, dur=4.6, hold=0.8):
    """Pull-out reveal: start tight on a detail of the canvas (1080x1920 multiple) and ease out to the full frame.
    Rendered frame by frame (no zoompan jitter). Returns out_path."""
    from PIL import Image

    cw, ch = canvas.size
    total = int((dur + hold) * FPS)
    move = int(dur * FPS)
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{render.VID_W}x{render.VID_H}", "-r", str(FPS), "-i", "-",
                          "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out_path)],
                         stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(total):
            t = _ease(min(f / max(move - 1, 1), 1.0))
            z = z0 + (1.0 - z0) * t
            ww, wh = cw / z, ch / z
            cx = focus[0] * cw + (cw / 2 - focus[0] * cw) * t
            cy = focus[1] * ch + (ch / 2 - focus[1] * ch) * t
            x0 = min(max(cx - ww / 2, 0), cw - ww)
            y0 = min(max(cy - wh / 2, 0), ch - wh)
            fr = canvas.resize((render.VID_W, render.VID_H), Image.BILINEAR, box=(x0, y0, x0 + ww, y0 + wh))
            p.stdin.write(fr.convert("RGB").tobytes())
        p.stdin.close()
        if p.wait() != 0:
            raise RuntimeError(f"ffmpeg reveal failed: {p.stderr.read().decode()[-800:]}")
    finally:
        if p.poll() is None:
            p.kill()
    return out_path


def _scene(bg, overlay, audio, dur, out, zoom_in):
    frames = max(int(dur * FPS), FPS)
    inc = 0.15 / frames
    z = f"min(1+{inc}*on,1.15)" if zoom_in else f"max(1.15-{inc}*on,1.0)"
    vf = (
        f"[0:v]scale=1620:2880,zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps={FPS},"
        f"setsar=1[bg];[bg][1:v]overlay=0:0,format=yuv420p[v];"
        f"[2:a]aresample=44100,aformat=channel_layouts=stereo,apad[a]"
    )
    audio_in = ["-i", str(audio)] if audio else ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(bg), "-i", str(overlay), *audio_in,
        "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}", "-r", str(FPS),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", str(out),
    ])


def _clip_scene(clip, overlay, audio, dur, out):
    vf = (f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={FPS},setsar=1,"
          f"tpad=stop_mode=clone:stop_duration=10[bg];[bg][1:v]overlay=0:0,format=yuv420p[v];"
          f"[2:a]aresample=44100,aformat=channel_layouts=stereo,apad[a]")
    audio_in = ["-i", str(audio)] if audio else ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), "-i", str(overlay), *audio_in,
         "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}", "-r", str(FPS),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", str(out)])


def build(scenes, brand, out_path, voiceover=True, music_path=None, title=None):
    """scenes: list of {image: PIL.Image(1080x1920), text, narration}. Returns (path, warnings)."""
    warnings = []
    tmp = Path(tempfile.mkdtemp(prefix="sm_vid_"))
    try:
        parts = []
        for i, sc in enumerate(scenes):
            bg = tmp / f"bg{i}.jpg"
            if sc.get("image") is not None:
                sc["image"].save(bg, quality=92)
            ov = tmp / f"ov{i}.png"
            render.video_overlay(sc.get("text", ""), brand, first=(i == 0), title=title, text_y=sc.get("text_y"),
                                 handle=not sc.get("no_handle")).save(ov)
            audio = None
            words = len((sc.get("text") or "").split())
            dur = min(max(1.8 + words * 0.38, 2.6), 5.0)
            if voiceover and sc.get("narration"):
                try:
                    audio = tmp / f"a{i}.mp3"
                    tts(sc["narration"], voice_for(brand), audio)
                    dur = duration(audio) + 0.35
                except Exception as e:  # noqa: BLE001
                    audio = None
                    if not warnings:
                        warnings.append(f"Voiceover failed, so the video has music only or no sound ({str(e)[:160]})")
            out = tmp / f"s{i}.mp4"
            if sc.get("clip"):
                if not audio:
                    dur = min(max(duration(sc["clip"]), 2.5), 6.0)
                _clip_scene(sc["clip"], ov, audio, dur, out)
            else:
                _scene(bg, ov, audio, dur, out, zoom_in=(i % 2 == 0))
            parts.append(out)

        lst = tmp / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts))
        joined = tmp / "joined.mp4"
        try:
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
        except RuntimeError:
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", str(joined)])

        if music_path:
            vol = "0.10" if voiceover else "0.55"
            run([
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(joined), "-stream_loop", "-1", "-i", str(music_path),
                "-filter_complex",
                f"[1:a]volume={vol},afade=t=in:d=0.5[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mx];"
                f"[mx]afade=t=out:st={max(duration(joined) - 1.2, 0):.2f}:d=1.2[a]",
                "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
                str(out_path),
            ])
        else:
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(out_path)])
        return out_path, warnings
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def pick_music(music_dir):
    files = [p for p in Path(music_dir).glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".aac", ".ogg")]
    return random.choice(files) if files else None
