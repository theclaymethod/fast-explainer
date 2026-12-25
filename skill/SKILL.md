---
name: fast-explainer
description: Make a fast, voiced, square explainer video (phone first, built for 2.5x viewers) from a JSON deck of templated motion cards. Use for digests, ship summaries, launch recaps, "explain this in 25 seconds", or any request for a quick explainer video.
---

# fast-explainer

One JSON deck in, one finished MP4 out. Two tool calls: write the deck, run the render.
The CLI does voice, timing, motion, sound, loudness and checks. Do not write ffmpeg or HTML.

## Do this

1. Write `deck.json` (schema below). Use real screenshots and clips only. Never fake proof.
2. Run `fast-explainer render deck.json -o out.mp4`
3. Read the 4-line receipt. `ok=1` means done. On `ok=0` or an error, fix the named card and rerun.

Forgot a field? `fast-explainer templates` prints the schema. `fast-explainer validate deck.json` checks without rendering (1 second).

## Deck

```json
{
  "voice": {"name": "af_heart"},
  "cards": [
    {"type": "hook", "kicker": "Dec 24 digest", "text": "Five launches. *One day.*", "voice": "Five launches shipped in one day."},
    {"type": "proof", "media": "shots/site.png", "badge": "LIVE", "headline": "Site, *60fps shaders*", "voice": "The new site is live with sixty F P S shaders."},
    {"type": "delta", "before": 29.3, "after": 25.5, "unit": "KB", "sub": "CSS, gzipped", "voice": "C S S dropped to twenty five kilobytes."},
    {"type": "flag", "label": "Caveat", "text": "v4 only *ties copy-forward.*", "voice": "Honest caveat, v four only ties the baseline."},
    {"type": "stamp", "title": "Shipped Dec 24", "items": [{"text": "Site", "state": "LIVE"}, {"text": "Context v2", "state": "DONE"}, {"text": "Clarity v4", "state": "DONE"}], "voice": "Three shipped, all verified."}
  ]
}
```

Every card: `type`, `voice` (5 to 9 spoken words, it sets the card length), optional `"enter": "wipe"` when the topic changes. `*stars*` highlight a phrase. `?` means optional.

| type | when | fields |
|---|---|---|
| hook | open with the thesis | text<=6w kicker? |
| delta | one metric moved | before after sub<=3w unit? chip? |
| proof | show the real thing | media headline<=5w badge? start? speed? crop? pan_to? fill? loupe? box? |
| split | A against B | a{media,label} b{media,label} winner:a\|b layout:rows\|cols? |
| rank | name the winner | title<=4w bars[3-4]{label<=2w,value} winner:max\|min |
| flow | how it works | nodes[2-3]<=2w title? |
| code | command or code | lines[2-4]<=30ch highlight:n title? |
| timeline | place in a sequence | steps[3-4]<=3w active:n title? |
| callout | one insight or stat | text<=8w stat? source<=3w? |
| matrix | coverage grid | cols[2-3]<=2w rows[2-3]{label<=2w,cells[ok\|warn\|bad\|off]} title? |
| flag | caveat or decision | text<=10w label? choices[]? chosen? |
| stamp | close, what shipped | items[3-5]{text<=3w,state:LIVE\|DONE} title? |

Media: mp4 or image, path relative to the deck. Video: `start` seconds, `speed`. Image: `crop [x,y,width]` px, `pan_to [x,y]`. `loupe {from:[x,y], at:[x,y], size, zoom}` and `box {rect:[x,y,w,h], label}` use 0 to 1 coordinates of the media.

## Writing rules

- 10 to 14 cards, 22 to 28 seconds. Open with `hook`, close with `stamp`.
- One idea per card. Pick the template by purpose, not looks.
- At least a third of cards are `proof` or `split` with real media.
- On-card text is a label, not a sentence. The voice carries the sentence.
- Voice: plain spoken words. Spell out what must be read aloud ("v four", "C S S", "sixty").
- Put the number on screen and say it. Include one `flag` when there is a real caveat.
- Never use em dashes or the color #00ffff. The validator rejects both.

## Render

```
fast-explainer render deck.json -o out.mp4 [--aspect 1:1|9:16|16:9] [--speed 1.75] [--voice kokoro|say]
```

Defaults: 1080x1080, Kokoro voice at 1.75x, 60fps, speech at -14 LUFS over a quiet pulse bed, frame 0 already has content. A contact sheet lands next to the MP4 as `out-contact.png`; look at it once before you share.

Receipt:

```
ok=1 mp4=... contact=...
video=1080x1080@60 h264-high yuv420p seconds=25.1 cards=14 bytes=...
audio=lufs:-14.0 peak:-1.5 voice=kokoro:af_heart tempo=1.65 wpm=289 cached=14/14
checks=decode:0 black:0 render_s=13.9
```

Good: `ok=1`, lufs within 0.5 of -14, `decode:0`, `black:0`. If `voice=say:...` shows, Kokoro was missing and the macOS voice filled in; the video is still valid.

Other flags: `--contact path`, `--specimen path` (labelled sheet, one cell per card), `-v` (timing table).

## Errors

Errors name the card and the fix, for example `card 4 (proof): headline has 7 words, cap is 5`. Shorten the text, or the voice line when a card runs past its time budget, then rerun. Voice lines are cached, so reruns take about 13 seconds.

Engine and setup notes: `~/dev/explainer-cards/README.md`
