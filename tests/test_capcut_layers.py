import contextlib, importlib.util, io, json, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/capcut-layers/scripts/capcut_layers.py"
spec = importlib.util.spec_from_file_location("capcut_layers", SCRIPT)
cl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cl)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.top = Path(tempfile.mkdtemp())
        cls.media = cls.top / "my média"
        cls.media.mkdir()
        cls.plan = cl.make_demo(cls.media)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.top, ignore_errors=True)

    def setUp(self):
        self.drafts = Path(tempfile.mkdtemp(dir=self.top)) / "drafts"
        self.drafts.mkdir()

    def build(self, plan, **k):
        return cl.Project(plan, self.media, self.drafts, **k).assemble()

    def one(self, kind, clip, **plan):
        return self.build({"name": "t", "tracks": [{"type": kind, "clips": [clip]}], **plan})

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cl.main([*map(str, args), "--drafts", str(self.drafts)])
        return code, out.getvalue(), err.getvalue()


class Saved(Base):
    def test_demo_is_whole_and_consistent(self):
        folder = self.build(self.plan).save()
        doc = json.loads((folder / "draft_content.json" if sys.platform != "darwin" else folder / "draft_info.json").read_text("utf-8"))
        project = json.loads((folder / "Timelines/project.json").read_text("utf-8"))
        self.assertEqual(project["main_timeline_id"], doc["id"])
        self.assertTrue((folder / "Timelines" / doc["id"]).is_dir())
        ids = [m["id"] for group in doc["materials"].values() for m in group]
        self.assertEqual(len(ids), len(set(ids)))
        for track in doc["tracks"]:
            last = 0
            for piece in track["segments"]:
                self.assertIn(piece["material_id"], ids)
                self.assertTrue(set(piece["extra_material_refs"]) <= set(ids))
                self.assertGreaterEqual(piece["target_timerange"]["start"], last)
                last = piece["target_timerange"]["start"] + piece["target_timerange"]["duration"]
                self.assertLessEqual(last, doc["duration"])
        for group in ("videos", "audios"):
            for m in doc["materials"][group]:
                self.assertTrue(Path(m["path"]).is_file(), m["path"])
        meta = json.loads((folder / "draft_meta_info.json").read_text("utf-8"))
        shelf = {s["id"] for s in meta["draft_materials"][0]["value"]}
        links = json.loads((folder / "draft_virtual_store.json").read_text("utf-8"))["draft_virtual_store"][1]["value"]
        self.assertEqual(shelf, {x["child_id"] for x in links})
        self.assertEqual(shelf, {m["local_material_id"] for g in ("videos", "audios") for m in doc["materials"][g]})
        self.assertGreater((folder / "draft_cover.jpg").stat().st_size, 500)
        self.assertEqual([p.name for p in self.drafts.parent.iterdir()], ["drafts"])

    def test_existing_project_is_never_touched(self):
        mine = self.drafts / "CapCut Layers demo"
        mine.mkdir()
        (mine / "keep.txt").write_text("mine")
        with self.assertRaises(cl.PlanError):
            self.build(self.plan)
        self.assertEqual(self.run_cli("demo")[0], 0)
        self.assertEqual([p.name for p in mine.iterdir()], ["keep.txt"])
        self.assertTrue((self.drafts / "CapCut Layers demo 2").is_dir())

    def test_project_that_appears_mid_build_survives(self):
        project = self.build(self.plan)
        project.folder.mkdir()
        (project.folder / "keep.txt").write_text("mine")
        with self.assertRaises(cl.PlanError):
            project.save()
        self.assertEqual((project.folder / "keep.txt").read_text(), "mine")
        self.assertEqual([p.name for p in self.drafts.parent.iterdir()], ["drafts"])

    def test_link_leaves_media_where_it_is(self):
        folder = self.build(self.plan, link=True).save()
        self.assertFalse((folder / "Media").exists())

    def test_same_file_name_from_two_folders(self):
        other = self.media / "other"
        other.mkdir(exist_ok=True)
        shutil.copy(self.media / "shot two.mp4", other / "shot one.mp4")
        folder = self.build({"name": "t", "tracks": [{"type": "video", "clips": [{"file": "shot one.mp4"}, {"file": "other/shot one.mp4", "at": 3}]}]}).save()
        self.assertEqual(sorted(p.name for p in (folder / "Media").iterdir()), ["shot one (2).mp4", "shot one.mp4"])


class Pieces(Base):
    def seg(self, project, track=0, n=0):
        return project.doc["tracks"][track]["segments"][n]

    def test_portrait_fills_canvas(self):
        self.assertEqual(self.seg(self.one("video", {"file": "shot one.mp4"}))["clip"]["scale"]["x"], 1)

    def test_cover_and_contain(self):
        wide = {"size": [1920, 1080]}
        self.assertAlmostEqual(self.seg(self.one("video", {"file": "shot one.mp4"}, **wide))["clip"]["scale"]["x"], (1920 / 1080) ** 2, 4)
        self.assertEqual(self.seg(self.one("video", {"file": "shot one.mp4", "fit": "contain"}, **wide))["clip"]["scale"]["x"], 1)

    def test_box_position(self):
        clip = self.seg(self.one("video", {"file": "card.png", "box": [0, 0, 540, 304]}))["clip"]
        self.assertAlmostEqual(clip["transform"]["x"], -0.5, 3)
        self.assertAlmostEqual(clip["transform"]["y"], 1 - 304 / 1920, 3)
        self.assertAlmostEqual(clip["scale"]["x"], 0.5, 2)

    def test_speed_and_trim(self):
        piece = self.seg(self.one("video", {"file": "shot one.mp4", "from": 1, "speed": 2}))
        self.assertEqual(piece["target_timerange"]["duration"], cl.SECOND)
        self.assertEqual(piece["source_timerange"], {"start": cl.SECOND, "duration": 2 * cl.SECOND})

    def test_never_runs_past_the_file(self):
        project = self.one("video", {"file": "shot one.mp4", "from": 2, "for": 9})
        self.assertEqual(self.seg(project)["target_timerange"]["duration"], cl.SECOND)
        self.assertIn("ends early", project.warnings[0])

    def test_volume(self):
        self.assertAlmostEqual(self.seg(self.one("video", {"file": "shot one.mp4", "volume_db": -20}))["volume"], 0.1)
        self.assertEqual(self.seg(self.one("video", {"file": "shot one.mp4", "mute": True}))["volume"], 0)

    def test_overlaps_get_their_own_track(self):
        clip = {"file": "card.png", "for": 2}
        project = self.build({"name": "t", "tracks": [{"type": "video", "name": "A", "clips": [clip, {**clip, "at": 1}]}]})
        self.assertEqual([t["name"] for t in project.doc["tracks"]], ["A", "A 2"])
        self.assertEqual([t["flag"] for t in project.doc["tracks"]], [0, 2])

    def test_gap_switches_magnet_off(self):
        self.assertTrue(self.one("video", {"file": "card.png"}).doc["config"]["maintrack_adsorb"])
        self.assertFalse(self.one("video", {"file": "card.png", "at": 1}).doc["config"]["maintrack_adsorb"])

    def test_text_only_still_has_main_track(self):
        tracks = self.one("text", {"text": "hi 👋", "for": 1}).doc["tracks"]
        self.assertEqual([t["type"] for t in tracks], ["video", "text"])

    def test_emoji_range_uses_utf16(self):
        material = self.one("text", {"text": "hi 👋"}).stuff["texts"][0]
        self.assertEqual(json.loads(material["content"])["styles"][0]["range"], [0, 5])

    def test_captions_are_real_captions(self):
        project = self.build({"name": "t", "tracks": [{"type": "captions", "srt": "words.srt"}]})
        material, track = project.stuff["texts"][0], project.doc["tracks"][1]
        self.assertEqual((material["type"], track["flag"]), ("subtitle", 1))
        self.assertEqual("".join(material["words"]["text"]), "Every layer is separate")
        self.assertEqual(material["words"]["end_time"][-1], 2400)
        self.assertEqual(project.doc["config"]["subtitle_taskinfo"][0]["id"], material["recognize_task_id"])


class Mistakes(Base):
    def test_clear_messages(self):
        good = {"file": "card.png"}
        for kind, clip, say in (("video", {"file": "nope.mp4"}, "not found"), ("video", {**good, "box": [0, 0, 0, 5]}, "box"),
                                ("video", {**good, "at": -1}, "below"), ("video", {**good, "for": 0}, "one frame"),
                                ("video", {**good, "speed": "fast"}, "number"), ("video", {"file": "tone.wav"}, "no picture"),
                                ("audio", {"file": "card.png"}, "no sound"), ("video", {"file": "shot one.mp4", "from": 9}, "past the end"),
                                ("text", {"text": " "}, "text"), ("text", {"text": "a", "color": "red"}, "ffcc00")):
            with self.subTest(clip=clip), self.assertRaisesRegex(cl.PlanError, say):
                self.one(kind, clip)

    def test_bad_names(self):
        for name in ("", "../x", "a/b", "a:b", "dot."):
            with self.subTest(name=name), self.assertRaises(cl.PlanError):
                self.one("video", {"file": "card.png"}, name=name)

    def test_check_writes_nothing(self):
        plan = self.media / "plan.json"
        plan.write_text(json.dumps(self.plan), "utf-8")
        self.assertEqual(self.run_cli("check", plan)[0], 0)
        self.assertEqual(list(self.drafts.iterdir()), [])
        plan.write_text("{", "utf-8")
        code, _, err = self.run_cli("check", plan)
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)


class OneVideo(Base):
    def test_split_captions_music(self):
        both = self.media / "both.mp4"
        listing = self.media / "list.txt"
        listing.write_text("file 'shot one.mp4'\nfile 'shot two.mp4'\n")
        subprocess.run([cl.tool("ffmpeg"), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(both)], check=True)
        code, out, err = self.run_cli("video", both, "--split", "--srt", self.media / "words.srt", "--music", self.media / "tone.wav", "--name", "Cut")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"Video: 2 clips")
        self.assertRegex(out, r"Captions: 2 clips")
        self.assertRegex(out, r"Music: 1 clip\b")


class Shipping(unittest.TestCase):
    def test_nothing_personal_in_the_blank(self):
        text = SCRIPT.with_name("capcut_blank.json").read_text("utf-8")
        self.assertIsNone(re.search(r"[A-Za-z]:[/\\]|/Users/|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}|\"[0-9a-f]{24,}\"", text))
        for key in ("device_id", "hard_disk_id", "mac_address"):
            self.assertEqual(set(re.findall(rf'"{key}": "([^"]*)"', text)), {""})

    def test_versions_match(self):
        self.assertEqual(json.loads((ROOT / ".claude-plugin/plugin.json").read_text("utf-8"))["version"], cl.__version__)


if __name__ == "__main__":
    unittest.main()
