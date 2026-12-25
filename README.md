# explainer-cards

Engine behind the `fast-explainer` CLI and skill. A JSON deck of templated motion cards goes in; a voiced, loudness-normalized 60fps MP4 comes out, built for a phone at 2.5x.

Specimen of all 12 cards: `card_suite_v2_specimen_square.png`.

## Use

```
fast-explainer templates                      # schema cheatsheet, about 250 tokens
fast-explainer validate deck.json             # check without rendering
fast-explainer render deck.json -o out.mp4    # 1080x1080, Kokoro voice
```

`~/.local/bin/fast-explainer` is a two-line wrapper around `python3 render_deck.py`.

Render flags: `--aspect 1:1|9:16|16:9` (default `1:1`), `--speed` (speech tempo, default 1.75), `--voice kokoro|say`, `--contact path`, `--specimen path`, `--work dir` (keep intermediates), `-v` (timing table and stage timers).

Receipt, four lines, stable keys:

```
ok=1 mp4=... contact=...
video=1080x1080@60 h264-high yuv420p seconds=25.1 cards=14 bytes=7714718
audio=lufs:-14.0 peak:-1.5 voice=kokoro:af_heart tempo=1.65 wpm=289 cached=14/14
checks=decode:0 black:0 render_s=13.9
```

## Cards

| type | purpose | seconds | motion |
|---|---|---|---|
| hook | state the thesis | 1.2 to 1.6 | word pop, highlight sweep |
| delta | one metric moves | 1.6 to 2.2 | number ticker, drawn arrow |
| proof | show the real thing | 2.0 to 2.8 | loupe, box callout, pan |
| split | A against B | 2.0 to 2.8 | reveal wipe, winner slam |
| rank | name the winner | 1.8 to 2.4 | bars race, winner sweep |
| flow | how it works | 1.8 to 2.2 | nodes pop, arrows draw |
| code | command or code | 1.8 to 2.6 | lines type, one line sweeps |
| timeline | place in a sequence | 1.8 to 2.4 | steps light up in order |
| callout | one insight or stat | 1.4 to 2.2 | stat ticks, phrase sweeps |
| matrix | coverage at a glance | 1.8 to 2.4 | cells pop in reading order |
| flag | caveat or decision | 1.4 to 2.0 | word pop, choice fill |
| stamp | what shipped | 1.5 to 2.0 | rapid-fire stamp slams |

Field list: `fast-explainer templates`. Authoring rules: the skill at `~/.agents/skills/fast-explainer/SKILL.md`. Example decks: `decks/specimen.json` (all 12, fixed `seconds`, no voice) and `decks/dec24-ship-digest.json` (14 cards, voiced).

Deck level keys: `aspect`, `voice {name, tempo, engine}`. A card with a `voice` line is timed to its speech plus an 80 ms snap; a card without one needs `seconds`.

## How it works

1. `validate` checks fields, word caps, media paths, time budgets and banned tokens (em dash, the cyan hex).
2. Voice: Kokoro ONNX (`kokoro_tts.py`, run in `.venv`) synthesizes every line in two parallel batches. Each line gets silences over 60 ms trimmed and `atempo` applied, then is cached at `~/.cache/fast-explainer/voice/` keyed by text, voice and tempo. If Kokoro is missing or fails, macOS `say` takes over and the receipt says so.
3. Picture: each card is an HTML page with paused CSS animations. Headless Chrome, driven over the DevTools Protocol with a stdlib websocket client, seeks and captures frames. Media cards composite real clips or stills under the card with ffmpeg. Segments are encoded once at final quality and joined with stream copy.
4. Sound: a percussive score is generated from each card's motion cues, mixed at -26 LUFS under speech at -14 LUFS, and the mix is normalized to -14 LUFS.
5. Checks: one decode pass counts decode errors and black runs and measures loudness. Any failure sets `ok=0`.

Frame 0 always has content: every card starts 50 ms into its own motion.

## Setup

Needs `python3`, `ffmpeg`, Google Chrome. Kokoro is optional:

```
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python kokoro-onnx soundfile
mkdir -p models && cd models
curl -LO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
curl -LO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

## Speed

Measured on the 14-card square digest: about 13 s with voice lines cached, about 23 s on the first render of new lines (Kokoro synthesis dominates). `9:16` and `16:9` take about 19 s cached.
