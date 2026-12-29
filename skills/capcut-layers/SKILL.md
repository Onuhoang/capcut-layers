---
name: capcut-layers
description: Make a new, editable CapCut desktop project from a video, subtitles, music, or an edit plan, with every clip, text, caption and sound on its own track. Use when someone asks to put an edit in CapCut, make a CapCut project or draft, add editable captions from an SRT, or split a finished video into layers. Not for changing a CapCut project that already exists.
---

# CapCut Layers

The tool is `scripts/capcut_layers.py` in this skill's folder. It needs Python 3.9+ and FFmpeg, and nothing is uploaded.

1. Run `python scripts/capcut_layers.py doctor` once. If a line says FIX, tell the user what it says and stop.
2. Pick the way in:
   - **One finished video:** `python scripts/capcut_layers.py video clip.mp4 --srt words.srt --music song.mp3 --split --name "My edit"`. All options are optional. `--split` cuts wherever the shot changes.
   - **Separate pieces:** write a `plan.json` (below), run `check plan.json`, fix what it reports, then `build plan.json`.
   - **Just trying it:** `demo`.
3. Tell the user the project name and the track list the tool printed, pass on every `note:` line, and say to restart CapCut if it was open.

## Rules

- It only adds new projects. If the name is taken, choose another name. Never delete or edit a project to make room.
- Say plainly what can't be recovered: a finished video is one flat picture. Text, logos and effects already burned into it stay burned in, and mixed sound stays mixed. Only separate files become separate layers.
- Never invent caption text. Use the user's subtitles or a real transcript.
- Opening in CapCut is the real check. Ask the user to look; don't claim it looks right.

## plan.json

Times are seconds, places are pixels from the top left, and tracks go from bottom layer to top. File paths are relative to the plan.

```json
{
  "name": "My edit",
  "size": [1080, 1920],
  "fps": 30,
  "tracks": [
    { "name": "Main", "type": "video", "clips": [
      { "file": "a.mp4", "at": 0, "from": 2.5, "for": 4 },
      { "file": "b.mp4", "at": 4, "speed": 1.5, "volume": 0.4 } ] },
    { "name": "Logo", "type": "video", "clips": [
      { "file": "logo.png", "at": 1, "for": 2, "box": [390, 200, 300, 300] } ] },
    { "name": "Title", "type": "text", "clips": [
      { "text": "Wait for it", "at": 0, "for": 2, "y": 380, "size": 110, "color": "#ffffff", "outline": "#000000" } ] },
    { "name": "Captions", "type": "captions", "srt": "words.srt", "style": { "size": 64, "outline": "#000000" } },
    { "name": "Music", "type": "audio", "clips": [
      { "file": "song.mp3", "volume_db": -14, "fade_out": 1.5 } ] }
  ]
}
```

| Clip | Fields |
| --- | --- |
| All | `at` start on the timeline, `for` length |
| Video and pictures | `file`, `from`, `speed`, `volume` or `volume_db`, `mute`, `box` [left, top, width, height], `fit` cover or contain, `zoom`, `rotation`, `opacity`, `flip` |
| Audio | `file`, `from`, `speed`, `volume` or `volume_db`, `mute`, `fade_in`, `fade_out` |
| Text and captions | `text`, `x` and `y` centre, `size`, `color`, `outline`, `outline_width`, `font` (a font file), `align`, `max_width`, `rotation`, `opacity` |

A track's `style` gives every clip on it the same defaults. Clips that overlap on one track move to an extra track by themselves.
