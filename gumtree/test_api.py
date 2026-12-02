"""Offline tests for the transport's reading of the sites' answers
(gumtree/fetch.py) and for the endpoint logic (gumtree/api.py), with the
network and the cache replaced by fakes (the answers are the fixtures).

    python -m pytest gumtree/test_api.py -q
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from gumtree import api, fetch, parsers, schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
UK_SELLER = "e6c2788bdbd658b69402e95108198d89"


def raw(name):
    opener = gzip.open if name.endswith(".gz") else open
    with opener(os.path.join(FX, name), "rt", encoding="utf-8") as f:
        return f.read()


def fixture(name):
    return json.loads(raw(name))


def page_of(name):
    """A gumtree.com page as fetch hands it over, built around a saved state."""
    from urllib.parse import quote
    return 'window.clientData = "' + quote(raw(f"{name}.state.json.gz"), safe="") + '";'


def ask(schema, fn, **query):
    data, error = load_query(schema, {key: str(value) for key, value in query.items()})
    assert error is None, error
    return fn(**data)


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(api, "cached_call", lambda namespace, data, fn, ttl, **kw: fn(**data))
    api._tree_store.clear()


# ---- the transport: reading an answer --------------------------------------------------

def test_error_classes_follow_the_shared_taxonomy():
    assert issubclass(fetch.GumtreeBlocked, Blocked) and issubclass(fetch.GumtreeBlocked, fetch.GumtreeUpstreamError)
    assert issubclass(fetch.GumtreeUpstreamError, UpstreamError)
    assert issubclass(fetch.GumtreeBadRequest, BadRequest) and issubclass(fetch.GumtreeNotFound, NotFound)
    assert not issubclass(fetch.GumtreeNotFound, UpstreamError)


@pytest.mark.parametrize("status, body, location, kind", [
    (247, raw("uk_challenge_247.html"), None, fetch.GumtreeBlocked),          # the firewall's script challenge
    (200, raw("uk_challenge_247.html"), None, fetch.GumtreeBlocked),          # the same page under another status
    (403, "", None, fetch.GumtreeBlocked), (429, "", None, fetch.GumtreeBlocked),
    (404, raw("uk_not_found_404.html.gz"), None, fetch.GumtreeNotFound),
    (410, "", None, fetch.GumtreeNotFound),                                   # a removed ad
    (302, "", "/for-sale?adRemoved=true", fetch.GumtreeNotFound),             # an ad the site never had
    (301, "", "https://www.gumtree.com/error/404", fetch.GumtreeNotFound),
    (301, "", "https://www.gumtree.com/laptops/uk", fetch.GumtreeUpstreamError),
    (400, "", None, fetch.GumtreeBadRequest), (500, "oops", None, fetch.GumtreeUpstreamError),
])
def test_classify_uk(status, body, location, kind):
    with pytest.raises(kind) as error:
        fetch.classify_uk(status, body, "thing", location)
    assert type(error.value) is kind


def test_classify_uk_passes_a_real_page():
    assert fetch.classify_uk(200, raw("uk_search_page.html.gz"), "search") is None
    assert fetch.is_challenge(200, raw("uk_search_page.html.gz")) is False


def test_same_site_moves():
    assert fetch._same_site_move(301, "https://www.gumtree.com/for-sale/laptops/uk") == "https://www.gumtree.com/for-sale/laptops/uk"
    assert fetch._same_site_move(301, "/for-sale/laptops/uk") == "https://www.gumtree.com/for-sale/laptops/uk"
    assert fetch._same_site_move(303, "/for-sale/laptops/trade/uk/srpsearch+laptop").endswith("/srpsearch+laptop")
    for status, location in ((302, "https://www.gumtree.com/for-sale?adRemoved=true"), (301, "https://www.gumtree.com/error/404"),
                             (301, "https://example.com/x"), (301, None), (200, "https://www.gumtree.com/x")):
        assert fetch._same_site_move(status, location) is None


@pytest.mark.parametrize("status, body, kind", [
    (403, "", fetch.GumtreeBlocked), (403, raw("au_challenge_403.html.gz"), fetch.GumtreeBlocked), (429, "", fetch.GumtreeBlocked),
    (404, raw("au_ad_not_found.txt"), fetch.GumtreeNotFound), (400, "Invalid value for parameter 'adId'", fetch.GumtreeBadRequest),
    (503, "<html>", fetch.GumtreeUpstreamError),
])
def test_classify_au(status, body, kind):
    with pytest.raises(kind) as error:
        fetch.classify_au(status, body, "thing")
    assert type(error.value) is kind
    assert fetch.classify_au(200, "{}", "thing") is None


def test_uk_url():
    assert fetch.uk_url("/search", [["search_category", "laptops"], ["q", "thinkpad x1"], ["page", 2], ["x", None]]) == \
        "https://www.gumtree.com/search?search_category=laptops&q=thinkpad%20x1&page=2"
    assert fetch.uk_url("/p/x/£60/1") == "https://www.gumtree.com/p/x/%C2%A360/1"


def test_the_headers_are_the_pages_own():
    assert fetch.UK_PAGE_HEADERS["sec-fetch-dest"] == "document" and "user-agent" not in fetch.UK_PAGE_HEADERS
    assert fetch.AU_SITE_HEADERS["referer"].startswith("https://www.gumtree.com.au/s-")     # the search call needs a search page
    assert fetch.AU_API_HEADERS["origin"] == "https://www.gumtree.com.au"
    for headers in (fetch.UK_PAGE_HEADERS, fetch.UK_AJAX_HEADERS, fetch.AU_SITE_HEADERS, fetch.AU_API_HEADERS):
        assert "accept-language" not in headers and "cookie" not in headers


class FakeResponse:
    def __init__(self, status, text="", headers=None, cookies=()):
        self.status_code, self.text, self.headers = status, text, headers or {}
        self.set_cookies = cookies


class FakeSession:
    """A session whose answers are read from a list; it records what it was asked."""
    answers, asked = [], []

    def __init__(self):
        self.cookies = FakeJar()

    def get(self, url, headers=None, timeout=None, allow_redirects=True, data=None):
        FakeSession.asked.append((url, dict(headers or {}), dict(self.cookies.values)))
        answer = FakeSession.answers.pop(0)
        for name, value in answer.set_cookies:
            self.cookies.set(name, value, "www.gumtree.com.au")
        return answer

    post = get

    def close(self):
        pass


class FakeJar:
    def __init__(self):
        self.values = {}

    def set(self, name, value, domain=None):
        self.values[name] = value

    def clear(self):
        self.values.clear()

    @property
    def jar(self):
        return [type("Cookie", (), {"name": n, "value": v})() for n, v in self.values.items()]


@pytest.fixture
def fake_net(monkeypatch):
    FakeSession.answers, FakeSession.asked = [], []
    monkeypatch.setattr(fetch.egress, "exit_session", lambda exit=None, impersonate="chrome", **kw: FakeSession())
    monkeypatch.setattr(fetch.time if hasattr(fetch, "time") else __import__("time"), "sleep", lambda s: None)
    monkeypatch.setattr(config, "GUMTREE_EXIT", "gateway:gb")
    monkeypatch.setattr(config, "GUMTREE_AU_EXIT", "direct")
    fetch.reset()
    yield FakeSession
    fetch.reset()


def test_a_challenge_is_retried_on_a_new_session(fake_net):
    fake_net.answers = [FakeResponse(247, raw("uk_challenge_247.html")), FakeResponse(200, raw("uk_search_page.html.gz"))]
    html = fetch.fetch_uk_page("/search", [["q", "laptop"]])
    assert "window.clientData" in html and len(fake_net.asked) == 2
    assert all(cookies == {} for _, _, cookies in fake_net.asked)        # a gateway request carries no cookie of the last


def test_a_page_without_its_data_is_a_block(fake_net):
    fake_net.answers = [FakeResponse(200, "<html>hello</html>")] * config.MAX_RETRIES
    with pytest.raises(fetch.GumtreeBlocked, match="without its data"):
        fetch.fetch_uk_page("/search")
    assert len(fake_net.asked) == config.MAX_RETRIES                      # a block: every attempt is spent on it


def test_an_answer_that_cannot_be_read_is_retried(fake_net):
    fake_net.answers = [FakeResponse(200, "<html>hello</html>"), FakeResponse(200, raw("uk_locations_man.json"))]
    assert fetch.fetch_uk_locations("man")["locationList"] and len(fake_net.asked) == 2
    fake_net.asked.clear()
    fake_net.answers = [FakeResponse(200, '{"code": 500}'), FakeResponse(200, raw("uk_suggestions_lapt.json"))]
    assert fetch.fetch_uk_suggestions("lapt")["hits"] and len(fake_net.asked) == 2
    fake_net.asked.clear()
    fake_net.answers = [FakeResponse(200, "{}", cookies=[("machId", "token-1")]), FakeResponse(200, '{"data": {}}'),
                        FakeResponse(200, raw("au_search_no_result.json"))]
    assert "results" in fetch.fetch_au_search([["keywords", "x"]])["data"] and len(fake_net.asked) == 3
    fake_net.asked.clear()
    fake_net.answers = [FakeResponse(200, "{}"), FakeResponse(200, raw("au_ad_laptop.json"))]
    assert fetch.fetch_au_ad("1346041753")["id"] == 1346041753 and len(fake_net.asked) == 2


def test_a_missing_ad_is_not_retried(fake_net):
    fake_net.answers = [FakeResponse(302, "", {"location": "https://www.gumtree.com/for-sale?adRemoved=true"})]
    with pytest.raises(fetch.GumtreeNotFound):
        fetch.fetch_uk_ad("1999999999")
    assert len(fake_net.asked) == 1 and fake_net.asked[0][0] == "https://www.gumtree.com/p/ad/ad/1999999999"


def test_a_search_link_is_followed_to_its_full_form(fake_net):
    fake_net.answers = [FakeResponse(301, "", {"location": "https://www.gumtree.com/for-sale/laptops/uk?sort=date"}),
                        FakeResponse(200, raw("uk_search_page.html.gz"))]
    fetch.fetch_uk_page("/laptops/uk", [["sort", "date"]], moves=2)
    assert [url for url, _, _ in fake_net.asked] == ["https://www.gumtree.com/laptops/uk?sort=date",
                                                     "https://www.gumtree.com/for-sale/laptops/uk?sort=date"]


@pytest.mark.parametrize("status, body, expected", [
    (200, raw("uk_phone_revealed.json"), "07378592054"), (400, raw("uk_phone_not_revealed.json"), None),
    (401, "", None), (200, "", None),
])
def test_the_phone_reveal(fake_net, status, body, expected):
    fake_net.answers = [FakeResponse(status, body)]
    assert fetch.fetch_uk_phone("1805606031", "token-of-the-page", "https://www.gumtree.com/p/a/b/1805606031") == expected
    url, headers, _ = fake_net.asked[0]
    assert url.endswith("/ajax/motors/reveal/number/1805606031") and headers["x-gumtree-token"] == "token-of-the-page"
    assert headers["x-requested-with"] == "XMLHttpRequest" and headers["referer"].endswith("/1805606031")


def test_the_phone_reveal_sends_an_ascii_referer(fake_net):
    fake_net.answers = [FakeResponse(200, raw("uk_phone_revealed.json"))]
    fetch.fetch_uk_phone("1", None, "https://www.gumtree.com/p/removal-services/man-and-van-from-£60ph/1")
    headers = fake_net.asked[0][1]
    assert headers["referer"] == "https://www.gumtree.com/p/removal-services/man-and-van-from-%C2%A360ph/1"
    assert "x-gumtree-token" not in headers


def test_one_search_token_serves_every_call_and_is_replaced_when_refused(fake_net):
    search = raw("au_search_no_result.json")
    fake_net.answers = [FakeResponse(200, "{}", cookies=[("machId", "token-1")]), FakeResponse(200, search), FakeResponse(200, search)]
    fetch.fetch_au_search([["keywords", "x"]])
    fetch.fetch_au_search([["keywords", "y"]])
    assert [url.split("?")[0].rsplit("/", 1)[1] for url, _, _ in fake_net.asked] == ["j-auto-suggest.json", "search.json", "search.json"]
    assert fake_net.asked[1][2] == {"machId": "token-1"} and fake_net.asked[2][2] == {"machId": "token-1"}
    fetch._search_tokens.min_interval = 0
    fake_net.asked.clear()
    fake_net.answers = [FakeResponse(403, ""), FakeResponse(200, "{}", cookies=[("machId", "token-2")]), FakeResponse(200, search)]
    fetch.fetch_au_search([["keywords", "z"]])
    assert fake_net.asked[-1][2] == {"machId": "token-2"}


def test_the_older_ad_call_may_have_nothing(fake_net):
    fake_net.answers = [FakeResponse(503, "<html>Service Unavailable</html>")]
    assert fetch.fetch_au_ad_extras("1999999999") is None
    fake_net.answers = [FakeResponse(404, raw("au_ad_not_found.txt"))]
    with pytest.raises(fetch.GumtreeNotFound):
        fetch.fetch_au_ad("1999999999")


# ---- the endpoints, over the fixtures --------------------------------------------------

@pytest.fixture
def uk(monkeypatch):
    """gumtree.com answering from the fixtures; `asked` records every page asked for."""
    asked, pages = [], {"search": "uk_search_laptop"}

    def fetch_page(path, params=None, label=None, moves=0):
        asked.append((path, [list(p) for p in params or []]))
        return page_of(pages["search"])

    monkeypatch.setattr(api, "fetch_uk_page", fetch_page)
    monkeypatch.setattr(api, "fetch_uk_ad", lambda ad_id, path=None: page_of(pages.get("ad", "uk_ad_car_trade")))
    monkeypatch.setattr(api, "fetch_uk_seller", lambda seller_id, page=1: page_of(
        "uk_seller_business_page_5" if page > 1 else pages.get("seller", "uk_seller_business")))
    return type("UK", (), {"asked": asked, "pages": pages})


@pytest.fixture
def au(monkeypatch):
    asked, answers = [], {"search": "au_search_cars_toyota.json.gz"}
    monkeypatch.setattr(api, "fetch_au_search", lambda params: asked.append(params) or fixture(answers["search"]))
    monkeypatch.setattr(api, "fetch_au_categories", lambda: fixture("au_categories.json.gz"))
    monkeypatch.setattr(api, "fetch_au_locations", lambda text: fixture("au_locations_syd.json") if "syd" in text.lower() else {})
    monkeypatch.setattr(api, "fetch_au_ad", lambda ad_id: fixture("au_ad_car_dealer.json"))
    monkeypatch.setattr(api, "fetch_au_ad_extras", lambda ad_id: fixture("au_ad_car_dealer_extras.json.gz"))
    monkeypatch.setattr(api, "fetch_au_seller", lambda seller_id: fixture("au_seller_rated.json"))
    monkeypatch.setattr(api, "fetch_au_seller_ads", lambda seller_id, page, size: fixture(
        "au_seller_ads.json" if page == 1 else "au_seller_ads_past_end.json"))
    monkeypatch.setattr(api, "fetch_au_seller_reviews", lambda seller_id, page, size: fixture("au_reviews.json"))
    return type("AU", (), {"asked": asked, "answers": answers})


def test_uk_search(uk):
    found = ask(schemas.AdsSearchSchema, api.ads_search, query="laptop", sort="newest", price_max=500)
    assert uk.asked == [("/search", [["search_category", "all"], ["search_location", "uk"], ["q", "laptop"],
                                     ["max_price", 500], ["sort", "date"]])]
    assert list(found)[:7] == ["country", "query", "category", "location", "radius", "sort", "filters"]
    assert found["country"] == "uk" and found["query"] == "laptop" and found["location"] == "United Kingdom"
    assert len(found["ads"]) == 33 and found["pagination"]["total_count"] == 6673


def test_uk_search_checks_filters_against_the_answer(uk):
    uk.pages["search"] = "uk_search_cars_ford"
    found = ask(schemas.AdsSearchSchema, api.ads_search, category="cars", make="ford", model="focus", year_min=2015)
    assert ["vehicle_make", "ford"] in uk.asked[0][1] and ["min_vehicle_registration_year", "2015"] in uk.asked[0][1]
    assert found["category"] == {"id": None, "slug": "cars", "name": "Cars"}
    with pytest.raises(ValueError, match="no value 'zzzz'"):
        ask(schemas.AdsSearchSchema, api.ads_search, category="cars", make="zzzz")
    uk.pages["search"] = "uk_search_jobs"
    with pytest.raises(ValueError, match="no filter 'vehicle_make'"):
        ask(schemas.AdsSearchSchema, api.ads_search, category="jobs", make="ford")
    with pytest.raises(ValueError, match="seller_type"):
        ask(schemas.AdsSearchSchema, api.ads_search, category="jobs", seller_type="trade")


def test_uk_search_refuses_what_only_the_other_site_takes(uk):
    for query, word in ((dict(ad_type="wanted"), "ad_type"), (dict(limit=48), "limit"), (dict(sort="mileage_asc"), "sort"),
                        (dict(radius=7, location="Leeds"), "radius"), (dict(radius=10), "radius needs a place")):
        with pytest.raises(ValueError, match=word):
            ask(schemas.AdsSearchSchema, api.ads_search, **query)


def test_uk_search_unknown_location_and_category(uk, monkeypatch):
    uk.pages["search"] = "uk_search_unknown_location"
    with pytest.raises(NotFound, match="location 'zzqxjvkw' not found"):
        ask(schemas.AdsSearchSchema, api.ads_search, query="laptop", location="zzqxjvkw")

    def missing(path, params=None, label=None, moves=0):
        raise fetch.GumtreeNotFound("search not found")
    monkeypatch.setattr(api, "fetch_uk_page", missing)
    with pytest.raises(NotFound, match="category 'zzzz' not found"):
        ask(schemas.AdsSearchSchema, api.ads_search, category="zzzz")


def test_uk_search_past_the_end_is_an_empty_page(uk):
    uk.pages["search"] = "uk_search_past_end"
    found = ask(schemas.AdsSearchSchema, api.ads_search, category="laptops", query="laptop", page=50)
    assert found["ads"] != [] or found["pagination"]["page"] == 50          # page 50 itself exists…
    monkey = parsers.parse_uk_search(json.loads(raw("uk_search_past_end.state.json.gz")), 51)
    assert monkey["ads"] == []                                              # …page 51 is answered as page 1: empty


def test_uk_search_link(uk):
    ask(schemas.AdsSearchSchema, api.ads_search, query="https://www.gumtree.com/laptops/uk/page3?sort=date", seller_type="trade", page=2)
    assert uk.asked == [("/laptops/uk/page2", [["sort", "date"], ["seller_type", "trade"]])]
    with pytest.raises(ValueError, match="names them in its own path"):
        ask(schemas.AdsSearchSchema, api.ads_search, query="https://www.gumtree.com/laptops/uk", category="cars")


def test_au_search(au):
    found = ask(schemas.AdsSearchSchema, api.ads_search, category=18320, make="Toyota", sort="newest")
    assert found["country"] == "au" and found["category"] == {"id": 18320, "slug": None, "name": "Cars, Vans & Utes"}
    assert au.asked[-1] == [["categoryId", 18320], ["attributeMap[cars.carmake_s]", "toyota"], ["pageNum", 1],
                            ["pageSize", 24], ["sortByName", "date"]]
    assert found["filters"] == [{"key": "carmake", "value": "Toyota"}] and len(found["ads"]) == 24
    assert found["pagination"] == {"page": 1, "items_per_page": 24, "total_pages": 50, "total_count": 13684}


def test_au_search_refusals(au):
    for query, word, kind in (
            (dict(category=18320, with_photos="true"), "with_photos", ValueError),
            (dict(category=18320, limit=30), "limit", ValueError),
            (dict(category=18320, sort="nearest"), "sort", ValueError),
            (dict(country="au", make="toyota"), "need a category", ValueError),
            (dict(category=18320, radius=20), "radius needs a place", ValueError),
            (dict(category=18320, fuel_type="diesel|hybrid"), "one value per filter", ValueError),
            (dict(category=99999999), "category '99999999' not found", NotFound),
            (dict(category=18320, location="nowhere"), "location 'nowhere' not found", NotFound),
            (dict(category=18320, make="toyota", sort="relevance"), "'relevance' is not offered", ValueError)):
        with pytest.raises(kind, match=word):
            ask(schemas.AdsSearchSchema, api.ads_search, **query)


def test_au_place_names_prefer_the_region(au):
    assert api._fetch_place("sydney")["name"] == "Sydney Region, NSW"
    assert api._fetch_place("Inner Sydney")["name"] == "Inner Sydney, NSW"
    assert api._fetch_place("syd")["name"] == "Inner Sydney, NSW"            # nothing named so: the site's first
    assert api._fetch_place("nowhere") is None


def test_au_postcode_is_placed_by_the_sites_own_search(au, monkeypatch):
    looked = []
    monkeypatch.setattr(api, "fetch_au_locations", lambda text: looked.append(text) or {"_3003795": "Sydney, NSW 2000"})
    for query, sent in ((dict(category=18553, location="2000"), 3003795),           # a postcode: a name, not a place id
                        (dict(category=18553, location="3003435"), 3003435),        # a place id
                        (dict(query="https://www.gumtree.com.au/s-laptops/sydney/c18553l3003435"), 3003435)):
        with pytest.raises(NotFound):                                               # the fixture searched all of Australia
            ask(schemas.AdsSearchSchema, api.ads_search, **query)
        assert ["locationId", sent] in au.asked[-1]
    assert looked == ["2000"]


def test_a_link_and_a_country_must_agree(uk, au):
    with pytest.raises(ValueError, match="uk was asked for"):
        ask(schemas.AdsDetailsSchema, api.ads_details, ad="https://www.gumtree.com.au/web/listing/laptops/1346041753", country="uk")
    with pytest.raises(ValueError, match="both gumtree.com and gumtree.com.au"):
        ask(schemas.AdsSearchSchema, api.ads_search, query="https://www.gumtree.com/laptops/uk", category=18553)


def test_uk_details_and_the_phone(uk, monkeypatch):
    calls = []
    monkeypatch.setattr(api, "fetch_uk_phone", lambda ad_id, token, link: calls.append(ad_id) or "07000000000")
    ad = ask(schemas.AdsDetailsSchema, api.ads_details, ad="1805334413")
    assert list(ad)[0] == "country" and ad["phone"] == "0149477XXXX" and ad["is_phone_revealed"] is False
    ad = ask(schemas.AdsDetailsSchema, api.ads_details, ad="1805334413", include_phone="true")
    assert ad["phone"] == "01494776333" and ad["is_phone_revealed"] is True and calls == []     # the page already held it
    uk.pages["ad"] = "uk_ad_for_sale_business"
    ad = ask(schemas.AdsDetailsSchema, api.ads_details, ad="1510871434", include_phone="true")
    assert ad["phone"] == "07000000000" and calls == ["1510871434"]                              # one Reveal call
    monkeypatch.setattr(api, "fetch_uk_phone", lambda ad_id, token, link: None)                  # the site asks for a sign-in
    ad = ask(schemas.AdsDetailsSchema, api.ads_details, ad="1510871434", include_phone="true")
    assert ad["phone"] == "0752297XXXX" and ad["is_phone_revealed"] is False
    uk.pages["ad"] = "uk_ad_job"
    assert ask(schemas.AdsDetailsSchema, api.ads_details, ad="9000072651", include_phone="true")["phone"] is None


def test_details_of_an_ad_that_is_not_there(uk, au, monkeypatch):
    uk.pages["ad"] = "uk_ad_missing"
    with pytest.raises(NotFound, match="ad 1999999999 not found on gumtree.com: .*country=au"):
        ask(schemas.AdsDetailsSchema, api.ads_details, ad="1999999999")

    def missing(ad_id):
        raise fetch.GumtreeNotFound("x")
    monkeypatch.setattr(api, "fetch_au_ad", missing)
    with pytest.raises(NotFound, match="not found on gumtree.com.au"):
        ask(schemas.AdsDetailsSchema, api.ads_details, ad="1999999999", country="au")


def test_au_details_and_similar(au):
    ad = ask(schemas.AdsDetailsSchema, api.ads_details, ad="https://www.gumtree.com.au/web/listing/cars-vans-utes/1345135372")
    assert ad["country"] == "au" and ad["website"] == "https://www.jarvissubaru.com.au" and ad["phone"] is None
    with pytest.raises(ValueError, match="include_phone"):
        ask(schemas.AdsDetailsSchema, api.ads_details, ad="1345135372", country="au", include_phone="true")
    similar = ask(schemas.AdsSimilarSchema, api.ads_similar, ad="1345135372", country="au", limit=3)
    assert similar["count"] == 3 and similar["ad_id"] == 1345135372 and similar["country"] == "au"


def test_uk_seller_endpoints(uk):
    seller = ask(schemas.SellersDetailsSchema, api.sellers_details, seller=UK_SELLER)
    assert seller["id"] == UK_SELLER and seller["rating"]["count"] == 63 and "website" in seller
    ads = ask(schemas.SellersAdsSchema, api.sellers_ads, seller=UK_SELLER)
    assert ads["seller_name"] == "Junior" and len(ads["ads"]) == 25 and ads["pagination"]["total_pages"] == 4
    past = ask(schemas.SellersAdsSchema, api.sellers_ads, seller=UK_SELLER, page=99)        # never asked upstream
    assert past["ads"] == [] and past["pagination"] == {"page": 99, "items_per_page": 25, "total_pages": 4, "total_count": 76}
    reviews = ask(schemas.SellersReviewsSchema, api.sellers_reviews, seller=UK_SELLER)
    assert len(reviews["reviews"]) == 25 and reviews["rating"]["count"] == 63
    assert reviews["pagination"] == {"page": 1, "items_per_page": 25, "total_pages": 1, "total_count": 25}
    assert ask(schemas.SellersReviewsSchema, api.sellers_reviews, seller=UK_SELLER, page=2)["reviews"] == []
    for schema, fn in ((schemas.SellersAdsSchema, api.sellers_ads), (schemas.SellersReviewsSchema, api.sellers_reviews)):
        with pytest.raises(ValueError, match="limit"):
            ask(schema, fn, seller=UK_SELLER, limit=10)
    uk.pages["seller"] = "uk_ad_missing"
    with pytest.raises(NotFound, match="seller .* not found on gumtree.com"):
        ask(schemas.SellersDetailsSchema, api.sellers_details, seller="0" * 32)


def test_au_seller_endpoints(au):
    seller = ask(schemas.SellersDetailsSchema, api.sellers_details, seller="9153078271446")
    assert seller["country"] == "au" and seller["rating"]["count"] == 92
    ads = ask(schemas.SellersAdsSchema, api.sellers_ads, seller="9153078271446", limit=12)
    assert len(ads["ads"]) == 12 and ads["pagination"]["items_per_page"] == 12
    past = ask(schemas.SellersAdsSchema, api.sellers_ads, seller="9153078271446", page=9)
    assert past["ads"] == [] and past["pagination"]["total_count"] == 65        # the profile's own count stands in
    reviews = ask(schemas.SellersReviewsSchema, api.sellers_reviews, seller="9153078271446", limit=10)
    assert len(reviews["reviews"]) == 10 and reviews["pagination"]["total_count"] == 92 and reviews["feedback_tags"]


def test_categories(uk, au):
    uk.pages["search"] = "uk_search_categories_all"
    top = ask(schemas.CategoriesListSchema, api.categories_list)
    assert top["country"] == "uk" and len(top["categories"]) == 7 and top["count"] == 7 + 115 and top["parent"] is None
    assert uk.asked[-1][1][0] == ["search_category", "all"]
    tree = ask(schemas.CategoriesListSchema, api.categories_list, country="au")
    assert tree["count"] == 625 and len(tree["categories"]) == 18
    cars = ask(schemas.CategoriesListSchema, api.categories_list, category="Cars & Vehicles", country="au")
    assert cars["parent"] == {"id": 9299, "name": "Cars & Vehicles"} and cars["path"] == [{"id": 9299, "name": "Cars & Vehicles"}]
    leaf = ask(schemas.CategoriesListSchema, api.categories_list, category=18553)
    assert leaf["categories"] == [] and [p["id"] for p in leaf["path"]] == [20045, 18309, 18553]


def test_category_filters(uk, au):
    uk.pages["search"] = "uk_search_cars_ford"
    found = ask(schemas.CategoriesFiltersSchema, api.categories_filters, category="cars", make="ford")
    assert found["chosen"] == [{"key": "vehicle_make", "value": "ford"}] and found["count"] == len(found["filters"])
    assert "vehicle_model" in {f["key"] for f in found["filters"]} and found["sorts"][0]["value"] == "relevance"
    found = ask(schemas.CategoriesFiltersSchema, api.categories_filters, category=18320, make="toyota")
    assert found["category"]["name"] == "Cars, Vans & Utes" and "upstream" not in json.dumps(found)
    assert {"carmake", "carmodel", "caryear", "forsaleby"} <= {f["key"] for f in found["filters"]}
    assert found["filters"][0]["key"] == "carmake" or "carmake" in [f["key"] for f in found["filters"]]
    with pytest.raises(ValueError, match="no filter 'nope'"):
        ask(schemas.CategoriesFiltersSchema, api.categories_filters, category=18320, filters="nope:1")


def test_suggestions_and_locations(monkeypatch):
    monkeypatch.setattr(api, "fetch_uk_suggestions", lambda text: fixture("uk_suggestions_lapt.json"))
    monkeypatch.setattr(api, "fetch_au_suggestions", lambda text: fixture("au_suggestions_lap.json"))
    monkeypatch.setattr(api, "fetch_uk_locations", lambda text: fixture("uk_locations_none.json"))
    monkeypatch.setattr(api, "fetch_au_locations", lambda text: fixture("au_locations_syd.json"))
    assert ask(schemas.SearchSuggestionsSchema, api.search_suggestions, query="lapt")["count"] == 10
    assert ask(schemas.SearchSuggestionsSchema, api.search_suggestions, query="lap", country="au")["suggestions"][0]["text"] == "laptop"
    assert ask(schemas.LocationsSearchSchema, api.locations_search, query="zz") == {"country": "uk", "query": "zz", "count": 0, "locations": []}
    assert ask(schemas.LocationsSearchSchema, api.locations_search, query="syd", country="au")["count"] == 8


def test_what_the_pages_do_not_show_stays_off():
    assert config.GUMTREE_HIDDEN_LOCATION is False and config.GUMTREE_AU_DEALER_PHONE is False
