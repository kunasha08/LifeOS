"""LifeOS MVP test-suite (stdlib unittest). Run: python -m unittest discover -s tests -v"""
import copy
import json
import threading
import unittest
import urllib.request

from lifeos.profiles import ProfileError, load_builtin, validate
from lifeos.providers import LLM, Search, Usage
from lifeos.research import discovery, scoring
from lifeos.service import DEFAULT_USER, LifeOS
from lifeos.store import normalize_name


def bridal(app):
    return next(p for p in app.projects() if p["profile_id"] == "bridal_designer_research")


class FakeSearch(Search):
    name = "fake"

    def __init__(self, results):
        self.results = results

    def search(self, query, usage, max_results=8):
        usage.add("fake")
        return self.results


class FakeLLM(LLM):
    name = "fake"

    def __init__(self, entities):
        self.entities = entities

    def json(self, system, user, schema_hint, usage):
        usage.add("fake", 100, 50)
        return {"entities": self.entities}


class ProfileTests(unittest.TestCase):
    def test_builtin_profiles_valid(self):
        ps = load_builtin()
        self.assertIn("bridal_designer_research", ps)
        self.assertIn("wedding_venue_research", ps)

    def test_weights_must_sum_to_one(self):
        p = copy.deepcopy(load_builtin()["bridal_designer_research"])
        p["evaluation"]["criteria"][0]["weight"] = 0.9
        with self.assertRaises(ProfileError):
            validate(p)

    def test_unknown_method_rejected(self):
        p = copy.deepcopy(load_builtin()["bridal_designer_research"])
        p["evaluation"]["criteria"][1]["method"] = "vibes"
        with self.assertRaises(ProfileError):
            validate(p)


class SeedAndRankingTests(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS()
        self.pid = bridal(self.app)["id"]

    def test_shortlist_size_and_rules(self):
        r = self.app.ranking(self.pid)
        self.assertTrue(5 <= len(r["shortlist"]) <= 7)
        names = {s["name"] for s in r["shortlist"]}
        excluded = {x["name"]: x["reason"] for x in r["excluded"]}
        # well above budget -> excluded with a reason
        self.assertIn("Manish Malhotra", excluded)
        self.assertIn("above budget", excluded["Manish Malhotra"])
        # unverified presence is never shortlisted
        for e in self.app.s.all("SELECT name FROM entities WHERE project_id=? AND discovery_status='unverified'", [self.pid]):
            self.assertNotIn(e["name"], names)
        # every non-shortlisted entity has a reason
        all_names = {e["name"] for e in self.app.s.all("SELECT name FROM entities WHERE project_id=?", [self.pid])}
        self.assertEqual(all_names, names | set(excluded))

    def test_source_attribution(self):
        fs = self.app.s.all("SELECT * FROM research_findings WHERE project_id=?", [self.pid])
        self.assertGreater(len(fs), 60)
        for f in fs:
            if f["evidence_type"] != "unavailable":
                self.assertIsNotNone(f["source_id"], f["content"])
            self.assertIn(f["evidence_type"], {"verified_fact", "official_claim", "customer_reported",
                                               "third_party", "ai_inference", "unavailable"})
        # every score criterion that claims 'evidence' cites at least one finding
        for row in self.app.s.all("SELECT breakdown FROM entity_scores WHERE project_id=?", [self.pid]):
            for c in row["breakdown"]["criteria"]:
                if c["basis"] == "evidence" and c["method"] != "attribute_match":
                    self.assertTrue(c["finding_ids"], (row["breakdown"]["entity_id"], c["criterion_id"]))

    def test_unknowns_widen_range_not_score(self):
        for row in self.app.s.all("SELECT breakdown FROM entity_scores WHERE project_id=?", [self.pid]):
            b = row["breakdown"]
            if b["score_mid"] is None:
                self.assertEqual(b["band"], "Insufficient data")
                continue
            self.assertLessEqual(b["score_low"], b["score_mid"])
            self.assertLessEqual(b["score_mid"], b["score_high"])
            if b["missing"]:
                self.assertLess(b["score_low"], b["score_high"])

    def test_volume_neutral(self):
        e = self.app.s.one("SELECT * FROM entities WHERE project_id=? AND name='Payal Keyal'", [self.pid])
        before = self.app.entity(e["id"])["score"]["score_mid"]
        for _ in range(50):
            self.app.s.insert("reviews", {"entity_id": e["id"], "platform": "x", "rating": 5, "rating_count": 1000, "summary": "great"})
            self.app.s.insert("sources", {"project_id": self.pid, "url": f"https://example.com/{_}", "title": "t",
                                          "source_type": "blog", "accessed_at": "2026-10-31", "reliability": "low"})
        self.app.rescore(self.pid)
        self.assertEqual(before, self.app.entity(e["id"])["score"]["score_mid"])

    def test_user_rejection_survives_rescore(self):
        top = self.app.ranking(self.pid)["shortlist"][0]
        self.app.set_shortlist(self.pid, top["entity_id"], "rejected", "too heavy")
        self.app.rescore(self.pid)
        r = self.app.ranking(self.pid)
        self.assertNotIn(top["entity_id"], [s["entity_id"] for s in r["shortlist"]])
        self.assertIn(top["entity_id"], [s["entity_id"] for s in r["rejected"]])
        self.assertTrue(self.app.history()["decisions"])

    def test_user_can_add_excluded(self):
        rah = self.app.s.one("SELECT * FROM entities WHERE project_id=? AND name LIKE 'Rimple%'", [self.pid])
        r = self.app.set_shortlist(self.pid, rah["id"], "saved")
        self.assertIn(rah["id"], [s["entity_id"] for s in r["shortlist"]])

    def test_budget_revision_changes_ranking(self):
        rah = self.app.s.one("SELECT * FROM entities WHERE project_id=? AND name LIKE 'Rimple%'", [self.pid])
        self.assertNotIn(rah["id"], [s["entity_id"] for s in self.app.ranking(self.pid)["shortlist"]])
        self.app.record_decision(DEFAULT_USER, "budget_revised", self.pid,
                                 payload={"budget": {"min": 100000, "max": 500000, "currency": "INR"}})
        self.assertIn(rah["id"], [s["entity_id"] for s in self.app.ranking(self.pid)["shortlist"]])

    def test_report_sections(self):
        rep = self.app.report(self.pid)
        for k in ("directory", "ranking", "price_positioning", "vendor_questions", "visit_sequence", "bibliography"):
            self.assertIn(k, rep)
        self.assertEqual(len(rep["visit_sequence"]), len(rep["ranking"]["shortlist"]))
        self.assertTrue(all(rep["vendor_questions"][s["entity_id"]] for s in rep["ranking"]["shortlist"]))
        self.assertIn("Coverage is not claimed to be complete", rep["directory"]["coverage_statement"])


class DuplicateAndIncompleteTests(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS()
        self.pid = bridal(self.app)["id"]

    def test_name_normalisation(self):
        self.assertEqual(normalize_name("Rimple & Harpreet Narula Couture"), normalize_name("Rimple and Harpreet Narula"))
        self.assertEqual(normalize_name("Talking Threads Flagship Store"), normalize_name("Talking Threads"))

    def test_duplicate_not_created(self):
        n0 = self.app.s.one("SELECT COUNT(*) n FROM entities WHERE project_id=?", [self.pid])["n"]
        e, created = discovery.upsert_entity(self.app.s, self.pid, {"name": "Rimple and Harpreet Narula Couture",
                                                                     "at_location": "yes"}, None, 24, "2026-10-01")
        self.assertFalse(created)
        self.assertEqual(n0, self.app.s.one("SELECT COUNT(*) n FROM entities WHERE project_id=?", [self.pid])["n"])

    def test_incomplete_entity_not_ranked(self):
        e, created = discovery.upsert_entity(self.app.s, self.pid, {"name": "Brand New Label", "at_location": "yes"},
                                             None, 24, "2026-10-01")
        self.assertTrue(created)
        self.app.rescore(self.pid)
        r = self.app.ranking(self.pid)
        ex = next(x for x in r["excluded"] if x["entity_id"] == e["id"])
        self.assertIn("Too little evidence", ex["reason"])
        gaps = [g["entity_id"] for g in self.app.project(self.pid)["ledger"]["coverage_gaps"]]
        self.assertIn(e["id"], gaps)

    def test_stale_listing_stays_unverified(self):
        e, _ = discovery.upsert_entity(self.app.s, self.pid, {"name": "Old Boutique", "at_location": "yes"},
                                       None, 24, "2019-01-01")
        self.assertEqual(e["discovery_status"], "unverified")


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS()
        self.pid = bridal(self.app)["id"]
        self.items = self.app.calibration_items(self.pid)

    def _item(self, attr, val):
        return next(i for i in self.items if val in (i["attributes"].get(attr) or []))

    def test_inference_needs_repeated_signals(self):
        p = self.app.prefs
        for _ in range(2):
            p.add_signal(DEFAULT_USER, "fashion.bridal", "fabric", "velvet", 1, "calibration")
        self.assertEqual(p.recompute_inferred(DEFAULT_USER, "fashion.bridal")["inferred"], [])
        p.add_signal(DEFAULT_USER, "fashion.bridal", "fabric", "velvet", 1, "calibration")
        self.assertEqual(p.recompute_inferred(DEFAULT_USER, "fashion.bridal")["inferred"], ["fabric:velvet"])
        row = next(r for r in p.list(DEFAULT_USER) if r["key"] == "fabric:velvet")
        self.assertEqual(row["kind"], "inferred")
        self.assertLess(row["confidence"], 1.0)

    def test_signals_never_overwrite_explicit(self):
        p = self.app.prefs
        for _ in range(5):
            p.add_signal(DEFAULT_USER, "fashion.bridal", "aesthetic", "vintage", -1, "calibration")
        res = p.recompute_inferred(DEFAULT_USER, "fashion.bridal")
        self.assertEqual(res["conflicts"][0]["value"], "vintage")
        explicit = next(r for r in p.list(DEFAULT_USER) if r["key"] == "aesthetic" and r["kind"] == "explicit")
        self.assertIn("vintage", explicit["value"])

    def test_confirm_promotes_to_explicit(self):
        p = self.app.prefs
        for _ in range(3):
            p.add_signal(DEFAULT_USER, "fashion.bridal", "fabric", "velvet", 1, "calibration")
        p.recompute_inferred(DEFAULT_USER, "fashion.bridal")
        inf = next(r for r in p.list(DEFAULT_USER) if r["key"] == "fabric:velvet")
        p.confirm_inferred(inf["id"])
        eff = p.effective(DEFAULT_USER, "fashion.bridal")
        self.assertEqual(eff["likes"]["fabric"]["velvet"], 1.0)

    def test_calibration_flow_changes_scores(self):
        velvet = self._item("fabric", "velvet")
        before = {r["entity_id"]: r["breakdown"]["score_mid"] for r in self.app.s.all("SELECT * FROM entity_scores WHERE project_id=?", [self.pid])}
        for _ in range(3):
            self.app.calibrate(self.pid, velvet["id"], "like")
        after = {r["entity_id"]: r["breakdown"]["score_mid"] for r in self.app.s.all("SELECT * FROM entity_scores WHERE project_id=?", [self.pid])}
        self.assertNotEqual(before, after)

    def test_scope_isolation_and_sensitive(self):
        p = self.app.prefs
        p.set(DEFAULT_USER, "health", "condition", "private", sensitive=True)
        eff = p.effective(DEFAULT_USER, "fashion.bridal")
        self.assertNotIn("condition", eff["scalars"])
        self.assertFalse(any(r["key"] == "condition" for r in p.list(DEFAULT_USER)))


class ScoringUnitTests(unittest.TestCase):
    def test_range_fit(self):
        pref = {"min": 100000, "max": 150000}
        self.assertEqual(scoring.range_fit({"min": 120000, "max": 200000}, pref)["rating"], 5)
        self.assertEqual(scoring.range_fit({"min": 149999, "max": 250000}, pref)["rating"], 4)
        self.assertEqual(scoring.range_fit({"min": 255000}, pref)["rating"], 1)
        self.assertIsNone(scoring.range_fit(None, pref)["rating"])
        self.assertEqual(scoring.range_fit({"min": 200, "max": 500}, {"max": 400}, "covers")["rating"], 5)
        self.assertEqual(scoring.range_fit({"min": 100, "max": 250}, {"max": 400}, "covers")["rating"], 2)

    def test_attribute_match(self):
        likes = {"aesthetic": {"vintage": 1.0}, "historical_influence": {"*": 0.8}}
        dislikes = {"aesthetic": {"contemporary": 0.7}}
        hit = scoring.attribute_match({"aesthetic": ["vintage"], "historical_influence": ["mughal"]}, "inference", likes, dislikes, ["aesthetic", "historical_influence"])
        clash = scoring.attribute_match({"aesthetic": ["contemporary"]}, "inference", likes, dislikes, ["aesthetic"])
        self.assertGreater(hit["rating"], clash["rating"])
        self.assertEqual(hit["basis"], "inference")


class DiscoveryRunTests(unittest.TestCase):
    def test_run_skips_without_providers(self):
        app = LifeOS()
        pid = bridal(app)["id"]
        from lifeos.web import Fetcher

        def offline(url, timeout):
            raise ConnectionError("offline")
        run = app.start_run(pid, background=False, providers={
            "llm": LLM(), "search": Search(), "fetcher": Fetcher(transport=offline, min_interval=0, retries=0)})
        self.assertEqual(app.run(run["id"])["status"], "skipped")

    def test_run_with_providers_records_entities_and_cost(self):
        app = LifeOS()
        pid = bridal(app)["id"]
        prof = app.profile("bridal_designer_research")
        results = [{"url": "https://news.example.com/a", "title": "New store", "snippet": "...", "published_at": "2026-10-01"}]
        llm = FakeLLM([{"name": "Fresh Label", "kind": "designer_label", "at_location": "yes", "address": "H5/9",
                        "source_url": "https://news.example.com/a", "evidence": "Opened recently"},
                       {"name": "Rimple and Harpreet", "kind": "designer_label", "at_location": "yes",
                        "source_url": "https://news.example.com/a"},
                       {"name": "Some Cafe", "kind": "restaurant", "at_location": "yes", "source_url": "https://news.example.com/a"}])
        usage, log = Usage(), []
        res = discovery.run_discovery(app.s, app.s.get("research_projects", pid), prof, llm, FakeSearch(results), usage, log)
        self.assertEqual(res["created"], 1)  # duplicate merged, restaurant excluded
        fresh = app.s.one("SELECT * FROM entities WHERE project_id=? AND name='Fresh Label'", [pid])
        self.assertEqual(fresh["discovery_status"], "verified")
        self.assertGreater(usage.as_dict()["tokens_in"], 0)


class SecondDomainAcceptanceTest(unittest.TestCase):
    """The proof of reuse: a Noida venue project on the same engine, configuration only."""

    def test_wedding_venues_noida(self):
        app = LifeOS()
        draft = app.draft_project("Find wedding venues around Noida for 300-400 guests, outdoor lawn, under 2500 per plate")
        self.assertEqual(draft["profile_id"], "wedding_venue_research")
        self.assertEqual(draft["status"], "draft")
        pid = draft["id"]
        app.confirm_requirements(pid, {"budget": {"min": None, "max": 2500, "currency": "INR"},
                                       "guest_count": {"min": 300, "max": 400}})
        prof = app.profile("wedding_venue_research")
        # Simulated discovery output (test fixtures, clearly fake names)
        llm = FakeLLM([{"name": "Test Lawn A", "kind": "lawn", "at_location": "yes", "source_url": "https://x.example/1"},
                       {"name": "Test Banquet B", "kind": "banquet_hall", "at_location": "yes", "source_url": "https://x.example/1"}])
        discovery.run_discovery(app.s, app.s.get("research_projects", pid), prof, llm,
                                FakeSearch([{"url": "https://x.example/1", "title": "t", "snippet": "s", "published_at": "2026-10-01"}]),
                                Usage(), [])
        for name, cap, plate, setting in [("Test Lawn A", 500, 2200, ["outdoor_lawn"]), ("Test Banquet B", 250, 1800, ["indoor_banquet"])]:
            e = app.s.one("SELECT * FROM entities WHERE project_id=? AND name=?", [pid, name])
            app.s.update("entities", e["id"], {"attributes": {"tags": {"setting": setting},
                                                              "guest_capacity": {"min": 100, "max": cap},
                                                              "per_plate_inr": {"min": plate, "max": plate + 600}}})
            app.set_assessment(e["id"], "logistics", 4, "Fixture", "evidence", by="research")
        app.prefs.set(DEFAULT_USER, "events.venue", "setting", ["outdoor_lawn"])
        app.rescore(pid)
        r = app.ranking(pid)
        self.assertEqual(r["shortlist"][0]["name"], "Test Lawn A")
        crit = {c["criterion_id"] for c in r["ranking"][0]["criteria"]}
        self.assertEqual(crit, {"capacity_fit", "budget_fit", "setting_match", "logistics", "customer_experience"})
        # bridal preferences did not leak into venue scoring
        eff = app.prefs.effective(DEFAULT_USER, "events.venue")
        self.assertNotIn("aesthetic", eff["likes"])

    def test_third_domain_by_config_only(self):
        app = LifeOS(load_seed=False)
        p = copy.deepcopy(load_builtin()["wedding_venue_research"])
        p.update(id="healthcare_provider_research", domain="health.providers", label="Doctor research",
                 entity_type="clinic", entity_label="doctor / clinic", triggers=["doctor", "clinic", "dermatologist"])
        p["evaluation"]["criteria"] = [
            {"id": "fee_fit", "label": "Consultation fee", "weight": 0.4, "method": "range_fit", "entity_field": "fee_inr", "preference_key": "budget_fee"},
            {"id": "patient_experience", "label": "Patient experience", "weight": 0.6, "method": "assessed"}]
        app.save_profile(p)
        draft = app.draft_project("Find a dermatologist in Saket under ₹1500")
        self.assertEqual(draft["profile_id"], "healthcare_provider_research")


class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from http.server import ThreadingHTTPServer
        from lifeos.server import API, make_handler
        cls.app = LifeOS()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(API(cls.app)))
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, path, body=None, method=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     method=method or ("POST" if body is not None else "GET"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_endpoints(self):
        pid = self.call("/api/projects")[0]["id"]
        self.assertTrue(self.call(f"/api/projects/{pid}")["ledger"]["entities"])
        rk = self.call(f"/api/projects/{pid}/ranking")
        eid = rk["shortlist"][0]["entity_id"]
        self.assertTrue(self.call(f"/api/entities/{eid}")["findings"])
        self.assertTrue(self.call(f"/api/projects/{pid}/calibration"))
        prefs = self.call("/api/preferences?scope=fashion.bridal")
        self.assertIn("effective", prefs)
        budget = next(p for p in prefs["preferences"] if p["key"] == "budget")
        self.call(f"/api/preferences/{budget['id']}", {"value": {"min": 100000, "max": 175000}}, "PATCH")
        self.assertTrue(self.call("/api/history")["decisions"])
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn(b"LifeOS", r.read())


if __name__ == "__main__":
    unittest.main()
