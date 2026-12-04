"""Tests for web fetching, automatic vendor research and Places verification.

All network traffic is simulated with recorded-style fixtures for fictional
brands, so the suite runs offline and fast.
"""
import json
import unittest

from lifeos.providers import LLM, Places, Search, Usage
from lifeos.research import enrich, presence
from lifeos.service import DEFAULT_USER, LifeOS
from lifeos.web import Fetcher, FetchBlocked
from lifeos.web import extract as X

CENTER = {"lat": 28.5267, "lng": 77.1846}


class FakeWeb:
    """A tiny in-memory web: url -> (status, content_type, body)."""

    def __init__(self, pages: dict):
        self.pages = pages
        self.hits: list[str] = []

    def __call__(self, url, timeout):
        self.hits.append(url)
        if url not in self.pages:
            return 404, "text/html", b"", url
        status, ctype, body = self.pages[url]
        if isinstance(body, Exception):
            raise body
        return status, ctype, body.encode() if isinstance(body, str) else body, url


def shopify_home(collections=("bridal-lehengas", "festive")):
    links = "".join(f'<a href="/collections/{c}">{c}</a>' for c in collections)
    return (f'<html><head><title>Atelier</title><script src="https://cdn.shopify.com/x.js"></script>'
            f'<script>Shopify.currency = {{"active":"INR","rate":"1.0"}};</script></head><body>{links}</body></html>')


def shopify_json(products):
    return json.dumps({"products": [
        {"title": t, "handle": t.lower().replace(" ", "-"), "product_type": pt, "tags": tags,
         "body_html": f"<p>{body}</p>", "variants": [{"price": str(price)}]} for t, pt, tags, body, price in products]})


BRIDAL = [
    ("Mehr Bridal Lehenga", "Lehenga", ["bridal"], "Hand zardozi on raw silk with Mughal motifs in maroon.", 245000),
    ("Noor Bridal Lehenga", "Lehenga", "bridal, couture", "Gota patti on velvet.", 310000),
    ("Rang Bridal Lehenga Set", "Lehenga", [], "Banarasi brocade with woven zari.", 275000),
]
LIGHT = [
    ("Gulab Lehenga", "Lehenga", ["festive"], "Light organza lehenga with resham.", 95000),
    ("Chand Kurta Set", "Kurta", [], "Chanderi kurta.", 28000),
]


class FetcherTests(unittest.TestCase):
    def test_robots_blocks(self):
        web = FakeWeb({"https://a.test/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /private"),
                       "https://a.test/ok": (200, "text/html", "<p>hi</p>")})
        f = Fetcher(transport=web, min_interval=0)
        self.assertTrue(f.get("https://a.test/ok").ok)
        with self.assertRaises(FetchBlocked):
            f.get("https://a.test/private/page")
        self.assertNotIn("https://a.test/private/page", web.hits)

    def test_retry_then_success_and_cache(self):
        app = LifeOS(load_seed=False)
        calls = {"n": 0}

        def flaky(url, timeout):
            if url.endswith("robots.txt"):
                return 404, "text/plain", b"", url
            calls["n"] += 1
            if calls["n"] == 1:
                return 503, "text/html", b"", url
            return 200, "text/html; charset=utf-8", "<p>₹1,20,000</p>".encode(), url
        f = Fetcher(app.s, transport=flaky, min_interval=0)
        self.assertEqual(f.get("https://b.test/p").status, 200)
        self.assertEqual(calls["n"], 2)
        again = Fetcher(app.s, transport=flaky, min_interval=0).get("https://b.test/p")
        self.assertTrue(again.from_cache)
        self.assertEqual(calls["n"], 2)

    def test_non_text_dropped(self):
        web = FakeWeb({"https://c.test/robots.txt": (404, "", ""), "https://c.test/x.jpg": (200, "image/jpeg", b"\xff\xd8")})
        self.assertEqual(Fetcher(transport=web, min_interval=0).get("https://c.test/x.jpg").text, "")


class ExtractTests(unittest.TestCase):
    def test_jsonld_products(self):
        html = '''<script type="application/ld+json">{"@context":"https://schema.org","@graph":[
          {"@type":"Product","name":"Ivory Bridal Lehenga","offers":{"@type":"Offer","price":"185000","priceCurrency":"INR"}}]}</script>'''
        p = X.jsonld_products(html)
        self.assertEqual(p[0]["price"], 185000)
        self.assertEqual(p[0]["currency"], "INR")

    def test_price_mentions_units_and_context(self):
        text = "Bridal Lehenga\nStarting at ₹2.5 lakh\nKurta sets from Rs. 18,000\nReception gown INR 95,000"
        m = X.price_mentions(text, ["bridal"])
        self.assertEqual([x["price"] for x in m], [250000])

    def test_tagging_whole_words(self):
        vocab = {"fabric": ["net", "velvet"], "embroidery_style": ["zardozi"]}
        tags = X.tag_text("Hand zardosi on velvet; not internet ready", vocab, {"zardozi": ["zardosi"]})
        self.assertEqual(tags, {"fabric": ["velvet"], "embroidery_style": ["zardozi"]})


class EnrichTests(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS(load_seed=False)
        draft = self.app.draft_project("Bridal lehenga designers at Ambawatta One, budget 1-1.5 lakh")
        self.pid = draft["id"]
        self.app.confirm_requirements(self.pid, {})
        self.profile = self.app.profile("bridal_designer_research")
        self.ent = self.app.s.insert("entities", {"project_id": self.pid, "name": "Atelier Test", "normalized_name": "atelier test",
                                                  "kind": "designer_label", "discovery_status": "verified", "in_scope": 1,
                                                  "official_url": "https://atelier.test/x", "attributes": {}, "discovered_at": "2026-11-22"})

    def run_enrich(self, web, llm=None):
        f = Fetcher(self.app.s, transport=web, min_interval=0)
        log = []
        res = enrich.enrich_entity(self.app.s, self.app.s.get("research_projects", self.pid), self.profile,
                                   self.app.s.get("entities", self.ent["id"]), f, llm or LLM(), Search(), Usage(), log)
        return res, log, self.app.s.get("entities", self.ent["id"])

    def test_shopify_bridal_prices_and_tags(self):
        web = FakeWeb({
            "https://atelier.test/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /checkout"),
            "https://atelier.test/": (200, "text/html", shopify_home()),
            "https://atelier.test/collections/bridal-lehengas/products.json?limit=250": (200, "application/json", shopify_json(BRIDAL)),
            "https://atelier.test/products.json?limit=250&page=1": (200, "application/json", shopify_json(BRIDAL + LIGHT)),
            "https://atelier.test/products.json?limit=250&page=2": (200, "application/json", json.dumps({"products": []})),
        })
        res, log, e = self.run_enrich(web)
        price = e["attributes"]["bridal_price_inr"]
        self.assertEqual((price["min"], price["max"], price["confidence"]), (245000, 310000, "high"))
        self.assertIn("zardozi", e["attributes"]["tags"]["embroidery_style"])
        self.assertIn("mughal", e["attributes"]["tags"]["historical_influence"])
        self.assertEqual(e["attributes"]["tag_basis"], "evidence")
        f = self.app.s.one("SELECT * FROM research_findings WHERE entity_id=? AND category='commercial'", [e["id"]])
        self.assertEqual(f["evidence_type"], "verified_fact")
        self.assertIsNotNone(f["source_id"])
        items = self.app.s.all("SELECT * FROM collection_items WHERE entity_id=?", [e["id"]])
        self.assertEqual(len(items), 3)  # only bridal pieces, not the light lehenga or kurta

    def test_light_pieces_never_become_bridal_price(self):
        web = FakeWeb({
            "https://atelier.test/robots.txt": (404, "", ""),
            "https://atelier.test/": (200, "text/html", shopify_home(("festive",))),
            "https://atelier.test/products.json?limit=250&page=1": (200, "application/json", shopify_json(LIGHT)),
        })
        res, log, e = self.run_enrich(web)
        self.assertNotIn("bridal_price_inr", e["attributes"])
        f = self.app.s.one("SELECT * FROM research_findings WHERE entity_id=? AND category='commercial'", [e["id"]])
        self.assertIn("not used as the bridal price", f["content"])

    def test_html_site_with_jsonld_and_text_prices(self):
        home = '<html><body><a href="/bridal-couture">Bridal Couture</a><a href="/about">About</a></body></html>'
        bridal = ('<html><body><h1>Bridal Couture</h1>'
                  '<script type="application/ld+json">{"@type":"Product","name":"Heirloom Bridal Lehenga",'
                  '"description":"Vintage zardozi on raw silk","offers":{"price":"198000","priceCurrency":"INR"}}</script></body></html>')
        web = FakeWeb({"https://atelier.test/robots.txt": (404, "", ""), "https://atelier.test/": (200, "text/html", home),
                       "https://atelier.test/bridal-couture": (200, "text/html", bridal)})
        res, log, e = self.run_enrich(web)
        self.assertEqual(e["attributes"]["bridal_price_inr"]["min"], 198000)
        self.assertEqual(e["attributes"]["bridal_price_inr"]["confidence"], "medium")  # one item only
        self.assertNotIn("https://atelier.test/about", web.hits)

    def test_page_text_fallback(self):
        home = '<a href="/lehenga">Lehengas</a>'
        page = "<div><h2>Bridal lehenga</h2><p>Starting at ₹1.8 lakh</p></div><p>Festive lehenga from ₹60,000</p>"
        web = FakeWeb({"https://atelier.test/robots.txt": (404, "", ""), "https://atelier.test/": (200, "text/html", home),
                       "https://atelier.test/lehenga": (200, "text/html", page)})
        res, log, e = self.run_enrich(web)
        self.assertEqual(e["attributes"]["bridal_price_inr"]["min"], 180000)

    def test_foreign_currency_skipped(self):
        home = shopify_home().replace('"active":"INR"', '"active":"USD"')
        web = FakeWeb({"https://atelier.test/robots.txt": (404, "", ""), "https://atelier.test/": (200, "text/html", home),
                       "https://atelier.test/collections/bridal-lehengas/products.json?limit=250": (200, "application/json", shopify_json(BRIDAL))})
        res, log, e = self.run_enrich(web)
        self.assertNotIn("bridal_price_inr", e["attributes"])
        self.assertTrue(any("not priced in INR" in (l.get("detail") or "") for l in log))

    def test_robots_disallow_whole_site(self):
        web = FakeWeb({"https://atelier.test/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /")})
        res, log, e = self.run_enrich(web)
        self.assertTrue(res.get("blocked"))
        self.assertEqual(web.hits, ["https://atelier.test/robots.txt"])

    def test_llm_fallback_rejects_invented_prices(self):
        class FakeLLM(LLM):
            name = "fake"

            def json(self, system, user, schema_hint, usage):
                return {"items": [{"title": "Rani Bridal Lehenga", "price_text": "₹2,40,000", "is_item": True},
                                  {"title": "Made-up Bridal", "price_text": "₹99,000", "is_item": True}]}
        home = '<a href="/bridal">Bridal</a>'
        page = "<p>Rani Bridal Lehenga</p><p>Price on request</p><span>₹2,40,000</span>"
        web = FakeWeb({"https://atelier.test/robots.txt": (404, "", ""), "https://atelier.test/": (200, "text/html", home),
                       "https://atelier.test/bridal": (200, "text/html", page)})
        res, log, e = self.run_enrich(web, FakeLLM())
        self.assertEqual(e["attributes"]["bridal_price_inr"]["min"], 240000)
        self.assertEqual(e["attributes"]["bridal_price_inr"]["max"], 240000)


class FakePlaces(Places):
    name = "fake_places"

    def __init__(self, listings):
        self.listings = listings
        self.queries = []

    def search(self, query, center, radius_m, usage, max_pages=1):
        self.queries.append(query)
        usage.add("google_places")
        q = query.lower()
        return [p for p in self.listings if any(w in q for w in p["_match"])]


def listing(name, lat, lng, match, rating=4.6, count=120, status="OPERATIONAL", reviews=None, types=("clothing_store",), website=None):
    return {"place_id": "pid_" + name.replace(" ", "_"), "name": name, "address": f"{name} address", "lat": lat, "lng": lng,
            "types": list(types), "rating": rating, "rating_count": count, "status": status, "website": website,
            "maps_url": f"https://www.google.com/maps/place/?q=place_id:pid_{name.replace(' ', '_')}",
            "reviews": reviews or [], "_match": match}


class PlacesTests(unittest.TestCase):
    def setUp(self):
        self.app = LifeOS(load_seed=False)
        d = self.app.draft_project("Bridal lehenga designers at Ambawatta One, budget 1-1.5 lakh")
        self.pid = d["id"]
        self.app.confirm_requirements(self.pid, {})
        self.profile = self.app.profile("bridal_designer_research")

    def ent(self, name, status="unverified"):
        return self.app.s.insert("entities", {"project_id": self.pid, "name": name, "normalized_name": name.lower(),
                                              "kind": "designer_label", "discovery_status": status, "in_scope": 1,
                                              "attributes": {}, "discovered_at": "2026-11-22"})

    def verify(self, e, places):
        return presence.verify_entity(self.app.s, self.app.s.get("research_projects", self.pid), self.profile,
                                      self.app.s.get("entities", e["id"]), places, Usage(), [])

    def test_distance_classification(self):
        places = FakePlaces([
            listing("Inside Label", 28.5268, 77.1847, ["inside label"]),
            listing("Nextdoor Label - Qutab Garden", 28.5290, 77.1850, ["nextdoor label"]),
            listing("Faraway Label", 28.5298, 77.1913, ["faraway label"]),
        ])
        a, b, c = self.ent("Inside Label"), self.ent("Nextdoor Label"), self.ent("Faraway Label", "likely")
        self.assertEqual(self.verify(a, places)["relation"], "at")
        self.assertEqual(self.verify(b, places)["relation"], "adjacent")
        self.assertEqual(self.verify(c, places)["relation"], "elsewhere")
        get = lambda e: self.app.s.get("entities", e["id"])  # noqa: E731
        self.assertEqual(get(a)["discovery_status"], "verified")
        self.assertEqual(get(b)["discovery_status"], "verified")
        self.assertEqual(get(c)["discovery_status"], "unverified")
        self.assertIn("km from the location", get(c)["notes"])

    def test_closed_store_goes_out_of_scope(self):
        e = self.ent("Shut Label", "verified")
        self.verify(e, FakePlaces([listing("Shut Label", 28.5267, 77.1846, ["shut label"], status="CLOSED_PERMANENTLY")]))
        self.assertEqual(self.app.s.get("entities", e["id"])["discovery_status"], "out_of_scope")

    def test_reviews_themes_and_assessment(self):
        reviews = [{"rating": 5, "text": "Beautiful embroidery and helpful staff"},
                   {"rating": 1, "text": "Delivery was two weeks late and they never respond to calls"},
                   {"rating": 5, "text": "Perfect fit after one fitting"}]
        e = self.ent("Review Label")
        self.verify(e, FakePlaces([listing("Review Label", 28.5267, 77.1846, ["review label"], 4.8, 300, reviews=reviews)]))
        rv = self.app.s.one("SELECT * FROM reviews WHERE entity_id=?", [e["id"]])
        themes = {(t["theme"], t["polarity"]) for t in rv["themes"]}
        self.assertIn(("delivery timelines", "negative"), themes)
        self.assertIn(("workmanship", "positive"), themes)
        a = self.app.s.one("SELECT * FROM evaluation_criteria WHERE entity_id=? AND criterion_id='customer_experience'", [e["id"]])
        self.assertEqual(a["rating"], 4.5)
        self.assertEqual(a["assessed_by"], "research")

    def test_user_assessment_not_overwritten(self):
        e = self.ent("Mine Label")
        self.app.set_assessment(e["id"], "customer_experience", 2, "Bad experience in person", by="user")
        self.verify(e, FakePlaces([listing("Mine Label", 28.5267, 77.1846, ["mine label"], 4.9, 500)]))
        a = self.app.s.one("SELECT * FROM evaluation_criteria WHERE entity_id=? AND criterion_id='customer_experience'", [e["id"]])
        self.assertEqual((a["rating"], a["assessed_by"]), (2, "user"))

    def test_too_few_ratings_not_scored(self):
        self.assertIsNone(presence.rating_to_scale(5.0, 4, []))
        self.assertEqual(presence.rating_to_scale(4.8, 905, []), 4.5)

    def test_places_discovery(self):
        places = FakePlaces([
            listing("New Couture - Ambawatta", 28.5266, 77.1845, ["designer", "bridal", "lehenga", "couture", "boutique", "saree", "fashion"]),
            listing("Ambawatta One", 28.5267, 77.1846, ["designer"], types=("shopping_mall",)),
            listing("Distant Boutique", 28.60, 77.20, ["boutique"]),
        ])
        res = presence.discover_places(self.app.s, self.app.s.get("research_projects", self.pid), self.profile, places, Usage(), [])
        names = [e["name"] for e in self.app.s.all("SELECT name FROM entities WHERE project_id=?", [self.pid])]
        self.assertEqual(names, ["New Couture"])
        self.assertEqual(res["created"], 1)


class EndToEndTest(unittest.TestCase):
    """Full run: Places discovery → verification → official-site research → ranking."""

    def test_full_run(self):
        app = LifeOS(load_seed=False)
        d = app.draft_project("Bridal lehenga designers at Ambawatta One, budget 1-1.5 lakh, vintage royal")
        pid = d["id"]
        app.confirm_requirements(pid, {})
        app.prefs.set(DEFAULT_USER, "fashion.bridal", "aesthetic", ["vintage", "old_world_royal"])
        everything = ["designer", "bridal", "lehenga", "couture", "boutique", "saree", "fashion", "atelier", "loom"]
        places = FakePlaces([
            listing("Atelier Test", 28.5268, 77.1847, everything, 4.7, 210, website="https://atelier.test/"),
            listing("Loom House", 28.5265, 77.1844, everything, 4.2, 40, website="https://loom.test/"),
        ])
        web = FakeWeb({
            "https://atelier.test/robots.txt": (404, "", ""),
            "https://atelier.test/": (200, "text/html", shopify_home()),
            "https://atelier.test/collections/bridal-lehengas/products.json?limit=250": (200, "application/json", shopify_json(BRIDAL)),
            "https://loom.test/robots.txt": (404, "", ""),
            "https://loom.test/": (200, "text/html", '<a href="/bridal">Bridal</a>'),
            "https://loom.test/bridal": (200, "text/html", "<h2>Royal bridal lehenga</h2><p>₹1,40,000</p>"),
        })
        run = app.start_run(pid, "full", background=False, providers={
            "llm": LLM(), "search": Search(), "places": places, "fetcher": Fetcher(app.s, transport=web, min_interval=0)})
        r = app.run(run["id"])
        self.assertEqual(r["status"], "done", r["log"])
        self.assertGreater(r["usage"]["calls"]["google_places"], 0)
        ents = {e["name"]: e for e in app.s.all("SELECT * FROM entities WHERE project_id=?", [pid])}
        self.assertEqual(set(ents), {"Atelier Test", "Loom House"})
        self.assertEqual(ents["Loom House"]["attributes"]["bridal_price_inr"]["min"], 140000)
        rk = app.ranking(pid)
        self.assertEqual(rk["shortlist"][0]["name"], "Loom House")  # within budget beats over-budget
        self.assertTrue(any(s["name"] == "Atelier Test" for s in rk["excluded"] + rk["shortlist"]))


if __name__ == "__main__":
    unittest.main()
