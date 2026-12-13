"""Wellness: goals, diet plan, routine builder, doctor questions. Synthetic data only, all offline."""
import unittest
from datetime import date

from lifeos.server import API
from lifeos.service import DEFAULT_USER, LifeOS
from lifeos.wellness import load_rules
from lifeos.wellness.parse import parse_diet, parse_goal, tags_for

U = DEFAULT_USER
TODAY = date(2026, 12, 13)  # a Sunday
PLAN = """Daily
6:45 Warm water with lemon
8:30 Breakfast: vegetable poha, masala chai
11:00 Mid-morning: orange
1:30 pm Lunch: dal, rice, cabbage sabzi, curd
5:00 pm Evening snack: green tea, roasted chana
8:30 pm Dinner: roti, paneer bhurji, salad
Sunday
9:30 Breakfast: aloo paratha with curd
Drink 3 litres of water
"""


def dose(timeline, name):
    return [e for e in timeline if e["type"] == "dose" and e["label"] == name]


class GoalParsing(unittest.TestCase):
    rules = load_rules()

    def g(self, text):
        return parse_goal(text, self.rules, TODAY)

    def test_ferric_glow_every_morning(self):
        d = self.g("start taking ferric glow every morning")
        self.assertEqual((d["action"], d["name"], d["windows"], d["days"]),
                         ("start", "Ferric Glow", ["morning"], list(range(7))))
        self.assertEqual(d["tags"], ["iron"])
        self.assertEqual(d["tags_basis"], "name_match")  # a guess, shown for checking
        self.assertTrue(any("Check the label" in a for a in d["assumptions"]))

    def test_dose_window_days_and_dates(self):
        d = self.g("add magnesium 200 mg at bedtime on weekdays from tomorrow for 2 weeks")
        self.assertEqual((d["name"], d["dose"], d["windows"], d["days"]), ("Magnesium", "200 mg", ["bedtime"], [0, 1, 2, 3, 4]))
        self.assertEqual((d["start_date"], d["end_date"]), ("2026-12-14", "2026-12-27"))
        d = self.g("Take Thyronorm 50 mcg on empty stomach")
        self.assertEqual((d["name"], d["windows"], d["kind"]), ("Thyronorm", ["before_breakfast"], "medication"))

    def test_twice_a_day_and_unknown_contents(self):
        d = self.g("take Zyx Glow twice a day")
        self.assertEqual(d["windows"], ["morning", "evening"])
        self.assertEqual(d["tags"], [])
        self.assertTrue(any("can't tell" in a for a in d["assumptions"]))

    def test_stop(self):
        self.assertEqual(self.g("stop taking biotin")["action"], "stop")

    def test_no_time_given_is_an_assumption(self):
        d = self.g("start vitamin c")
        self.assertEqual(d["windows"], ["morning"])
        self.assertTrue(any("No time of day" in a for a in d["assumptions"]))


class DietParsing(unittest.TestCase):
    rules = load_rules()

    def test_daily_and_day_override(self):
        p = parse_diet(PLAN, self.rules)
        mon, sun = p["days"]["mon"], p["days"]["sun"]
        self.assertEqual([m["time"] for m in mon], ["06:45", "08:30", "11:00", "13:30", "17:00", "20:30"])
        self.assertIn("09:30", [m["time"] for m in sun])
        self.assertNotIn("08:30", [m["time"] for m in sun])  # Sunday's own breakfast replaces the daily one
        self.assertEqual(p["unparsed"], ["Drink 3 litres of water"])
        lunch = mon[3]
        self.assertEqual(lunch["kind"], "lunch")
        self.assertTrue({"dairy", "cruciferous"} <= set(lunch["tags"]))

    def test_day_ranges_and_json(self):
        p = parse_diet("Mon-Wed\n7 am Oats with milk\n", self.rules)
        self.assertEqual([d for d, m in p["days"].items() if m], ["mon", "tue", "wed"])
        p = parse_diet('{"days": {"friday": [{"time": "20:00", "kind": "dinner", "foods": "khichdi"}]}}', self.rules)
        self.assertEqual(p["days"]["fri"][0]["kind"], "dinner")

    def test_unlabelled_daily_lines_are_kept_next_to_a_days_own_meals(self):
        p = parse_diet('{"days": {"daily": [{"time": "08:30", "foods": "herbal tea"}, {"time": "12:30", "kind": "mid_morning", '
                       '"foods": "fruit"}], "monday": [{"time": "10:00", "kind": "breakfast", "foods": "paratha"}, '
                       '{"time": "13:30", "kind": "lunch", "foods": "dal"}]}}', self.rules)
        self.assertEqual([m["time"] for m in p["days"]["mon"]], ["08:30", "10:00", "12:30", "13:30"])
        self.assertEqual(p["days"]["mon"][2]["kind"], "mid_morning")

    def test_whole_words_only(self):
        self.assertEqual(tags_for("eggplant bharta", self.rules["food_tags"]), [])
        self.assertIn("tea_coffee", tags_for("Masala Chai", self.rules["food_tags"]))


class Routine(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS(load_seed=False)
        self.w = self.app.wellness
        self.w.import_diet(U, PLAN)

    def add(self, text, **edits):
        g = self.w.draft_goal(U, text, TODAY)
        return self.w.confirm_goal(g["id"], edits or None)["item"]

    def test_iron_avoids_tea_and_dairy_with_reasons_and_sources(self):
        self.add("start taking ferric glow every morning")
        r = self.w.day(U, "mon")
        (fg,) = dose(r["timeline"], "Ferric Glow")
        self.assertEqual(fg["time"], "10:30")  # 2 h after chai, 3 h before the curd at lunch
        self.assertFalse(fg["conflicts"])
        texts = " | ".join(x["text"] for x in fg["reasons"])
        self.assertIn("2 h from vegetable poha, masala chai at 08:30", texts)
        self.assertIn("Near orange at 11:00", texts)
        self.assertTrue(all(x["source"]["url"].startswith("https://") for x in fg["reasons"] if "source" in x))
        self.assertIn("Not medical advice", r["disclaimer"])

    def test_clash_is_reported_not_moved(self):
        self.add("start taking ferric glow every morning")
        self.add("Take Thyronorm 50 mcg on empty stomach")
        r = self.w.day(U, "mon")
        (th,) = dose(r["timeline"], "Thyronorm")
        (fg,) = dose(r["timeline"], "Ferric Glow")
        self.assertEqual(th["time"], "08:00")  # 30 min before breakfast
        self.assertLess(fg["time"], "12:00")  # stays in the morning window the user asked for
        self.assertEqual(fg["conflicts"][0]["rule_id"], "thyroid_iron_calcium_gap")
        free = fg["conflicts"][0]["rule_free_time"]
        self.assertTrue(free and free >= "12:00")  # never suggests a time within 4 h of Thyronorm at 08:00
        qs = self.w.doctor_questions(U)
        self.assertTrue(any(q["kind"] == "conflict" and "Ferric Glow" in q["question"] for q in qs))

    def test_doctor_fixed_time_is_never_moved(self):
        self.add("start taking ferric glow every morning", fixed_time="09:00", tags=["iron"],
                 instruction_source="doctor")
        (fg,) = dose(self.w.day(U, "mon")["timeline"], "Ferric Glow")
        self.assertEqual(fg["time"], "09:00")
        self.assertTrue(fg["conflicts"])  # 30 min from chai: listed for the doctor
        self.assertIn("your doctor", fg["reasons"][0]["text"])

    def test_vitamin_d_with_a_fatty_meal_and_days(self):
        self.w.add_item(U, {"name": "Uprise D3", "windows": ["with_lunch"], "days": [6]})
        self.assertFalse(dose(self.w.day(U, "mon")["timeline"], "Uprise D3"))
        (d3,) = dose(self.w.day(U, "sun")["timeline"], "Uprise D3")
        self.assertEqual(d3["time"], "13:30")

    def test_dates_respected(self):
        self.add("start taking ferric glow every morning from tomorrow")
        self.assertFalse(dose(self.w.day(U, "today", today=TODAY)["timeline"], "Ferric Glow"))
        self.assertTrue(dose(self.w.day(U, "tomorrow", today=TODAY)["timeline"], "Ferric Glow"))

    def test_stop_and_change_goals(self):
        self.add("start taking ferric glow every morning")
        g = self.w.draft_goal(U, "take ferric glow after dinner", TODAY)
        self.assertEqual(g["payload"]["action"], "change")
        self.assertEqual(self.w.confirm_goal(g["id"])["item"]["windows"], ["after_dinner"])
        g = self.w.draft_goal(U, "stop taking ferric glow", TODAY)
        self.assertFalse(self.w.confirm_goal(g["id"])["item"]["active"])
        self.assertFalse(dose(self.w.day(U, "mon")["timeline"], "Ferric Glow"))

    def test_unknown_contents_goes_to_questions(self):
        self.add("take Zyx Glow every morning")
        qs = self.w.doctor_questions(U)
        self.assertTrue(any(q["kind"] == "unknown_contents" for q in qs))

    def test_validation(self):
        with self.assertRaises(ValueError):
            self.w.add_item(U, {"name": "X", "windows": ["midnight_snack"]})
        with self.assertRaises(ValueError):
            self.w.add_item(U, {"name": "X", "tags": ["unobtainium"]})

    def test_health_data_isolated_from_preferences_and_forgettable(self):
        self.add("start taking ferric glow every morning")
        prefs = self.app.s.all("SELECT * FROM user_preferences")
        self.assertFalse([p for p in prefs if "ferric" in str(p).lower()])
        r = self.w.forget(U)
        self.assertEqual(r["deleted"]["wellness_items"], 1)
        self.assertEqual(self.w.items(U), [])
        self.assertIsNone(self.w.diet(U))


class LateNights(unittest.TestCase):
    def test_bedtime_after_midnight_and_bulk_load(self):
        app = LifeOS(load_seed=False)
        w = app.wellness
        r = w.load(U, {
            "settings": {"wake": "08:00", "sleep": "01:00"},
            "items": [
                {"name": "Thyro Test", "kind": "medication", "tags": ["thyroid_hormone"], "fixed_time": "08:00"},
                {"name": "Iron Test", "tags": ["iron"], "fixed_time": "20:00"},
                {"name": "Bromelain Test", "tags": ["bromelain"], "windows": ["before_lunch", "before_dinner"]},
                {"name": "Mag Test", "tags": ["magnesium"], "fixed_time": "00:30"},
            ],
            "diet": {"days": {"daily": [
                {"time": "10:00", "kind": "breakfast", "foods": "omelette, toast"},
                {"time": "13:30", "kind": "lunch", "foods": "dal, roti, sabzi"},
                {"time": "20:00", "kind": "dinner", "foods": "chicken, rice"},
                {"time": "22:00", "foods": "chamomile tea"}]}},
        })
        self.assertEqual(len(r["added"]), 4)
        tl = w.day(U, "mon")["timeline"]
        self.assertEqual((tl[0]["type"], tl[-1]["type"], tl[-1]["time"]), ("wake", "sleep", "01:00"))
        self.assertEqual([e["time"] for e in tl if e["label"] == "Bromelain Test"], ["13:10", "19:40"])
        mag = [e for e in tl if e["label"] == "Mag Test"][0]
        self.assertLess(tl.index([e for e in tl if e["label"] == "chamomile tea"][0]), tl.index(mag))  # 00:30 is after 22:00
        (iron,) = [e for e in tl if e["label"] == "Iron Test"]
        self.assertFalse(iron["conflicts"])  # 12 h after thyroid, 2 h before the tea
        self.assertEqual(w.load(U, {"items": [{"name": "Iron Test", "fixed_time": "20:30"}]})["updated"], ["Iron Test"])


class Api(unittest.TestCase):
    def test_routes(self):
        app = LifeOS(load_seed=False)
        api = API(app)
        api.wellness_diet({}, {"text": PLAN})
        g = api.wellness_draft_goal({}, {"text": "start taking ferric glow every morning"})
        api.wellness_confirm_goal({}, {}, gid=g["id"])
        self.assertEqual(len(api.wellness_overview({}, {})["items"]), 1)
        self.assertTrue(api.wellness_day({"day": ["mon"]}, {})["timeline"])
        self.assertEqual(len(api.wellness_week({}, {})["days"]), 7)
        self.assertIn("rules", api.wellness_export({}, {}))
        with self.assertRaises(ValueError):
            api.wellness_forget({}, {})
        api.wellness_forget({}, {"confirm": "forget"})


if __name__ == "__main__":
    unittest.main()
