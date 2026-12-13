"""Taste memory: Pinterest export parsing, board routing, tagging, learning. All offline."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from lifeos.knowledge import pinterest, taste
from lifeos.server import API
from lifeos.service import DEFAULT_USER, LifeOS

U = DEFAULT_USER
BRIDAL = "fashion.bridal"


def img(i):
    return f"https://i.pinimg.com/736x/aa/{i}.jpg"


def make_zip(files: dict) -> str:
    d = tempfile.mkdtemp()
    path = Path(d) / "export.zip"
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, str) else json.dumps(data))
    return str(path)


LEHENGA_PINS = [
    ("Red zardozi bridal lehenga", "Mughal velvet, heavy zardozi"),
    ("Vintage zardozi lehenga", "old world mughal, red"),
    ("Maroon velvet lehenga", "zardozi and dabka, mughal motifs"),
    ("Pastel organza", "light sequin"),
    ("Red raw silk bridal", "gota patti"),
]


def standard_export(extra_pins=()):
    boards = [{"id": "b1", "name": "My Wedding Lehenga", "privacy": "public", "pin_count": 5,
               "image_cover_url": img("cover")},
              {"id": "b2", "name": "Kitchen ideas", "privacy": "public", "pin_count": 1},
              {"id": "b3", "name": "Bridal secrets", "privacy": "secret", "pin_count": 1}]
    pins = [{"id": f"p{i}", "title": t, "description": d, "board_id": "b1",
             "image": {"236x": {"url": img(f"s{i}")}, "736x": {"url": img(i)}}}
            for i, (t, d) in enumerate(LEHENGA_PINS)]
    pins += [{"id": "k1", "title": "Open shelves", "board_id": "b2", "image": img("k1")},
             {"id": "s1", "title": "zardozi secret", "board_id": "b3", "image": img("s1")}]
    pins += list(extra_pins)
    return make_zip({"data/boards.json": boards, "data/pins.json": pins})


class FakeVision:
    """Stands in for a vision model: tags from a lookup keyed by image URL."""
    name = "fakevision"

    def __init__(self, answers: dict, fail_on=()):
        self.answers, self.fail_on, self.calls = answers, set(fail_on), 0

    def vision_json(self, system, user, image_urls, schema_hint, usage):
        self.calls += 1
        if image_urls[0] in self.fail_on:
            raise RuntimeError("timeout")
        return self.answers.get(image_urls[0], {"domain": BRIDAL, "relevant": True, "tags": {}})


class ParserTests(unittest.TestCase):
    def test_zip_with_board_ids_names_and_largest_image(self):
        pins = pinterest.read_export(standard_export())
        by_id = {p["external_id"]: p for p in pins}
        self.assertEqual(len(pins), 7)  # board cover image is not a pin
        self.assertEqual(by_id["p0"]["board"], "My Wedding Lehenga")
        self.assertEqual(by_id["p0"]["image_url"], img(0))  # 736x preferred over 236x
        self.assertTrue(by_id["s1"]["secret"])  # secret board propagates to its pins
        self.assertFalse(by_id["p0"]["secret"])

    def test_nested_boards_csv_and_html(self):
        nested = {"boards": [{"id": "9", "name": "Lehenga love", "privacy": "secret",
                              "pins": [{"id": "n1", "title": "a", "image_url": img("n1")}]}]}
        csv_text = "Pin ID,Title,Board Name,Image URL\nc1,Gota patti lehenga,Lehenga love,%s\n" % img("c1")
        html_text = ("<html><body><div>Title: Mughal lehenga</div><div>Board: Lehenga love</div>"
                     f"<img src=\"{img('h1')}\"><hr><div>Title: Second</div><div>Board: Lehenga love</div>"
                     "<a href=\"https://www.pinterest.com/pin/123456/\">pin</a></body></html>")
        path = make_zip({"a.json": nested, "pins.csv": csv_text, "pins.html": html_text})
        pins = {p["title"]: p for p in pinterest.read_export(path)}
        self.assertTrue(pins["a"]["secret"])
        self.assertEqual(pins["a"]["board"], "Lehenga love")
        self.assertEqual(pins["Gota patti lehenga"]["external_id"], "c1")
        self.assertEqual(pins["Mughal lehenga"]["image_url"], img("h1"))
        self.assertEqual(pins["Second"]["external_id"], "123456")

    def test_browser_items_and_dedupe(self):
        items = [{"title": "A", "board": "Lehenga", "image_url": img(1)},
                 {"image_url": img(1), "description": "filled later"},
                 {"title": "no image, no pin link"}]
        pins = pinterest.from_items(items)
        self.assertEqual(len(pins), 1)
        self.assertEqual(pins[0]["description"], "filled later")
        self.assertTrue(pins[0]["external_id"].startswith("img_"))


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.profiles = LifeOS(":memory:", load_seed=False).profiles()

    def test_board_routing_uses_profile_terms_and_ignores_generic_triggers(self):
        r = lambda b, m=None: taste.route_board(b, self.profiles, m)  # noqa: E731
        self.assertEqual(r("My Wedding Lehenga"), BRIDAL)
        self.assertEqual(r("Wedding venues Delhi"), "events.venue")
        self.assertIsNone(r("Home designer ideas"))  # 'designer' is ignored for boards
        self.assertIsNone(r("Resort wear"))
        self.assertEqual(r("Shaadi", {"shaadi": "auto"}), "auto")
        self.assertEqual(r("My Wedding Lehenga", {"My Wedding Lehenga": "skip"}), "skip")


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS(":memory:")
        self.path = standard_export()

    def test_text_import_learns_only_recurring_values_as_inferred(self):
        r = self.app.import_taste(self.path, use_vision=False)
        self.assertEqual(r["skipped_secret"], 1)
        self.assertEqual(r["unmapped_boards"], {"Kitchen ideas": 1})
        self.assertEqual(self.app.s.one("SELECT COUNT(*) n FROM taste_items")["n"], 5)  # kitchen/secret not stored
        learned = r["learned"][BRIDAL]
        self.assertIn("embroidery_style:zardozi", learned["inferred"])
        self.assertNotIn("fabric:velvet", learned["inferred"])  # 2 pins < min_pins
        rows = self.app.prefs.list(U, [BRIDAL])
        z = next(x for x in rows if x["key"] == "embroidery_style:zardozi")
        self.assertEqual(z["kind"], "inferred")
        self.assertIn("pinterest", z["provenance"])
        likes = self.app.prefs.effective(U, BRIDAL)["likes"]
        self.assertLess(likes["embroidery_style"]["zardozi"], 1.0)  # weighs less than stated prefs
        self.assertEqual(likes["aesthetic"]["vintage"], 1.0)  # stated preference untouched

    def test_signals_capped_so_boards_cannot_outvote_deliberate_votes(self):
        extra = [{"id": f"x{i}", "title": "zardozi lehenga", "board_id": "b1", "image": img(f"x{i}")} for i in range(20)]
        self.app.import_taste(standard_export(extra), use_vision=False)
        n = self.app.s.one("SELECT COUNT(*) n FROM preference_signals WHERE source='pinterest' "
                           "AND attribute='embroidery_style' AND value='zardozi'")["n"]
        self.assertEqual(n, taste.MAX_SIGNALS_PER_VALUE)

    def test_explicit_dislike_is_surfaced_as_conflict_not_overwritten(self):
        self.app.prefs.set(U, BRIDAL, "colour_avoid", ["red"])
        r = self.app.import_taste(self.path, use_vision=False)
        self.assertTrue(any(c["value"] == "red" for c in r["learned"][BRIDAL]["conflicts"]))
        self.assertNotIn("colour:red", r["learned"][BRIDAL]["inferred"])

    def test_vision_tags_are_limited_to_vocabulary_and_irrelevant_pins_drop(self):
        answers = {img(i): {"domain": BRIDAL, "relevant": True,
                            "tags": {"embroidery_style": ["Zardozi", "laser_cut"], "colour": "red", "mood": ["dreamy"]}}
                   for i in range(4)}
        answers[img(4)] = {"domain": BRIDAL, "relevant": False, "tags": {"colour": ["red"]}}
        fake = FakeVision(answers)
        r = self.app.import_taste(self.path, llm=fake)
        self.assertEqual((r["tagged"], r["irrelevant"], fake.calls), (4, 1, 5))
        item = self.app.s.one("SELECT * FROM taste_items WHERE external_id='p0'")
        self.assertEqual(item["attributes"], {"colour": ["red"], "embroidery_style": ["zardozi"]})
        self.assertEqual(item["tag_basis"], "ai_inference")
        # re-import: nothing is sent to the model again
        r2 = self.app.import_taste(self.path, llm=fake)
        self.assertEqual((fake.calls, r2["already_tagged"]), (5, 5))

    def test_vision_failure_falls_back_to_text_and_auto_boards_pick_domain(self):
        fake = FakeVision({img("v1"): {"domain": "events.venue", "relevant": True,
                                       "tags": {"setting": ["outdoor_lawn", "castle"]}}},
                          fail_on={img(0)})
        extra = [{"id": "v1", "title": "", "board": "Shaadi inspo", "image": img("v1")}]
        r = self.app.import_taste(standard_export(extra), llm=fake, board_map={"Shaadi inspo": "auto"})
        self.assertTrue(r["notes"] and r["notes"][0].startswith("vision failed"))
        p0 = self.app.s.one("SELECT * FROM taste_items WHERE external_id='p0'")
        self.assertEqual(p0["tag_basis"], "text_match")
        self.assertIn("zardozi", p0["attributes"]["embroidery_style"])
        v1 = self.app.s.one("SELECT * FROM taste_items WHERE external_id='v1'")
        self.assertEqual((v1["scope"], v1["attributes"]), ("events.venue", {"setting": ["outdoor_lawn"]}))

    def test_limit_leaves_pins_waiting_for_next_run(self):
        fake = FakeVision({})
        r = self.app.import_taste(self.path, llm=fake, limit=2)
        self.assertEqual((fake.calls, r["waiting"]), (2, 3))
        r = self.app.import_taste(self.path, llm=fake)
        self.assertEqual((fake.calls, r["already_tagged"]), (5, 2))

    def test_dismissed_inference_stays_dismissed_after_reimport(self):
        self.app.import_taste(self.path, use_vision=False)
        z = next(x for x in self.app.prefs.list(U, [BRIDAL]) if x["key"] == "embroidery_style:zardozi")
        self.app.prefs.update(z["id"], {"active": 0})
        r = self.app.import_taste(self.path, use_vision=False, retag=True)
        self.assertNotIn("embroidery_style:zardozi", r["learned"][BRIDAL]["inferred"])
        self.assertIn("colour:red", r["learned"][BRIDAL]["inferred"])

    def test_forget_removes_pins_and_what_was_learned(self):
        self.app.import_taste(self.path, use_vision=False)
        self.app.forget_taste()
        self.assertEqual(self.app.s.one("SELECT COUNT(*) n FROM taste_items")["n"], 0)
        self.assertFalse([x for x in self.app.prefs.list(U, [BRIDAL]) if x["kind"] == "inferred"])
        self.assertNotIn("embroidery_style", self.app.prefs.effective(U, BRIDAL)["likes"])

    def test_summary_and_api(self):
        api = API(self.app)
        insp = api.taste_inspect({}, {"path": self.path})
        self.assertEqual({b["board"]: b["domain"] for b in insp["boards"]}["Kitchen ideas"], None)
        api.taste_import({}, {"path": self.path, "use_vision": False})
        d = api.taste_summary({"scope": [BRIDAL]}, {})["domains"][BRIDAL]
        top = next(v for v in d["values"] if v["value"] == "zardozi")
        self.assertEqual((top["pins"], top["counts"]), (3, True))
        self.assertTrue(top["examples"][0]["image_url"].startswith("https://i.pinimg.com/"))
        self.assertEqual(len(d["inferred_preferences"]), 4)


if __name__ == "__main__":
    unittest.main()
