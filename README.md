# CapCut Layers

**A CapCut plugin for Claude.** Give Claude a video, subtitles and music. Get back a CapCut project where every piece is still editable.

![Illustration: a flat MP4 export compared with the same pieces as separate CapCut tracks](docs/layers.svg)

AI tools hand you a finished MP4. If one caption is wrong, you start over. This builds a CapCut timeline from the pieces instead, so you can fix the last 10% by hand.

- **Real captions.** An SRT becomes CapCut captions with word timing, not pictures of text.
- **Separate tracks** for clips, pictures, text, captions, music and sound.
- **Splits a finished video** wherever the shot changes.
- **Your projects are safe.** It only adds new projects. It never opens, changes or deletes one you have.
- **Private.** It runs on your computer and uploads nothing.

## Install

In Claude Code:

```
/plugin marketplace add Onuhoang/capcut-layers
/plugin install capcut-layers@capcut-layers
```

You also need CapCut desktop, Python 3.9+ and FFmpeg (`winget install Gyan.FFmpeg` or `brew install ffmpeg`).

Then just ask:

> Make a CapCut project from edit.mp4 with words.srt as captions and song.mp3 underneath. Split it at every cut.

## Without Claude

```
cd skills/capcut-layers/scripts
python capcut_layers.py doctor
python capcut_layers.py demo
python capcut_layers.py video edit.mp4 --srt words.srt --music song.mp3 --split
```

For full control, describe the edit in a small `plan.json` and run `build plan.json`. The format is in [SKILL.md](skills/capcut-layers/SKILL.md).

## What it can't do

- Pull apart what is already baked into a video. Burned-in text, logos, effects and mixed sound stay in the clip.
- Add CapCut effects, transitions, stickers or templates.
- Edit an existing project. [capcut-cli](https://github.com/renezander030/capcut-cli) does that well.

## Tested on

| | Status |
| --- | --- |
| Windows 11 | Automated tests pass. Written against the project format of CapCut 10.1 |
| Mac | Written, not tested. Please report how it goes |

CapCut can change its project format in any update. If a project won't open, open an issue with your CapCut version.

Tests: `python -m unittest discover -s tests`

---

Free and open source under the [MIT license](LICENSE).

Unofficial. Not made, sponsored or endorsed by CapCut, ByteDance or Anthropic. CapCut is a trademark of ByteDance Ltd. and is named here only to say what this works with.
