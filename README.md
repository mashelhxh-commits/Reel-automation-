# reel_factory

Topic in, finished 1080x1920 MP4 out: hook, voiceover, AI-illustrated scenes
starring one recurring character, camera motion, word-by-word captions, music.

## Setup (5 minutes)
1. Install Python 3.10+ and ffmpeg (`brew install ffmpeg` / `sudo apt install ffmpeg` / ffmpeg.org on Windows).
2. `pip install -r requirements.txt`
3. Create a file named `.env` next to the script containing `ANTHROPIC_API_KEY=your-key-here` (optional extras: `OPENAI_API_KEY=...` for `--provider openai`, `CLAUDE_MODEL=...`, `IMAGE_MODEL=...`).
4. Smoke test with no keys: `python reel_factory.py "test" --mock`

## Make videos
```
python reel_factory.py "why is the sun yellow" --length 30
python reel_factory.py "how does the sun keep rising" --length 45 --style anime
python reel_factory.py --auto 5 --length 30 --niche "space facts"     # Claude invents 5 topics
python reel_factory.py --queue topics.txt                              # one topic per line, done ones are skipped
```
Each run writes `output/<topic>_<time>.mp4`, a `.txt` with caption + hashtags to paste, and a `.json` with the script.

| Option | What it does |
|---|---|
| `--length N` | Target seconds, 8-120. Scene count and word count scale to it. |
| `--style` | `pixar` (default), `anime`, `clay`, `flat` |
| `--voice` | Any edge-tts voice, e.g. `en-US-AriaNeural`, `en-GB-RyanNeural` (list: `edge-tts --list-voices`) |
| `--rate` | Speech speed, e.g. `+15%`. If the video runs long/short vs. target, nudge this. |
| `--provider` | `pollinations` (free, no key) or `openai` (better characters, paid; set `OPENAI_API_KEY`) |
| `--music` | A file, or a folder (default `./music`). Drop royalty-free tracks there; one is picked at random and ducked under the voice. |
| `--font` | Caption font installed on your machine (default Arial) |

## Run it on autopilot
Daily at 9am (Mac/Linux `crontab -e`):
```
0 9 * * * cd /path/to/reel_factory && /usr/bin/python3 reel_factory.py --auto 2 --length 30 >> factory.log 2>&1
```
On Windows use Task Scheduler with the same command. Topics already made are remembered in `output/used_topics.json`.

## Tips for better results
- Character consistency comes from one shared character description plus a fixed image seed per video. For the strongest consistency use `--provider openai`.
- Image failures are retried; if a scene still fails it reuses the neighbouring image so the video still finishes.
- Cost per 30s video: roughly 1 Claude call + 7 images. Pollinations + edge-tts are free; OpenAI images cost per image.

## Upgrading to true animated characters
This version animates still art with camera moves, which is how most faceless reels are made. To make the characters themselves move, add an image-to-video step (Runway, Kling, Luma, Veo or fal.ai) between "generate image" and `scene_clip()` in `make_reel()`; it is the one function that turns a scene image into a clip. Expect higher cost and render time per scene.
