#!/usr/bin/env python3
"""CapCut Layers: make a real, editable CapCut project from a simple plan.

  python capcut_layers.py doctor                         is everything ready on this computer?
  python capcut_layers.py video clip.mp4 [options]       one finished video -> cut pieces + captions + music
        --srt FILE     subtitles, as real CapCut captions      --music FILE   music on its own track
        --split        cut the video wherever the shot changes --name NAME    project name
  python capcut_layers.py check plan.json                look for mistakes, write nothing
  python capcut_layers.py build plan.json                make the project
  python capcut_layers.py demo                           a small sample project to try
  python capcut_layers.py list                           your CapCut projects

Options for all: --drafts DIR (CapCut's project folder), --link (use media where it is instead of copying it in).

It only ever ADDS a new project. It never opens, changes, replaces or deletes one you already have.
Needs Python 3.9+ and FFmpeg. Nothing is uploaded. Unofficial: not made or endorsed by CapCut or Anthropic."""
import argparse, copy, json, os, re, shutil, subprocess, sys, tempfile, time, uuid
from pathlib import Path

__version__ = "0.1.0"
BLANK = json.loads((Path(__file__).with_name("capcut_blank.json")).read_text(encoding="utf-8"))
SECOND = 1_000_000                      # CapCut counts in microseconds
KINDS = ("video", "text", "captions", "audio")
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
PX_PER_SIZE = 6.15                      # one step of CapCut text size, in pixels, on a 1080 px wide canvas


class PlanError(Exception):
    """Something the user can fix. Shown as plain text, without a traceback."""


# ------------------------------------------------------------------ this computer
def draft_folders():
    """Places CapCut may keep its projects, most likely first."""
    if sys.platform == "darwin":
        return [Path.home() / "Movies/CapCut/User Data/Projects/com.lveditor.draft"]
    data = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "CapCut/User Data"
    found = []
    try:                                # the folder picked in CapCut > Settings > Project
        text = (data / "Config/globalSetting").read_text(encoding="utf-8", errors="replace")
        hit = re.search(r"^currentCustomDraftPath=(.+)$", text, re.M)
        if hit:
            found.append(Path(hit[1].strip().strip('"').replace("\\\\", "\\")))
    except OSError:
        pass
    return found + [data / "Projects/com.lveditor.draft"]


def drafts_dir(chosen=None):
    options = [Path(chosen)] if chosen else draft_folders()
    for folder in options:
        if folder.is_dir():
            return folder.resolve()
    raise PlanError("CapCut's project folder was not found. Install and open CapCut desktop once, or pass --drafts with the "
                    "folder shown in CapCut > Settings > Project.\nLooked in: " + ", ".join(map(str, options)))


def tool(name):
    path = shutil.which(name)
    if not path:
        raise PlanError(f"{name} was not found. Install FFmpeg (Windows: winget install Gyan.FFmpeg, Mac: brew install ffmpeg), "
                        "then open a new terminal.")
    return path


def capcut_font():
    """CapCut's own default font on this computer, or '' to let CapCut choose."""
    apps = Path(os.environ.get("LOCALAPPDATA", "")) / "CapCut/Apps"
    fonts = sorted(apps.glob("*/Resources/Font/SystemFont/en.ttf"), key=lambda p: p.stat().st_mtime) if apps.is_dir() else []
    return fonts[-1].as_posix() if fonts else ""


def media_info(path, cache={}):
    key = str(path)
    if key not in cache:
        run = subprocess.run([tool("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", key],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        if run.returncode:
            raise PlanError(f"can't read {path.name}: {run.stderr.strip()[:200] or 'not a media file'}")
        data = json.loads(run.stdout)
        streams = data.get("streams", [])
        cover = lambda s: (s.get("disposition") or {}).get("attached_pic")
        picture = next((s for s in streams if s.get("codec_type") == "video" and not cover(s)), None)
        width, height = (int(picture.get("width", 0)), int(picture.get("height", 0))) if picture else (0, 0)
        if picture:
            turns = [picture.get("tags", {}).get("rotate")] + [d.get("rotation") for d in picture.get("side_data_list", [])]
            if any(t is not None and int(float(t)) % 180 for t in turns):
                width, height = height, width
        cache[key] = {"seconds": float(data.get("format", {}).get("duration") or 0), "width": width, "height": height,
                      "picture": bool(picture), "sound": any(s.get("codec_type") == "audio" for s in streams)}
    return cache[key]


# ------------------------------------------------------------------ small helpers
def new_id():
    return str(uuid.uuid4()).upper()


def color(value, what="color"):
    text = str(value).lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        raise PlanError(f"{what} should look like #ffcc00, not {value!r}")
    return "#" + text.lower(), [round(int(text[i:i + 2], 16) / 255, 4) for i in (0, 2, 4)]


def number(clip, key, default=None, low=None):
    value = clip.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) == float("inf"):
        raise PlanError(f'"{key}" should be a number, not {value!r}')
    if low is not None and value < low:
        raise PlanError(f'"{key}" can\'t be below {low}')
    return float(value)


def read_srt(path):
    """[(start, end, text)] from an .srt or .vtt file."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="strict").replace("\r\n", "\n")
    stamp = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
    secs = lambda h, m, s, ms: int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            hit = re.match(rf"\s*{stamp}\s*-->\s*{stamp}", line)
            if hit:
                words = re.sub(r"<[^>]+>|\{\\[^}]*\}", "", "\n".join(lines[i + 1:])).strip()
                start, end = secs(*hit.groups()[:4]), secs(*hit.groups()[4:])
                if words and end > start:
                    cues.append((start, end, words))
                break
    if not cues:
        raise PlanError(f"no subtitles found in {Path(path).name}")
    return cues


def shot_changes(path, sensitivity=0.3):
    """Seconds where the picture jumps to a new shot."""
    run = subprocess.run([tool("ffmpeg"), "-hide_banner", "-nostdin", "-i", str(path), "-an", "-vf",
                          f"scale=320:-2,select='gt(scene,{sensitivity})',showinfo", "-f", "null", "-"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if run.returncode:
        raise PlanError(f"FFmpeg could not read {Path(path).name}: {run.stderr.strip()[-200:]}")
    return [float(t) for t in re.findall(r"showinfo.*?pts_time:\s*([\d.]+)", run.stderr)]


# ------------------------------------------------------------------ the project
class Project:
    def __init__(self, plan, base, drafts, link=False):
        if not isinstance(plan, dict):
            raise PlanError("the plan should be a JSON object with a name and tracks")
        self.plan, self.base, self.link = plan, Path(base), link
        self.name = str(plan.get("name") or "").strip()
        if not self.name or re.search(r'[\\/:*?"<>|\x00-\x1f]', self.name) or self.name.endswith(".") or len(self.name) > 100:
            raise PlanError('the plan needs a "name" that works as a folder name (no \\ / : * ? " < > | or final dot)')
        size = plan.get("size", [1080, 1920])
        if not (isinstance(size, list) and len(size) == 2 and all(isinstance(n, int) and 16 <= n <= 8192 for n in size)):
            raise PlanError('"size" should be two whole numbers like [1080, 1920]')
        self.width, self.height = size
        self.fps = number(plan, "fps", 30, 1)
        self.folder = Path(drafts) / self.name
        if self.folder.exists():
            raise PlanError(f'you already have a CapCut project called "{self.name}". Pick a new name; existing projects are never touched.')
        self.media, self.shelf, self.warnings, self.tracks = {}, {}, [], []
        self.doc = copy.deepcopy(BLANK["draft"])
        self.stuff = self.doc["materials"]
        self.end = 0
        self.caption_job = uuid.uuid4().hex[:24] + "_8_0"

    # -- time and place
    def snap(self, seconds):
        """Seconds -> microseconds, on a whole frame."""
        return round(round(seconds * self.fps) * SECOND / self.fps)

    def position(self, x, y):
        return {"x": round(2 * x / self.width - 1, 6), "y": round(1 - 2 * y / self.height, 6)}

    def frame(self, clip, wide, tall):
        """Scale and centre for a picture. CapCut's scale 1.0 is the whole picture fitted inside the canvas."""
        box = clip.get("box") or [0, 0, self.width, self.height]
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(n, (int, float)) for n in box) and box[2] > 0 and box[3] > 0):
            raise PlanError('"box" should be [left, top, width, height] in pixels')
        fit = clip.get("fit", "contain" if clip.get("box") else "cover")
        if fit not in ("cover", "contain"):
            raise PlanError('"fit" should be "cover" or "contain"')
        pick = max if fit == "cover" else min
        whole = min(self.width / wide, self.height / tall)
        if fit == "cover" and clip.get("box") and abs(box[2] / box[3] - wide / tall) > 0.02:
            self.warnings.append(f'{clip.get("file")}: "cover" fills the box but CapCut shows the parts that stick out. Crop the file first if that matters.')
        return pick(box[2] / wide, box[3] / tall) / whole * number(clip, "zoom", 1, 0.01), box[0] + box[2] / 2, box[1] + box[3] / 2

    # -- files
    def find(self, name):
        if not isinstance(name, str) or not name:
            raise PlanError('this clip needs a "file"')
        path = Path(os.path.expanduser(name))
        path = (path if path.is_absolute() else self.base / path).resolve()
        if not path.is_file():
            raise PlanError(f"file not found: {path}")
        return path

    def place_of(self, path):
        """Where the finished project will find this file."""
        if self.link:
            return path.as_posix()
        if path not in self.media:
            taken, name, n = {v.lower() for v in self.media.values()}, path.name, 2
            while name.lower() in taken:
                name, n = f"{path.stem} ({n}){path.suffix}", n + 1
            self.media[path] = name
        return (self.folder / "Media" / self.media[path]).as_posix()

    def remember(self, path, kind, info, length, material):
        """List the file in CapCut's media panel, once."""
        if path in self.shelf:
            return
        now = time.time()
        self.shelf[path] = {"ai_group_type": "", "create_time": int(now), "duration": length, "enter_from": 0, "extra_info": path.name,
                            "file_Path": material["path"], "height": info["height"], "id": str(uuid.uuid4()), "import_time": int(now),
                            "import_time_ms": int(now * SECOND), "item_source": 1, "material_color_tag": "", "md5": "", "metetype": kind,
                            "roughcut_time_range": {"duration": length, "start": 0}, "sub_time_range": {"duration": -1, "start": -1},
                            "type": 0, "width": info["width"]}

    # -- pieces
    def helper(self, kind, **changes):
        item = copy.deepcopy(BLANK["helpers"][kind])
        item.update(changes, id=new_id())
        self.stuff[kind].append(item)
        return item["id"]

    def segment(self, base, material, start, stop, helpers, **changes):
        piece = copy.deepcopy(BLANK[base])
        piece.update(id=new_id(), material_id=material["id"], extra_material_refs=helpers,
                     target_timerange={"start": start, "duration": stop - start}, **changes)
        return piece

    def look(self, x, y, scale=1.0, clip=None):
        clip = clip or {}
        return {"scale": {"x": round(scale, 6), "y": round(scale, 6)}, "rotation": number(clip, "rotation", 0), "rotation3d": [],
                "transform": self.position(x, y), "flip": {"vertical": False, "horizontal": bool(clip.get("flip"))},
                "alpha": min(1.0, number(clip, "opacity", 1, 0))}

    def loudness(self, clip):
        if clip.get("mute"):
            return 0.0
        level = 10 ** (number(clip, "volume_db") / 20) if clip.get("volume_db") is not None else number(clip, "volume", 1, 0)
        return min(10.0, level)         # CapCut's slider stops at +20 dB

    def timing(self, clip, available):
        """Start/stop on the timeline, start in the file, and speed. Never asks for more than the file has."""
        at, begin, speed = number(clip, "at", 0, 0), number(clip, "from", 0, 0), number(clip, "speed", 1, 0.01)
        length = number(clip, "for", low=0)
        if available is None:
            length = 3.0 if length is None else length
        else:
            room = (available - begin) / speed
            if room <= 0:
                raise PlanError(f'"from" is past the end of {clip["file"]} ({available:.2f} s long)')
            if length is not None and length > room + 1.5 / self.fps:
                self.warnings.append(f'{clip["file"]}: asked for {length:.2f} s but only {room:.2f} s are left, so it ends early')
            length = room if length is None else min(length, room)
        start, stop = self.snap(at), self.snap(at + length)
        if available is not None and (stop - start) * speed > (available - begin) * SECOND + 1:
            stop = start + int((available - begin) * SECOND / speed)
        if stop <= start:
            raise PlanError(f"a clip at {at:.2f} s is shorter than one frame")
        return start, stop, int(begin * SECOND), speed

    def video_clip(self, clip):
        path = self.find(clip.get("file"))
        info, still = media_info(path), path.suffix.lower() in PICTURES
        if not info["picture"] or not info["width"]:
            raise PlanError(f"{path.name} has no picture. Put sound on an audio track")
        start, stop, begin, speed = self.timing(clip, None if still else info["seconds"])
        if still:
            begin, speed = 0, 1.0
        length = 10800 * SECOND if still else int(info["seconds"] * SECOND)
        material = copy.deepcopy(BLANK["video"])
        material.update(id=new_id(), unique_id=uuid.uuid4().hex, type="photo" if still else "video", path=self.place_of(path), material_name=path.name,
                        width=info["width"], height=info["height"], duration=length, has_audio=info["sound"] and not still)
        self.remember(path, material["type"], info, 5 * SECOND if still else length, material)
        material["local_material_id"] = self.shelf[path]["id"]
        self.stuff["videos"].append(material)
        scale, x, y = self.frame(clip, info["width"], info["height"])
        level = self.loudness(clip)
        helpers = [self.helper("speeds", speed=speed)] + [self.helper(k) for k in (
            "placeholder_infos", "canvases", "material_animations", "sound_channel_mappings", "material_colors", "loudnesses", "vocal_separations")]
        return self.segment("segment_picture", material, start, stop, helpers, clip=self.look(x, y, scale, clip), speed=speed, volume=level,
                            last_nonzero_volume=level or 1.0, source_timerange={"start": begin, "duration": round((stop - start) * speed)})

    def audio_clip(self, clip):
        path = self.find(clip.get("file"))
        info = media_info(path)
        if not info["sound"]:
            raise PlanError(f"{path.name} has no sound")
        start, stop, begin, speed = self.timing(clip, info["seconds"])
        material = copy.deepcopy(BLANK["audio"])
        material.update(id=new_id(), unique_id=uuid.uuid4().hex, name=path.name, path=self.place_of(path), duration=int(info["seconds"] * SECOND),
                        music_id=str(uuid.uuid4()))
        self.remember(path, "music", {"width": 0, "height": 0}, material["duration"], material)
        material["local_material_id"] = self.shelf[path]["id"]
        self.stuff["audios"].append(material)
        level, half = self.loudness(clip), (stop - start) // 2
        fades = {f"fade_{way}_duration": min(half, int(number(clip, f"fade_{way}", 0, 0) * SECOND)) for way in ("in", "out")}
        helpers = [self.helper("speeds", speed=speed), self.helper("placeholder_infos"), self.helper("audio_fades", **fades)] + [
            self.helper(k) for k in ("beats", "sound_channel_mappings", "vocal_separations")]
        return self.segment("segment_audio", material, start, stop, helpers, speed=speed, volume=level, last_nonzero_volume=level or 1.0,
                            source_timerange={"start": begin, "duration": round((stop - start) * speed)})

    def text_clip(self, clip, caption=False):
        words = str(clip.get("text") or "").strip()
        if not words:
            raise PlanError('this clip needs some "text"')
        start, stop, _, _ = self.timing(clip, None)
        pixels = number(clip, "size", 64 if caption else 90, 1)
        size = round(pixels / (PX_PER_SIZE * self.width / 1080), 2)
        fill_hex, fill = color(clip.get("color", "#ffffff"))
        font = self.find(clip["font"]).as_posix() if clip.get("font") else capcut_font()
        style = {"range": [0, len(words.encode("utf-16-le")) // 2], "size": size, "font": {"id": "", "path": font},
                 "fill": {"content": {"render_type": "solid", "solid": {"color": fill}}}}
        material = copy.deepcopy(BLANK["text"])
        align = {"left": 0, "center": 1, "right": 2}.get(clip.get("align", "center"))
        if align is None:
            raise PlanError('"align" should be left, center or right')
        material.update(id=new_id(), type="subtitle" if caption else "text", font_size=size, font_path=font, text_color=fill_hex, alignment=align,
                        line_max_width=round(min(1.0, max(0.1, number(clip, "max_width", self.width * 0.86) / self.width)), 4))
        if clip.get("outline"):
            edge_hex, edge = color(clip["outline"], "outline")
            thick = round(number(clip, "outline_width", pixels * 0.08, 0) / pixels, 4)
            style["strokes"] = [{"width": thick, "content": {"render_type": "solid", "solid": {"color": edge}}}]
            material.update(border_color=edge_hex, border_width=thick)
        material["content"] = json.dumps({"text": words, "styles": [style]}, ensure_ascii=False, separators=(",", ":"))
        if caption:                     # what makes CapCut list it in its Captions panel
            material.update(base_content=material["content"], recognize_text=words, recognize_task_id=self.caption_job, group_id="captions_" + self.caption_job[:12],
                            add_type=1, operation_type=2, words=self.word_times(words, (stop - start) // 1000), subtitle_keywords={"range": []})
        self.stuff["texts"].append(material)
        where = self.look(number(clip, "x", self.width / 2), number(clip, "y", self.height * (0.75 if caption else 0.2)), 1.0, clip)
        return self.segment("segment_text", material, start, stop, [self.helper("material_animations")], clip=where)

    @staticmethod
    def word_times(words, millis):
        """Share a caption's time between its words by their length."""
        parts = re.findall(r"\S+|\s+", words)
        weight = [0 if p.isspace() else len(p) + 1 for p in parts]
        edges, total, gone = [0], sum(weight), 0
        for w in weight:
            gone += w
            edges.append(round(millis * gone / total))
        return {"start_time": edges[:-1], "end_time": edges[1:], "text": [" " if p.isspace() else p for p in parts]}

    # -- tracks
    def add_track(self, spec, number_):
        if not isinstance(spec, dict) or spec.get("type") not in KINDS:
            raise PlanError(f"track {number_} needs a type: {', '.join(KINDS)}")
        kind, name = spec["type"], str(spec.get("name") or f"{spec['type'].title()} {number_}")
        clips = list(spec.get("clips") or [])
        if spec.get("srt"):
            if kind != "captions":
                raise PlanError(f'track "{name}": "srt" only works on a captions track')
            clips += [{"at": a, "for": b - a, "text": t} for a, b, t in read_srt(self.find(spec["srt"]))]
        if not clips:
            raise PlanError(f'track "{name}" has no clips')
        make = {"video": self.video_clip, "audio": self.audio_clip, "text": self.text_clip, "captions": lambda c: self.text_clip(c, True)}[kind]
        pieces = []
        for i, clip in enumerate(clips, 1):
            if not isinstance(clip, dict):
                raise PlanError(f'track "{name}", clip {i}: should be an object')
            try:
                pieces.append(make({**(spec.get("style") or {}), **clip}))
            except PlanError as problem:
                raise PlanError(f'track "{name}", clip {i}: {problem}') from None
        rows = []                       # CapCut can't overlap clips on one track, so overlaps go to an extra row
        for piece in sorted(pieces, key=lambda p: p["target_timerange"]["start"]):
            span = piece["target_timerange"]
            row = next((r for r in rows if r[-1]["target_timerange"]["start"] + r[-1]["target_timerange"]["duration"] <= span["start"]), None)
            if row is None:
                rows.append([piece])
            else:
                row.append(piece)
            self.end = max(self.end, span["start"] + span["duration"])
        for n, row in enumerate(rows, 1):
            self.tracks.append((kind, name if n == 1 else f"{name} {n}", row))

    def assemble(self):
        specs = self.plan.get("tracks")
        if not isinstance(specs, list) or not specs:
            raise PlanError('the plan needs "tracks": a list, bottom layer first')
        for n, spec in enumerate(specs, 1):
            self.add_track(spec, n)
        seen = [t for t in self.tracks if t[0] != "audio"]
        if not seen or seen[0][0] != "video":
            seen.insert(0, ("video", "Main", []))      # CapCut always wants a main video track at the bottom
        texts, main_done = 0, False
        for layer, (kind, name, row) in enumerate(seen + [t for t in self.tracks if t[0] == "audio"]):
            flag = 1 if kind == "captions" else 2 if kind == "video" and main_done else 0
            main_done = main_done or kind == "video"
            for piece in row:
                piece["track_render_index"] = layer
                if kind == "video":
                    piece["render_index"] = layer
                elif kind != "audio":
                    piece["render_index"], texts = 14000 + texts, texts + 1
            self.doc["tracks"].append({"id": new_id(), "type": "text" if kind == "captions" else kind, "flag": flag, "attribute": 0, "name": name,
                                       "is_default_name": False, "track_color_tag": "", "segments": row})
        clock = 0
        for piece in self.doc["tracks"][0]["segments"]:
            if piece["target_timerange"]["start"] > clock:
                self.doc["config"]["maintrack_adsorb"] = False      # keep gaps: the magnet would close them
            clock = piece["target_timerange"]["start"] + piece["target_timerange"]["duration"]
        if any(t[0] == "captions" for t in self.tracks):
            self.doc["config"]["subtitle_taskinfo"] = [{"id": self.caption_job, "type": 10, "language": "", "content": "", "remove_invalid_task_id": "",
                                                        "ai_accurate_recognize_enable": False, "supplies_commit_id": "", "is_local_asr": False}]
        self.doc.update(id=new_id(), duration=self.end, fps=self.fps,
                        canvas_config={"ratio": "original", "width": self.width, "height": self.height, "background": None})
        return self

    # -- disk
    def files(self):
        """Every small file of the project: {path inside it: content}."""
        now, tid = int(time.time() * SECOND), self.doc["id"]
        meta = copy.deepcopy(BLANK["meta"])
        shelf = list(self.shelf.values())
        for part in meta["draft_materials"]:
            part["value"] = shelf if part["type"] == 0 else []
        meta.update(draft_id=new_id(), draft_name=self.name, draft_fold_path=self.folder.as_posix(), draft_root_path=str(self.folder.parent),
                    draft_removable_storage_device=self.folder.drive, tm_draft_create=now, tm_draft_modified=now, tm_duration=self.end,
                    draft_timeline_materials_size_=sum(p.stat().st_size for p in self.media))
        root = {"creation_time": 0, "display_name": "", "filter_type": 0, "id": "", "import_time": 0, "import_time_us": 0, "material_color_tag": "",
                "sort_sub_type": 0, "sort_type": 0, "subdraft_filter_type": 0}
        body = "draft_info.json" if sys.platform == "darwin" else "draft_content.json"
        return {
            body: self.doc, f"Timelines/{tid}/{body}": self.doc,
            "Timelines/project.json": {"config": {"color_space": -1, "hdr_vivid": False, "mixed_track_mode_on": False, "render_index_track_mode_on": False,
                                                  "use_float_render": False}, "create_time": now, "id": new_id(), "main_timeline_id": tid, "update_time": now,
                                       "version": 0, "timelines": [{"create_time": now, "id": tid, "is_marked_delete": False, "name": "Timeline 01", "update_time": now}]},
            "timeline_layout.json": {"dockItems": [{"dockIndex": 0, "ratio": 1, "timelineIds": [tid], "timelineNames": ["Timeline 01"]}], "layoutOrientation": 1},
            "draft_meta_info.json": meta,
            "draft_virtual_store.json": {"draft_materials": [], "draft_virtual_store": [
                {"type": 0, "value": [root]}, {"type": 1, "value": [{"child_id": s["id"], "parent_id": ""} for s in shelf]}, {"type": 2, "value": []}]},
            "draft_settings": f"[General]\ndraft_create_time={now // SECOND}\ndraft_last_edit_time={now // SECOND}\nreal_edit_seconds=0\nreal_edit_keys=0\n",
        }

    def save(self):
        """Write everything to a side folder first, then move it into place in one step, so a crash leaves nothing half-made."""
        parent = self.folder.parent
        work = parent.parent / f"capcut-layers-{uuid.uuid4().hex[:12]}"     # same drive, outside the project list
        work.mkdir()
        try:
            for name, content in self.files().items():
                target = work / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            for sub in ("Resources", "adjust_mask", "matting", "qr_upload", "smart_crop", "subdraft"):
                (work / sub).mkdir(exist_ok=True)
            for source, name in self.media.items():
                (work / "Media").mkdir(exist_ok=True)
                shutil.copy2(source, work / "Media" / name)
            self.cover(work / "draft_cover.jpg")
            if self.folder.exists():
                raise PlanError(f'a project called "{self.name}" appeared while this one was being made. Pick a new name.')
            os.rename(work, self.folder)
        finally:
            shutil.rmtree(work, ignore_errors=True)      # only ever our own side folder
        return self.folder

    def cover(self, target):
        first = next((p for p, s in self.shelf.items() if s["metetype"] in ("video", "photo")), None)
        if first:
            seek = [] if first.suffix.lower() in PICTURES else ["-ss", str(min(0.5, media_info(first)["seconds"] / 2))]
            subprocess.run([tool("ffmpeg"), "-nostdin", "-v", "error", "-y", *seek, "-i", str(first), "-frames:v", "1", "-vf", "scale=540:-2", str(target)],
                           capture_output=True)

    def summary(self):
        lines = [f'{self.name}: {self.end / SECOND:.1f} s, {self.width}x{self.height}, {len(self.tracks)} tracks']
        lines += [f"  {kind:8} {name}: {len(row)} clip{'s' if len(row) != 1 else ''}" for kind, name, row in self.tracks]
        return "\n".join(lines + [f"  note: {w}" for w in dict.fromkeys(self.warnings)])


# ------------------------------------------------------------------ commands
def plan_from_video(video, srt=None, music=None, split=False, name=None):
    path = Path(video).expanduser().resolve()
    if not path.is_file():
        raise PlanError(f"file not found: {path}")
    info = media_info(path)
    if not info["picture"]:
        raise PlanError(f"{path.name} has no picture")
    total, edges = info["seconds"], [0.0]
    for t in (shot_changes(path) if split else []):
        if t - edges[-1] >= 0.2 and total - t >= 0.2:
            edges.append(t)
    clips = [{"file": str(path), "at": a, "from": a, "for": b - a} for a, b in zip(edges, edges[1:] + [total])]
    even = lambda n: max(16, n - n % 2)
    plan = {"name": name or f"{path.stem[:80]} - layers", "size": [even(info["width"]), even(info["height"])],
            "tracks": [{"name": "Video", "type": "video", "clips": clips}]}
    if srt:
        scale = min(info["width"], info["height"]) / 1080
        plan["tracks"].append({"name": "Captions", "type": "captions", "srt": str(Path(srt).expanduser().resolve()),
                               "style": {"size": round(64 * scale, 1), "outline": "#000000"}})
    if music:
        plan["tracks"].append({"name": "Music", "type": "audio", "clips": [
            {"file": str(Path(music).expanduser().resolve()), "for": total, "volume_db": -14, "fade_out": 1.5}]})
    return plan, path.parent


def make_demo(folder):
    """Two moving test pictures, a tone and a small card, drawn by FFmpeg: nothing is downloaded."""
    folder, run = Path(folder), lambda *a: subprocess.run([tool("ffmpeg"), "-nostdin", "-v", "error", "-y", *a], check=True, capture_output=True)
    for name, source in (("shot one.mp4", "testsrc2=s=720x1280:r=30:d=3"), ("shot two.mp4", "mandelbrot=s=720x1280:r=30:end_scale=0.05")):
        run("-f", "lavfi", "-i", source, "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", str(folder / name))
    run("-f", "lavfi", "-i", "sine=frequency=220:duration=6", "-af", "volume=0.3", str(folder / "tone.wav"))
    run("-f", "lavfi", "-i", "gradients=s=480x270:c0=#ff5a5f:c1=#ffd166:d=1", "-frames:v", "1", str(folder / "card.png"))
    (folder / "words.srt").write_text("1\n00:00:00,200 --> 00:00:02,600\nEvery layer is separate\n\n2\n00:00:03,100 --> 00:00:05,700\nClick a caption and change it\n", encoding="utf-8")
    return {"name": "CapCut Layers demo", "size": [1080, 1920], "tracks": [
        {"name": "Shots", "type": "video", "clips": [{"file": "shot one.mp4"}, {"file": "shot two.mp4", "at": 3}]},
        {"name": "Card", "type": "video", "clips": [{"file": "card.png", "at": 1, "for": 3, "box": [290, 640, 500, 281]}]},
        {"name": "Title", "type": "text", "clips": [{"text": "MOVE ME", "for": 6, "y": 330, "size": 130, "color": "#ffd166", "outline": "#101010"}]},
        {"name": "Captions", "type": "captions", "srt": "words.srt", "style": {"outline": "#000000", "size": 70}},
        {"name": "Tone", "type": "audio", "clips": [{"file": "tone.wav", "fade_in": 0.5, "fade_out": 1}]}]}


def doctor(chosen):
    good = True
    def line(ok, text):
        nonlocal good
        good = good and ok
        print(("OK    " if ok else "FIX   ") + text)
    line(sys.version_info >= (3, 9), f"Python {sys.version.split()[0]}")
    for name in ("ffmpeg", "ffprobe"):
        try:
            line(True, f"{name}: {tool(name)}")
        except PlanError as problem:
            line(False, str(problem))
    try:
        folder = drafts_dir(chosen)
        line(True, f"CapCut projects: {folder}")
        line(os.access(folder, os.W_OK), "that folder can be written to")
    except PlanError as problem:
        line(False, str(problem))
    if sys.platform == "darwin":
        print("NOTE  Mac support is untested. Please report how it goes.")
    return 0 if good else 1


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="capcut_layers.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=__version__)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--drafts", help="CapCut's project folder")
    shared.add_argument("--link", action="store_true", help="use media where it is instead of copying it in")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "list", "demo"):
        commands.add_parser(name, parents=[shared])
    for name in ("check", "build"):
        commands.add_parser(name, parents=[shared]).add_argument("plan")
    one = commands.add_parser("video", parents=[shared])
    one.add_argument("file")
    for flag in ("--srt", "--music", "--name"):
        one.add_argument(flag)
    one.add_argument("--split", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return doctor(args.drafts)
        drafts = drafts_dir(args.drafts)
        if args.command == "list":
            for path in sorted((p for p in drafts.iterdir() if (p / "draft_meta_info.json").is_file()), key=lambda p: -p.stat().st_mtime):
                print(time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime)), path.name)
            return 0
        with tempfile.TemporaryDirectory(prefix="capcut-layers-demo-") as scratch:
            if args.command == "demo":
                plan, base = make_demo(scratch), scratch
                number_, title = 2, plan["name"]
                while (drafts / plan["name"]).exists():
                    plan["name"], number_ = f"{title} {number_}", number_ + 1
                args.link = False
            elif args.command == "video":
                plan, base = plan_from_video(args.file, args.srt, args.music, args.split, args.name)
            else:
                source = Path(args.plan)
                try:
                    plan, base = json.loads(source.read_text(encoding="utf-8-sig")), source.resolve().parent
                except OSError:
                    raise PlanError(f"can't open {source}") from None
                except ValueError as problem:
                    raise PlanError(f"{source.name} is not valid JSON: {problem}") from None
            project = Project(plan, base, drafts, args.link).assemble()
            if args.command == "check":
                print(project.summary() + "\nLooks good. Nothing was written.")
                return 0
            folder = project.save()
            print(project.summary() + f"\nMade: {folder}\nOpen CapCut to see it. If CapCut is already open, restart it.")
            return 0
    except (PlanError, UnicodeDecodeError) as problem:
        print(f"Stopped: {problem}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
