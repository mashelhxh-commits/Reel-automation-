#!/usr/bin/env python3
"""reel_factory.py - topic in, finished vertical AI explainer reel (MP4) out.

    python reel_factory.py "why is the sun yellow" --length 30
    python reel_factory.py --auto 3 --length 45 --niche "space facts"
    python reel_factory.py --queue topics.txt
    python reel_factory.py "anything" --mock        # full test run, no API keys
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

W, H, FPS = 1080, 1920, 30
WORDS_PER_SEC, SCENE_SEC = 2.5, 4.5
HERE = Path(__file__).resolve().parent

STYLES = {
    "pixar": "3D animated movie still, Pixar-style render, soft cinematic lighting, vibrant saturated colors, big expressive eyes, highly detailed",
    "anime": "anime key visual, Studio Ghibli inspired, painterly background, soft glowing light, vivid colors, expressive character",
    "clay": "claymation stop-motion look, handmade plasticine textures, warm studio lighting, playful and tactile",
    "flat": "flat vector illustration, bold shapes, clean outlines, bright gradient background, modern explainer-video style",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def run(cmd: list, cwd: Path | None = None) -> str:
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]} failed:\n{p.stderr[-1500:]}")
    return p.stdout


def duration(path: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def load_env() -> None:
    for p in (Path(".env"), HERE / ".env"):
        if p.exists():
            for line in p.read_text().splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip("'\""))


# --------------------------------------------------------------------------- script (Claude)

SYSTEM = """You write scripts for viral vertical educational videos (Instagram Reels / Shorts) narrated over AI-illustrated scenes.
Rules:
- Scene 1 is the HOOK: one punchy sentence (max 12 words) that creates a curiosity gap or challenges a belief. No greetings, no "hey guys".
- Then deliver a satisfying, factually correct explanation in short conversational sentences a 12-year-old gets instantly. Build a mini-story: surprise, explanation, payoff.
- The last scene ends with a line that makes people comment, rewatch or follow (a question, or a loop back to the hook).
- Design ONE recurring mascot character that fits the topic. Every scene's visual must feature that character doing something specific. Vary camera angle, setting and action between scenes.
- Visual descriptions are for an image generator: concrete, no text/letters/words in the image.
- Return ONLY valid JSON, no markdown."""


def build_prompt(topic: str, length: int) -> str:
    n = max(3, round(length / SCENE_SEC))
    words = int(length * WORDS_PER_SEC)
    return f"""Topic: {topic}
Target video length: {length} seconds -> exactly {n} scenes, about {words} narrated words in total (~{words // n} per scene).
JSON schema:
{{"title": "...", "character": "one-sentence visual design of the recurring mascot (what it is, colors, face, clothing)", "scenes": [{{"narration": "words spoken in this scene", "visual": "what the image shows", "text": "2-4 word on-screen punch text, or empty string"}}], "caption": "Instagram caption, 1-2 lines", "hashtags": ["#..."]}}
Scene 1 must have non-empty "text" (the hook in 2-4 words)."""


def claude(system: str, prompt: str, max_tokens: int = 3000) -> str:
    import anthropic

    msg = anthropic.Anthropic().messages.create(
        model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    return "".join(b.text for b in msg.content if b.type == "text")


def write_script(topic: str, length: int) -> dict:
    for attempt in range(3):
        try:
            raw = claude(SYSTEM, build_prompt(topic, length))
            s = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            assert s["scenes"] and all(sc.get("narration") and sc.get("visual") for sc in s["scenes"])
            return s
        except Exception as e:  # bad JSON, missing fields, transient API error
            log(f"  script attempt {attempt + 1} failed ({e}); retrying")
    raise RuntimeError("Could not get a valid script from Claude")


def suggest_topics(n: int, niche: str, used: list[str]) -> list[str]:
    p = (f"Give {n} fresh, specific video topics for viral educational reels in this niche: {niche}. "
         "Each is a curiosity-gap question people half-know the answer to (like 'Why is the Sun actually white?'). "
         f"Do not repeat any of these: {used[-60:]}. Return ONLY a JSON list of strings.")
    raw = claude("You are a viral short-form content strategist.", p, 800)
    return json.loads(raw[raw.index("["): raw.rindex("]") + 1])[:n]


MOCK_TOPICS = ["Why is the Sun yellow?", "Why does the Sun keep rising?", "Why is the sky blue?"]
MOCK_SCRIPT = {
    "title": "The Sun isn't yellow",
    "character": "a cheerful cartoon sun with a round face, tiny arms, big eyes and a warm glowing orange aura",
    "scenes": [
        {"narration": "The Sun isn't actually yellow.", "visual": "the sun character shrugging, black space behind it", "text": "NOT YELLOW?!"},
        {"narration": "It's white. Astronauts in space see a blinding white star.", "visual": "the sun character glowing bright white beside a tiny astronaut", "text": ""},
        {"narration": "So why does it look yellow from here? Blame our sky.", "visual": "the sun character peeking over Earth's curved horizon", "text": ""},
        {"narration": "Air scatters blue light in every direction, which is why the sky is blue.", "visual": "the sun character blowing blue sparkles across a sky", "text": ""},
        {"narration": "Take the blue out of sunlight, and what reaches your eyes looks warm and yellow.", "visual": "the sun character holding a blue filter, golden light spilling out", "text": ""},
        {"narration": "At sunset, light crosses even more air, so the Sun turns orange, then red.", "visual": "the sun character sinking behind hills, orange sky", "text": ""},
        {"narration": "So you're looking at a white star through a blue sky. Mind blown?", "visual": "the sun character winking at the camera, mind-blown sparkles", "text": ""},
    ],
    "caption": "The Sun is white. Your sky makes it look yellow.",
    "hashtags": ["#science", "#space", "#didyouknow"],
}


# --------------------------------------------------------------------------- voice (edge-tts, free)

async def _tts_all(items: list[tuple[str, Path]], voice: str, rate: str) -> None:
    import edge_tts

    sem = asyncio.Semaphore(4)

    async def one(text: str, path: Path) -> None:
        async with sem:
            for attempt in range(3):
                try:
                    await edge_tts.Communicate(text, voice, rate=rate).save(str(path))
                    return
                except Exception:
                    if attempt == 2:
                        raise
                    await asyncio.sleep(2)

    await asyncio.gather(*(one(t, p) for t, p in items))


def mock_voice(text: str, path: Path) -> None:
    d = max(1.5, len(text.split()) / WORDS_PER_SEC)
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency=180:duration={d:.2f}", "-af", "volume=0.04", path])


# --------------------------------------------------------------------------- images

def http(url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "reel-factory/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def fetch_image(prompt: str, provider: str, seed: int) -> bytes:
    if provider == "pollinations":  # free, no key
        return http(f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}"
                    f"?width=864&height=1536&seed={seed}&model=flux&nologo=true")
    model = os.getenv("IMAGE_MODEL", "gpt-image-1")
    body = {"model": model, "prompt": prompt, "n": 1}
    body.update({"size": "1024x1792", "response_format": "b64_json"} if model.startswith("dall-e") else {"size": "1024x1536"})
    raw = http("https://api.openai.com/v1/images/generations", json.dumps(body).encode(),
               {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"})
    return base64.b64decode(json.loads(raw)["data"][0]["b64_json"])


def mock_image(sc: dict, i: int, path: Path) -> None:
    import colorsys
    import textwrap
    from PIL import Image, ImageDraw, ImageFont

    w, h = 864, 1536
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        r, g, b = colorsys.hsv_to_rgb((i * 0.13) % 1, 0.55, 0.25 + 0.6 * y / h)
        d.line([(0, y), (w, y)], fill=(int(r * 255), int(g * 255), int(b * 255)))
    d.ellipse([232, 520, 632, 920], fill=(255, 214, 10))
    d.ellipse([320, 660, 360, 700], fill="black")
    d.ellipse([504, 660, 544, 700], fill="black")
    d.arc([336, 720, 528, 840], 20, 160, fill="black", width=10)
    try:
        font = ImageFont.load_default(size=40)
    except TypeError:
        font = ImageFont.load_default()
    d.multiline_text((60, 1250), "\n".join(textwrap.wrap(f"[mock {i + 1}] " + sc["visual"], 34)), fill="white", font=font)
    img.save(path, quality=92)


def get_image(i: int, sc: dict, args, ctx: dict, work: Path) -> Path | None:
    path = work / f"i{i}.jpg"
    if args.mock:
        mock_image(sc, i, path)
        return path
    prompt = (f"{ctx['style']}. Recurring main character, identical design in every scene: {ctx['character']}. "
              f"Scene: {sc['visual']}. Vertical 9:16 composition, subject centered, no text, no letters, no watermark.")
    for attempt in range(4):
        try:
            data = fetch_image(prompt, args.provider, ctx["seed"])
            if len(data) < 5000:
                raise ValueError("response too small to be an image")
            path.write_bytes(data)
            return path
        except Exception as e:
            log(f"  image {i + 1} attempt {attempt + 1} failed: {e}")
            time.sleep(3 * (attempt + 1))
    return None


# --------------------------------------------------------------------------- captions (ASS, word-by-word highlight)

POP = r"{\c&H0000E5FF&\fscx118\fscy118\t(0,90,\fscx100\fscy100)}"
RESET = r"{\r}"


def ass_time(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def clean(w: str) -> str:
    return re.sub(r"[{}\\]", "", w).upper()


def word_times(words: list[str], dur: float) -> list[float]:
    """Start time of each word, spread across the scene by length plus pauses after punctuation."""
    weights = [len(w) + 2 + (4 if w[-1] in ",;:" else 7 if w[-1] in ".?!" else 0) for w in words]
    lo, hi = 0.05, max(0.3, dur - 0.25)
    t, starts = lo, []
    for wt in weights:
        starts.append(t)
        t += (hi - lo) * wt / sum(weights)
    return starts


def build_ass(infos: list[dict], font: str) -> str:
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Cap,{font},88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,8,3,2,70,70,560,1
Style: Hook,{font},104,&H0000E5FF,&H0000E5FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,9,3,8,70,70,230,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    lines = []
    for inf in infos:
        t0, dur = inf["start"], inf["dur"]
        if inf["text"]:
            pop_in = r"{\fad(120,120)\fscx85\fscy85\t(0,150,\fscx100\fscy100)}"
            lines.append(f"Dialogue: 1,{ass_time(t0)},{ass_time(t0 + dur)},Hook,,0,0,0,,{pop_in}{clean(inf['text'])}")
        words = inf["narration"].split()
        starts = word_times(words, dur)
        for k in range(len(words)):
            c0 = (k // 3) * 3
            chunk = range(c0, min(c0 + 3, len(words)))
            txt = " ".join(POP + clean(words[j]) + RESET if j == k else clean(words[j]) for j in chunk)
            end = starts[k + 1] if k + 1 < len(words) else dur
            lines.append(f"Dialogue: 0,{ass_time(t0 + starts[k])},{ass_time(t0 + end)},Cap,,0,0,0,,{txt}")
    return head + "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- video assembly (ffmpeg)

MOTIONS = [  # (zoom, x, y) expressions; {n} = frames in the scene
    ("1+0.14*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
    ("1.14-0.14*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
    ("1.12", "(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"),
    ("1.12", "(iw-iw/zoom)*(1-on/{n})", "ih/2-(ih/zoom/2)"),
]


def scene_clip(img: Path, audio: Path, dur: float, i: int, out: Path) -> None:
    n = max(2, round(dur * FPS))
    z, x, y = (m.format(n=n) for m in MOTIONS[i % len(MOTIONS)])
    vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
          f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={W}x{H}:fps={FPS},format=yuv420p")
    run(["ffmpeg", "-y", "-i", img, "-i", audio, "-vf", vf,
         "-af", "apad,aformat=sample_rates=44100:channel_layouts=stereo", "-t", f"{n / FPS:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-b:a", "192k", out])


def finalize(clips: list[Path], music: Path | None, total: float, out: Path, work: Path) -> None:
    (work / "list.txt").write_text("".join(f"file '{c.name}'\n" for c in clips))
    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "list.txt"]
    fc = "[0:v]subtitles=captions.ass[v];"
    if music:
        cmd += ["-stream_loop", "-1", "-i", music]
        fc += (f"[1:a]volume=0.14[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0,volume=2,"
               f"alimiter=limit=0.97,afade=t=out:st={max(0, total - 1.2):.2f}:d=1.2[a]")
    else:
        fc += "[0:a]anull[a]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out.resolve()]
    run(cmd, cwd=work)


def pick_music(arg: str | None) -> Path | None:
    p = Path(arg) if arg else HERE / "music"
    if p.is_file():
        return p.resolve()
    files = [f for f in p.glob("*") if f.suffix.lower() in {".mp3", ".wav", ".m4a", ".ogg"}] if p.is_dir() else []
    return random.choice(files).resolve() if files else None


# --------------------------------------------------------------------------- orchestration

def make_reel(topic: str, args, out_dir: Path) -> Path:
    t0 = time.time()
    work = Path(tempfile.mkdtemp(prefix="reel_"))
    log(f"\n>> {topic}  ({args.length}s target, style: {args.style})")
    try:
        log("1/5 writing script")
        script = MOCK_SCRIPT if args.mock else write_script(topic, args.length)
        scenes = script["scenes"]
        ctx = {"style": STYLES[args.style], "seed": random.randint(1, 10**6),
               "character": script.get("character", "a friendly cartoon mascot")}
        for sc in scenes:
            sc.setdefault("text", "")

        log(f"2/5 recording voice + generating {len(scenes)} images")
        audios = [work / f"a{i}.mp3" for i in range(len(scenes))]
        if args.mock:
            for sc, a in zip(scenes, audios):
                mock_voice(sc["narration"], a)
        else:
            asyncio.run(_tts_all([(sc["narration"], a) for sc, a in zip(scenes, audios)], args.voice, args.rate))
        with ThreadPoolExecutor(3) as ex:
            images = list(ex.map(lambda t: get_image(t[0], t[1], args, ctx, work), enumerate(scenes)))
        good = [im for im in images if im]
        if not good:
            raise RuntimeError("No images could be generated - check your provider/API key")
        for i, im in enumerate(images):  # a failed scene reuses a neighbour's image instead of killing the run
            if im is None:
                images[i] = next((x for x in reversed(images[:i]) if x), good[0])
                log(f"  scene {i + 1}: reusing a neighbouring image")

        durs = [duration(a) + 0.3 for a in audios]
        total = sum(durs)
        if abs(total - args.length) > args.length * 0.2:
            log(f"  note: narration came out {total:.0f}s vs {args.length}s target - tweak --rate or --length")

        log("3/5 building captions")
        infos, start = [], 0.0
        for sc, d in zip(scenes, durs):
            infos.append({"start": start, "dur": d, "narration": sc["narration"], "text": sc["text"]})
            start += d
        (work / "captions.ass").write_text(build_ass(infos, args.font), encoding="utf-8")

        log("4/5 animating scenes")
        clips = []
        for i, (im, a, d) in enumerate(zip(images, audios, durs)):
            clip = work / f"c{i}.mp4"
            scene_clip(im, a, d, i, clip)
            clips.append(clip)

        log("5/5 final render (captions + music)")
        out_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:50] or "reel"
        base = out_dir / f"{slug}_{datetime.now():%Y%m%d-%H%M%S}"
        finalize(clips, pick_music(args.music), total, base.with_suffix(".mp4"), work)

        base.with_suffix(".json").write_text(json.dumps(script, indent=2, ensure_ascii=False), encoding="utf-8")
        base.with_suffix(".txt").write_text(
            f"{script.get('caption', '')}\n\n{' '.join(script.get('hashtags', []))}\n", encoding="utf-8")
        log(f"done in {time.time() - t0:.0f}s -> {base.with_suffix('.mp4')}  ({total:.0f}s long)")
        return base.with_suffix(".mp4")
    finally:
        if args.keep:
            log(f"  work files kept in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    load_env()
    ap = argparse.ArgumentParser(description="Make a vertical AI explainer reel from a topic.")
    ap.add_argument("topic", nargs="?", help='e.g. "why is the sun yellow"')
    ap.add_argument("--length", type=int, default=30, help="target seconds (8-120, default 30)")
    ap.add_argument("--style", choices=STYLES, default="pixar")
    ap.add_argument("--voice", default="en-US-AndrewNeural", help="any edge-tts voice (run: edge-tts --list-voices)")
    ap.add_argument("--rate", default="+8%", help="speech speed, e.g. +15%% or -5%%")
    ap.add_argument("--provider", choices=["pollinations", "openai"], default="pollinations", help="image generator")
    ap.add_argument("--auto", type=int, metavar="N", help="let Claude invent N fresh topics and make them all")
    ap.add_argument("--queue", metavar="FILE", help="text file with one topic per line")
    ap.add_argument("--niche", default="science and everyday 'why' questions", help="used with --auto")
    ap.add_argument("--music", help="music file or folder (default: ./music if it exists)")
    ap.add_argument("--font", default="Arial", help="caption font name installed on your system")
    ap.add_argument("--out", default="output")
    ap.add_argument("--mock", action="store_true", help="test run with placeholder art/voice, no API keys")
    ap.add_argument("--keep", action="store_true", help="keep temp work files for debugging")
    args = ap.parse_args()
    args.length = max(8, min(120, args.length))

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        sys.exit("ffmpeg/ffprobe not found. Install ffmpeg first (https://ffmpeg.org/download.html).")
    if not args.mock:
        if not os.getenv("ANTHROPIC_API_KEY"):
            sys.exit("Set ANTHROPIC_API_KEY (in your environment or a .env file), or try --mock first.")
        if args.provider == "openai" and not os.getenv("OPENAI_API_KEY"):
            sys.exit("Set OPENAI_API_KEY to use --provider openai.")

    out_dir = Path(args.out)
    used_file = out_dir / "used_topics.json"
    used = json.loads(used_file.read_text()) if used_file.exists() else []

    if args.auto:
        topics = random.sample(MOCK_TOPICS, min(args.auto, 3)) if args.mock else suggest_topics(args.auto, args.niche, used)
    elif args.queue:
        queue = [t.strip() for t in Path(args.queue).read_text(encoding="utf-8").splitlines()]
        topics = [t for t in queue if t and not t.startswith("#") and t not in used]
    elif args.topic:
        topics = [args.topic]
    else:
        ap.error("give a topic, or use --auto N / --queue FILE")

    failed = 0
    for topic in topics:
        try:
            make_reel(topic, args, out_dir)
            used.append(topic)
            used_file.parent.mkdir(parents=True, exist_ok=True)
            used_file.write_text(json.dumps(used, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            failed += 1
            log(f"!! failed on '{topic}': {e}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
