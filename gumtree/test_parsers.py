"""Offline tests for gumtree/parsers.py and gumtree/queries.py against the
captures in fixtures/ (taken 2026-11-28 and 2026-12-02).

    python -m pytest gumtree/test_parsers.py -q
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gumtree import parsers, queries, refs  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

AD_ROW_KEYS = ["id", "title", "link", "description", "price", "category", "location", "image", "images", "image_count",
               "has_video", "posted_at", "posted_ago", "seller", "attributes", "ad_type", "status", "is_featured",
               "is_urgent", "is_premium", "is_highlighted", "is_bumped", "favourite_count", "has_delivery"]


def text(name):
    path = os.path.join(FIXTURES, name)
    opener = gzip.open if name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return f.read()


def load(name):
    return json.loads(text(name))


def state(name):
    return load(f"{name}.state.json.gz")


def attribute(ad, key):
    return next(a["value"] for a in ad["attributes"] if a["key"] == key)


def no_empty_strings(value, path="$"):
    """Every missing value is null, never '' (the response rules)."""
    if isinstance(value, dict):
        for key, item in value.items():
            assert key == key.lower() and " " not in key, f"{path}.{key}"
            no_empty_strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            no_empty_strings(item, f"{path}[{index}]")
    else:
        assert value != "", path


# ---- gumtree.com: the page's data ------------------------------------------------------

def test_page_state_reads_the_page():
    found = parsers.page_state(text("uk_search_page.html.gz"))
    assert parsers.page_type(found) == "srp"
    assert len(found["resultsPage"]["searchAds"]) >= 25


@pytest.mark.parametrize("html", ["", None, "<html>no data</html>", 'window.clientData = "%7Bnot json"'])
def test_page_state_of_a_page_without_data(html):
    assert parsers.page_state(html) is None


def test_challenge_and_error_pages_carry_no_list():
    assert parsers.page_state(text("uk_challenge_247.html")) is None
    not_found = parsers.page_state(text("uk_not_found_404.html.gz"))
    assert parsers.page_type(not_found) == "error-404"
    assert parsers.parse_uk_seller(not_found, "0" * 32) is None
    assert parsers.parse_uk_ad(not_found) is None


# ---- gumtree.com: search ---------------------------------------------------------------

def test_uk_search_rows():
    found = parsers.parse_uk_search(state("uk_search_laptop"), 1)
    assert found["pagination"] == {"page": 1, "items_per_page": 25, "total_pages": 50, "total_count": 6673}
    assert len(found["ads"]) == 33 and sum(ad["is_featured"] for ad in found["ads"]) == 5
    assert found["suggested_keywords"][:2] == ["laptop bag", "laptop stand"]
    ad = found["ads"][0]
    assert list(ad) == AD_ROW_KEYS
    assert ad["id"] == 1805043923 and ad["title"] == "Apple MacBook Pro M5 Laptop"
    assert ad["link"] == "https://www.gumtree.com/p/macs/apple-macbook-pro-m5-laptop/1805043923"
    assert ad["price"] == {"amount": 1495, "currency": "GBP", "text": "£1,495.00", "type": None, "period": None,
                           "is_negotiable": None, "previous_text": None, "note": None, "buyer_protection_fee": None}
    assert ad["category"] == {"id": 702, "name": "Apple Laptops", "slug": "macs"}
    assert ad["location"]["name"] == "Leicester" and ad["location"]["area"] == "Leicestershire"
    assert ad["posted_at"] == "2026-11-16T17:50:08Z" and ad["posted_ago"] == "11 days ago"
    assert ad["seller"] == {"id": None, "user_id": 79390864, "account_id": 78840012, "name": None, "type": "private",
                            "is_business": False}
    assert attribute(ad, "common_for_sale_condition") == "New"
    assert ad["status"] == "live" and ad["is_featured"] is True
    no_empty_strings(found)


def test_uk_coordinates_only_where_the_ad_shows_its_map():
    rows = parsers.parse_uk_search(state("uk_search_cars_ford"), 1)["ads"]
    shown = [ad for ad in rows if ad["location"]["is_map_shown"]]
    hidden = [ad for ad in rows if not ad["location"]["is_map_shown"]]
    assert shown and all(ad["location"]["latitude"] is not None for ad in shown)
    assert all(ad["location"]["latitude"] is None and ad["location"]["longitude"] is None for ad in hidden)
    assert parsers.uk_ad_row({"id": 1, "latitude": 51.5, "longitude": -0.1, "visibleOnMap": False})["location"]["latitude"] is None
    assert any(row.get("adPostCode") for row in state("uk_search_cars_ford")["resultsPage"]["searchAds"])    # in the data, not on the page
    assert "postcode" not in json.dumps(rows)


def test_uk_job_rows_have_no_price():
    rows = parsers.parse_uk_search(state("uk_search_jobs"), 1)["ads"]
    assert rows and all(ad["price"]["amount"] is None and ad["price"]["currency"] is None for ad in rows)
    raw = state("uk_search_jobs")["resultsPage"]["searchAds"][-1]
    assert {"job_level", "job_lang"} <= {a["key"] for a in raw["attributes"] if a["value"] == "List()"}     # an empty list, as the site prints it
    assert attribute(rows[-1], "job_hours") == "Part Time" and "job_level" not in {a["key"] for a in rows[-1]["attributes"]}
    assert "List()" not in json.dumps(rows)
    no_empty_strings(rows)


def test_uk_rent_rows_carry_the_period():
    rows = parsers.parse_uk_search(state("uk_search_rent_london"), 1)["ads"]
    assert {ad["price"]["period"] for ad in rows} <= {"month", "week", None}
    assert any(ad["price"]["period"] == "month" for ad in rows)


def test_uk_no_result_and_past_end():
    nothing = parsers.parse_uk_search(state("uk_search_no_result"), 1)
    assert nothing["ads"] == [] and nothing["pagination"]["total_count"] == 0
    assert len(nothing["nearby_ads"]) == 10                              # the site fills the page with ads from nearby
    past = parsers.parse_uk_search(state("uk_search_past_end"), 51)      # the site answered page 1
    assert past["ads"] == [] and past["nearby_ads"] == []
    assert past["pagination"] == {"page": 51, "items_per_page": 25, "total_pages": 50, "total_count": 4799}


def test_uk_applied_names_what_was_searched():
    applied = parsers.uk_applied(state("uk_search_cars_ford"))
    assert applied["category"] == {"slug": "cars", "name": "Cars"} and applied["sort"] == "date"
    assert {"key": "vehicle_make", "value": "ford"} in applied["filters"]
    assert applied["location"] == "United Kingdom" and [p["slug"] for p in applied["location_path"]] == ["uk"]
    unknown = parsers.uk_applied(state("uk_search_unknown_location"))
    assert unknown["location"] == "zzqxjvkw" and len(unknown["location_path"]) == 1    # the whole UK was searched
    placed = parsers.uk_applied(state("uk_search_rent_london"))
    assert [p["slug"] for p in placed["location_path"]] == ["uk", "england", "london"]


def test_uk_filters_and_sorts():
    filters = {f["key"]: f for f in parsers.parse_uk_filters(state("uk_search_cars_ford"))}
    assert "search_category" not in filters and "search_location" not in filters
    assert filters["vehicle_make"]["type"] == "choice" and len(filters["vehicle_make"]["values"]) == 96
    assert filters["vehicle_make"]["values"][0] == {"value": "abarth", "name": "Abarth", "count": 276}
    assert filters["vehicle_model"]["type"] == "multi_choice"            # listed because a make is chosen
    assert {"value": "FOCUS", "name": "FOCUS", "count": 3244} in filters["vehicle_model"]["values"]
    assert filters["vehicle_registration_year"]["type"] == "range" and "2020" in filters["vehicle_registration_year"]["min_values"]
    assert filters["price"]["type"] == "range" and filters["photos_filter"]["type"] == "flag"
    assert parsers.uk_filter_keys("price", state("uk_search_cars_ford")["resultsPage"]["filtersDictionary"]["price"]) == ("min_price", "max_price")
    assert [s["value"] for s in parsers.parse_uk_sorts(state("uk_search_cars_ford"))] == ["relevance", "newest", "price_asc", "price_desc", "nearest"]
    no_empty_strings(list(filters.values()))


def test_uk_categories():
    found = parsers.parse_uk_categories(state("uk_search_categories_all"))
    assert found["path"] == [] and [c["slug"] for c in found["categories"]][:2] == ["for-sale", "cars-vans-motorbikes"]
    top = found["categories"][0]
    assert {k: v for k, v in top.items() if k != "subcategories"} == {
        "id": None, "slug": "for-sale", "name": "For Sale", "link": "https://www.gumtree.com/search?search_category=for-sale",
        "ads_count": 1478533, "parent": None}
    assert len(top["subcategories"]) == 23                               # the second level, from the site's own menu
    assert top["subcategories"][0] == {"id": None, "slug": "kitchen-appliances", "name": "Appliances",
                                       "link": "https://www.gumtree.com/search?search_category=kitchen-appliances",
                                       "ads_count": None, "parent": "for-sale", "subcategories": []}
    deep = parsers.parse_uk_categories(state("uk_search_cars_ford"))
    assert [p["slug"] for p in deep["path"]] == ["cars-vans-motorbikes", "cars"]


# ---- gumtree.com: one ad ---------------------------------------------------------------

def test_uk_ad_business_seller():
    ad = parsers.parse_uk_ad(state("uk_ad_for_sale_business"))
    assert ad["id"] == 1510871434 and ad["price"]["amount"] == 780
    assert ad["link"].endswith("/1510871434") and ad["category"] == {"id": 81, "name": "PC Laptops & Netbooks", "slug": "laptops"}
    assert ad["description"].startswith("MSI Cyborg i7") and "\r" not in ad["description"]
    assert ad["posted_at"] == "2026-10-01T16:06:20Z" and ad["expires_at"] == "2026-12-30"
    assert ad["created_at"] < ad["posted_at"] < ad["modified_at"]
    assert ad["phone"] == "0752297XXXX" and ad["is_phone_revealed"] is False and ad["website"] is None
    seller = ad["seller"]
    assert seller["id"] == "e6c2788bdbd658b69402e95108198d89" and seller["user_id"] == 8681080
    assert seller["link"] == "https://www.gumtree.com/profile/account/e6c2788bdbd658b69402e95108198d89"
    assert seller["type"] == "business" and seller["is_business"] is True and seller["member_for"] == "14+ years" and seller["member_since"] is None
    assert seller["rating"] == {"average": 4.92, "count": 63, "breakdown": {"5": 61, "4": 1, "3": 0, "2": 0, "1": 1}, "source": "gumtree"}
    assert len(seller["feedback_tags"]) == 8 and seller["feedback_tags"][0] == {"name": "Friendly", "type": "positive", "count": 46}
    assert seller["ads_count"] == 3820 and seller["last_active_at"] == "2026-11-27T08:49:22Z"
    assert ad["location"]["latitude"] is None and ad["location"]["is_map_shown"] is False and "postcode" not in ad["location"]
    assert ad["job"] is None and ad["vehicle_check"] is None and ad["attribute_groups"] == []
    no_empty_strings(ad)


def test_uk_ad_private_seller_is_sparse():
    ad = parsers.parse_uk_ad(state("uk_ad_for_sale_private"))
    assert ad["seller"]["type"] == "private" and ad["seller"]["rating"] is None and ad["seller"]["feedback_tags"] == []
    assert ad["reviews"] == [] and ad["skills"] == [] and ad["videos"] == []
    no_empty_strings(ad)


def test_uk_ad_dealer_car():
    raw = state("uk_ad_car_trade")
    ad = parsers.parse_uk_ad(raw)
    assert ad["phone"] == "0149477XXXX" and ad["is_phone_revealed"] is False      # what the page shows before its Reveal
    assert parsers.uk_phone_of(raw) == ("01494776333", True)                       # what its Reveal shows, already in the page
    assert parsers.uk_reveal_token(raw).startswith("eyJ")
    assert [g["name"] for g in ad["attribute_groups"]][:2] == ["Key Information", "Performance"]
    assert attribute(ad, "vehicle_make") == "Mini" and ad["image_count"] == 24
    mileage = next(a for a in ad["attributes"] if a["key"] == "vehicle_mileage")
    assert mileage["value"] == "78000" and mileage["unit"] == "miles"
    assert ad["location"]["latitude"] == 51.7108 and ad["location"]["is_map_shown"] is True
    assert ad["vehicle_check"] == {"is_checked": False, "is_extended_check": False, "is_not_written_off": None,
                                   "is_not_imported": None, "has_original_number_plate": None, "has_original_colour": None}
    assert ad["seller"]["type"] == "trade"
    no_empty_strings(ad)


def test_uk_ad_hidden_location_stays_behind_its_switch():
    raw = state("uk_ad_for_sale_private")
    assert "postcode" not in parsers.parse_uk_ad(raw)["location"]
    assert parsers.parse_uk_ad(raw, show_hidden_location=True)["location"]["postcode"] == raw["adDetails"]["postcode"]


def test_uk_ad_car_with_a_vehicle_check():
    ad = parsers.parse_uk_ad(state("uk_ad_car_private"))
    assert ad["vehicle_check"]["is_checked"] is True and ad["seller"]["type"] == "private"
    assert "vrm" not in json.dumps(ad)                                             # the plate is sent encrypted: not for reading


def test_uk_ad_job():
    ad = parsers.parse_uk_ad(state("uk_ad_job"))
    assert ad["price"]["amount"] is None
    assert ad["job"] == {"company": "Luke", "employment_type": "part_time", "salary_text": "Up to £7 per hour",
                         "salary_min": None, "salary_max": 7, "salary_period": "hour", "salary_currency": "GBP",
                         "is_remote": False, "industry": "Market Research & Telemarketing"}
    assert ad["seller"]["user_id"] is None and ad["phone"] is None and ad["is_phone_revealed"] is None
    no_empty_strings(ad)


def test_uk_ad_agency_website():
    ad = parsers.parse_uk_ad(state("uk_ad_property_agency"))
    assert ad["website"] == "https://www.hanover.scot" and ad["seller"]["type"] == "agency"
    assert ad["price"]["amount"] == 442.63 and ad["price"]["period"] == "month"
    assert list(ad)[list(ad).index("contact_name"):][:5] == ["contact_name", "contact_methods", "website", "phone", "is_phone_revealed"]


def test_uk_ad_service_with_reviews():
    ad = parsers.parse_uk_ad(state("uk_ad_service_reviews"))
    assert ad["skills"][:2] == ["Man & Van Services", "Removal Companies"]
    assert ad["highlights"] == ["ID Verified", "Operates in Portsmouth, Hampshire", "Posting since 2009"]
    assert ad["seller"]["rating"] == {"average": 4.9, "count": 317, "breakdown": None, "source": "google"}
    assert ad["seller"]["is_id_verified"] is True and ad["seller"]["logo"].startswith("https://img.gumtree.com/")
    review = ad["reviews"][0]
    assert review["rating"] == 5 and review["source"] == "google" and review["reviewer"]["name"] == "HW dV"
    assert review["posted_at"] == "2026-10-29T09:27:40Z" and review["text"].startswith("Gavin and his team")
    no_empty_strings(ad)


def test_uk_ad_that_is_not_there():
    assert parsers.parse_uk_ad(state("uk_ad_removed_410")) is None
    missing = state("uk_ad_missing")                    # where the redirect of a missing ad lands
    assert parsers.parse_uk_ad(missing) is None and parsers.page_type(missing) == "srp"


def test_uk_similar_ads():
    rows = parsers.parse_uk_similar(state("uk_ad_for_sale_business"))
    assert len(rows) == 10 and all(list(ad) == AD_ROW_KEYS for ad in rows)


# ---- gumtree.com: sellers --------------------------------------------------------------

def test_uk_seller_business():
    raw = state("uk_seller_business")
    seller = parsers.parse_uk_seller(raw, "e6c2788bdbd658b69402e95108198d89")
    assert seller["name"] == "Junior" and seller["country"] == "uk" and seller["is_business"] is True
    assert seller["location"] == {"name": "Sunderland", "area": "Tyne and Wear", "state": None}
    assert seller["rating"]["count"] == 63 and seller["active_ads_count"] == 76 and seller["total_ads_count"] == 3820
    assert seller["categories"] == [{"name": "For Sale", "ads_count": 3820}]
    ads = parsers.parse_uk_seller_ads(raw, 1)
    assert len(ads["ads"]) == 25 and ads["pagination"] == {"page": 1, "items_per_page": 25, "total_pages": 4, "total_count": 76}
    reviews = parsers.parse_uk_reviews(raw)
    assert len(reviews) == 25                           # the page carries the latest 25 of 63
    assert reviews[0]["reviewer"] == {"id": "2258247cf0ce6630af0563079da52d57", "name": "Gavin",
                                      "link": "https://www.gumtree.com/profile/account/2258247cf0ce6630af0563079da52d57",
                                      "member_since": None, "avatar": None}
    assert reviews[0]["tags"] == ["Friendly"] and reviews[0]["category"] == "PC Laptops & Netbooks"
    no_empty_strings([seller, ads, reviews])


def test_uk_seller_page_past_the_end_and_private():
    past = parsers.parse_uk_seller_ads(state("uk_seller_business_page_5"), 5)
    assert past["ads"] == [] and past["pagination"]["total_pages"] == 4
    private = state("uk_seller_private")
    seller = parsers.parse_uk_seller(private, "a50aedb7c18c637898d33f6590b0837b")
    assert seller["rating"] is None and seller["feedback_tags"] == [] and seller["avatar"].startswith("https://")
    assert parsers.parse_uk_reviews(private) == []


# ---- gumtree.com: completion and the phone ---------------------------------------------

def test_uk_locations():
    rows = parsers.parse_uk_locations(load("uk_locations_man.json"))
    assert rows[0] == {"id": 10000352, "name": "Manchester", "value": "Manchester", "type": "location", "area": "Manchester",
                       "state": None, "latitude": 53.499883, "longitude": -2.280632}
    assert parsers.parse_uk_locations(load("uk_locations_postcode.json"))[0]["type"] == "postcode"
    assert parsers.parse_uk_locations(load("uk_locations_none.json")) == []
    assert parsers.parse_uk_locations(None) == []


def test_uk_suggestions():
    rows = parsers.parse_uk_suggestions(load("uk_suggestions_lapt.json"))
    assert rows[0] == {"text": "laptop", "categories": [{"id": 81, "name": "PC Laptops & Netbooks", "slug": "laptops"},
                                                        {"id": 702, "name": "Apple Laptops", "slug": "macs"}]}
    assert rows[1]["categories"] == [] and "<em>" not in json.dumps(rows)


def test_uk_phone_answers():
    assert load("uk_phone_revealed.json")["valid"] is True and load("uk_phone_revealed.json")["data"].startswith("0")
    assert load("uk_phone_not_revealed.json") == {"valid": False, "expired": False, "data": None, "claims": {"present": False}}


# ---- gumtree.com.au: search ------------------------------------------------------------

def test_au_search_rows():
    found = parsers.parse_au_search(load("au_search_laptops.json.gz"), 1, 24)
    assert found["pagination"] == {"page": 1, "items_per_page": 24, "total_pages": 50, "total_count": 4723}
    assert len(found["ads"]) == 24 + 6 and [ad["is_featured"] for ad in found["ads"]][:7] == [True] * 6 + [False]
    ad = found["ads"][6]
    assert list(ad) == AD_ROW_KEYS
    assert ad["link"] == f"https://www.gumtree.com.au/web/listing/laptops/{ad['id']}"
    assert ad["price"]["currency"] == "AUD" and ad["price"]["type"] in ("fixed", "negotiable")
    assert ad["location"]["country"] == "AU" and ad["location"]["state"] and ad["location"]["latitude"] is None
    assert ad["posted_ago"] and ad["posted_at"] is None and ad["category"]["slug"] == "laptops"
    assert "<" not in (ad["description"] or "")
    no_empty_strings(found)


def test_au_car_rows():
    found = parsers.parse_au_search(load("au_search_cars_toyota.json.gz"), 1, 24)
    ad = next(a for a in found["ads"] if not a["is_featured"])
    assert ad["price"] == {"amount": 15990, "currency": "AUD", "text": "$15,990", "type": "drive_away", "period": None,
                           "is_negotiable": False, "previous_text": None, "note": None, "buyer_protection_fee": None}
    assert attribute(ad, "carmileageinkms").endswith("km") and ad["seller"]["type"] in ("trade", "private")
    assert len(attribute(ad, "vin")) == 17
    assert parsers.au_applied(load("au_search_cars_toyota.json.gz"))["params"]["attributeMap[cars.carmake_s]"] == "toyota"


def test_au_no_result_and_past_end():
    nothing = parsers.parse_au_search(load("au_search_no_result.json"), 1, 24)
    assert nothing["ads"] == [] and nothing["pagination"] == {"page": 1, "items_per_page": 24, "total_pages": 1, "total_count": 0}
    past = parsers.parse_au_search(load("au_search_past_end.json.gz"), 51, 24)        # the site answered page 1
    assert past["ads"] == [] and past["pagination"]["total_pages"] == 50 and past["pagination"]["total_count"] == 4723


def test_au_filters_and_sorts():
    payload = load("au_search_cars_toyota.json.gz")
    filters = parsers.parse_au_filters(payload)
    assert filters["carmake"]["upstream"] == "attributeMap[cars.carmake_s]" and filters["carmake"]["seo"] == ("path", "carmake")
    assert {"value": "toyota_corolla", "name": "Corolla", "count": 1423} in filters["carmodel"]["values"]
    assert filters["caryear"]["type"] == "range"
    assert filters["caryear"]["upstream"] == ("attributeMap[cars.caryear_i_FROM]", "attributeMap[cars.caryear_i_TO]")
    assert filters["forsaleby"]["is_seller_type"] is True and filters["forsaleby"]["seo"] == ("query", "forsaleby")
    assert filters["price_type"]["upstream"] == "priceType"
    assert not {"categoryId", "locationId", "offerType"} & set(filters)
    public = parsers.public_filters(filters)
    assert list(public[0]) == ["key", "name", "type", "values", "min_values", "max_values"]
    assert [s["value"] for s in parsers.parse_au_sorts(payload)] == ["newest", "relevance", "price_asc", "price_desc",
                                                                    "mileage_asc", "mileage_desc", "year_asc", "year_desc"]
    laptops = parsers.parse_au_filters(load("au_search_laptops.json.gz"))
    assert set(laptops) == {"price_type", "condition"} and laptops["condition"]["upstream"] == "attributeMap[laptops.condition_s]"


# ---- gumtree.com.au: one ad ------------------------------------------------------------

def test_au_ad_private():
    ad = parsers.parse_au_ad(load("au_ad_laptop.json"), load("au_ad_laptop_extras.json.gz"))
    assert ad["id"] == 1346041753 and ad["link"] == "https://www.gumtree.com.au/web/listing/laptops/1346041753"
    assert ad["price"]["amount"] == 210 and ad["price"]["currency"] == "AUD" and ad["price"]["type"] == "fixed"
    assert ad["posted_at"] == "2026-12-02T10:13:04Z" and ad["expires_at"] == "2027-01-01T10:13:01Z"
    assert ad["location"]["name"] == "Willetton" and ad["location"]["state"] == "WA" and ad["location"]["address"] == "Willetton, WA"
    assert ad["location"]["latitude"] is None and "postcode" not in ad["location"]          # the ad shows no address
    assert ad["seller"]["id"] == 5893099465525 and ad["seller"]["type"] == "private" and ad["seller"]["is_phone_verified"] is True
    assert ad["seller"]["link"] == "https://www.gumtree.com.au/web/s-user/5893099465525" and ad["seller"]["ads_count"] == 18
    assert ad["phone"] is None and ad["website"] is None and ad["status"] == "active" and ad["ad_type"] == "offer"
    assert attribute(ad, "condition") == "Used" and len(ad["images"]) == ad["image_count"] > 0
    assert "\r" not in ad["description"] and "<br" not in ad["description"]
    no_empty_strings(ad)


def test_au_ad_dealer_car():
    ad = parsers.parse_au_ad(load("au_ad_car_dealer.json"), load("au_ad_car_dealer_extras.json.gz"))
    assert ad["website"] == "https://www.jarvissubaru.com.au" and ad["price"]["note"] == "Excl. Gov. Charges"
    assert ad["seller"]["type"] == "trade" and ad["seller"]["licence_number"] == "MVD195878"
    assert ad["seller"]["address"] == "190 Portrush Rd, Trinity Gardens, SA 5068"
    assert ad["location"]["latitude"] == -34.92919 and ad["location"]["is_map_shown"] is True     # a dealer shows its address
    assert ad["phone"] is None                                                               # the page asks for a sign-in
    assert attribute(ad, "make") == "Toyota" and "nvic" not in {a["key"] for a in ad["attributes"]}
    assert ad["highlights"] == ["Vehicle history"] and ad["contact_methods"] == ["phone", "chat", "sms"]
    switched = parsers.parse_au_ad(load("au_ad_car_dealer.json"), load("au_ad_car_dealer_extras.json.gz"), show_dealer_phone=True)
    assert switched["phone"] == "+61485938163" and switched["is_phone_revealed"] is True
    no_empty_strings(ad)


def test_au_ad_without_the_older_call():
    ad = parsers.parse_au_ad(load("au_ad_laptop.json"), None)
    assert ad["title"].startswith("Dell Latitude 7300") and ad["seller"]["id"] == 5893099465525
    assert attribute(ad, "condition") == "Used" and ad["ad_type"] is None and ad["is_urgent"] is None
    # the link is built from the id alone, and its filler segment is no category
    assert ad["link"] == "https://www.gumtree.com.au/web/listing/ad/1346041753" and ad["category"]["slug"] is None
    assert parsers.parse_au_ad({}, None) is None
    assert text("au_ad_not_found.txt").startswith("Ad for this ID")


def test_au_description_and_dates_are_plain():
    assert parsers._au_description("Line one\n<br>Line two &amp; three") == "Line one\nLine two & three"
    assert parsers._au_description("2 < 3 and plain\r\ntext") == "2 < 3 and plain\ntext"
    assert parsers._au_description("") is None
    assert parsers._au_attributes({"data": {"Registration Expiry": "16/02/2027", "Year": "2022"}}) == [
        {"key": "registration_expiry", "name": "Registration Expiry", "value": "2027-02-16", "unit": None},
        {"key": "year", "name": "Year", "value": "2022", "unit": None}]
    ad = parsers.parse_au_ad(load("au_ad_car_dealer.json"), load("au_ad_car_dealer_extras.json.gz"))
    assert ad["seller"]["member_since"] == "2025-10" and ad["seller"]["member_for"] is None


def test_au_similar_ads():
    rows = parsers.parse_au_similar(load("au_ad_car_dealer_extras.json.gz"))
    assert len(rows) == 10 and all(list(ad) == AD_ROW_KEYS for ad in rows)
    assert parsers.parse_au_similar(None) == []


# ---- gumtree.com.au: sellers -----------------------------------------------------------

def test_au_seller_dealer():
    seller = parsers.parse_au_seller(load("au_seller_dealer.json"))
    assert seller["id"] == 9307653843134 and seller["name"] == "Jarvis Subaru Norwood" and seller["is_business"] is True
    assert seller["website"] == "https://www.jarvissubaru.com.au" and seller["member_since"] == "2025-10" and seller["member_for"] is None
    assert seller["business"] == {"name": "Jarvis Group", "address": "190 Portrush Rd, Trinity Gardens, SA 5068",
                                  "latitude": -34.9291903, "longitude": 138.6416531, "licence_number": "MVD195878",
                                  "phone": None, "opening_hours": []}
    assert parsers.parse_au_seller(load("au_seller_dealer.json"), show_dealer_phone=True)["business"]["phone"] == "+61485938163"
    assert list(seller) == list(parsers.parse_uk_seller(state("uk_seller_business"), "x"))      # one shape for both sites
    no_empty_strings(seller)


def test_au_seller_private_and_rated():
    private = parsers.parse_au_seller(load("au_seller_private.json"))
    assert private["business"] is None and private["website"] is None and private["rating"] is None
    assert private["last_active_ago"] == "17 hours ago" and private["member_since"] == "2016-12"
    rated = parsers.parse_au_seller(load("au_seller_rated.json"))
    assert rated["rating"] == {"average": 4.7, "count": 92, "breakdown": None, "source": "gumtree"}
    assert rated["feedback_tags"][0] == {"name": "Polite", "type": None, "count": 45} and rated["badges"] == ["Highly Rated"]
    assert parsers.parse_au_seller({}) is None


def test_au_seller_ads():
    found = parsers.parse_au_seller_ads(load("au_seller_ads.json"), 1, 12)
    assert len(found["ads"]) == 12 and found["pagination"] == {"page": 1, "items_per_page": 12, "total_pages": 4, "total_count": 45}
    ad = found["ads"][0]
    assert list(ad) == AD_ROW_KEYS and ad["price"]["amount"] == 47490 and ad["price"]["note"] == "Excl. Gov. Charges"
    assert ad["price"]["previous_text"] == "$48,990.00"                          # the ad's price came down
    assert ad["location"]["name"] == "Trinity Gardens" and ad["location"]["state"] == "SA" and ad["category"]["id"] == 18320
    past = parsers.parse_au_seller_ads(load("au_seller_ads_past_end.json"), 9999, 12)
    assert past["ads"] == [] and past["pagination"]["total_count"] is None       # the site sends no total with it


def test_au_reviews():
    found = parsers.parse_au_reviews(load("au_reviews.json"), 1, 10)
    assert len(found["reviews"]) == 10 and found["pagination"] == {"page": 1, "items_per_page": 10, "total_pages": 10, "total_count": 92}
    assert found["reviews"][0] == {"id": 12254571, "rating": 5, "text": None, "tags": [], "category": None, "posted_at": None,
                                   "posted_ago": "5 months ago", "is_reviewer_seller": None, "source": "gumtree",
                                   "reviewer": {"id": 5240932336278, "name": "Dylan",
                                                "link": "https://www.gumtree.com.au/web/s-user/5240932336278",
                                                "member_since": "2024-03", "avatar": None}}
    assert list(found["reviews"][0]) == list(parsers.parse_uk_reviews(state("uk_seller_business"))[0])
    none = parsers.parse_au_reviews(load("au_reviews_none.json"), 1, 20)
    assert none["reviews"] == [] and none["pagination"]["total_count"] == 0


# ---- gumtree.com.au: categories and completion -----------------------------------------

def test_au_categories():
    tree = parsers.parse_au_categories(load("au_categories.json.gz"))
    flat = parsers.flat_categories(tree)
    assert len(tree) == 18 and len(flat) == 625
    cars = next(c for c in flat if c["id"] == 18320)
    assert cars["name"] == "Cars, Vans & Utes" and cars["parent"] == 9299 and cars["link"] == "https://www.gumtree.com.au/cars"
    assert list(cars) == list(parsers.parse_uk_categories(state("uk_search_categories_all"))["categories"][0])


def test_au_locations_and_suggestions():
    places = parsers.parse_au_locations(load("au_locations_syd.json"))
    assert places[0] == {"id": 3003771, "name": "Inner Sydney, NSW", "value": "3003771", "type": None, "area": None,
                         "state": "NSW", "latitude": None, "longitude": None}
    assert list(places[0]) == list(parsers.parse_uk_locations(load("uk_locations_man.json"))[0])
    rows = parsers.parse_au_suggestions(load("au_suggestions_lap.json"))
    assert rows[0]["text"] == "laptop" and [c["id"] for c in rows[0]["categories"]] == [18553, 18309, 18554]
    assert len({row["text"] for row in rows}) == len(rows) and "<strong>" not in json.dumps(rows)
    assert parsers.parse_au_locations({}) == [] and parsers.parse_au_suggestions(None) == []


def test_challenge_pages_are_kept_as_fixtures():
    assert "window.rbzns=" in text("uk_challenge_247.html")
    assert len(text("au_challenge_403.html.gz")) > 100_000


# ---- queries: ranges and filters -------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("2018-max", ("2018", None)), ("min-30000", (None, "30000")), ("2020-2022", ("2020", "2022")), ("MIN - 5", (None, "5")),
    ("diesel", None), ("min-max", None), ("", None), ("as_good_as_new", None),
])
def test_parse_range(value, expected):
    assert queries.parse_range(value) == expected


def test_parse_range_refuses_a_backwards_range():
    with pytest.raises(ValueError):
        queries.parse_range("2022-2020")


def test_a_refusal_names_the_callers_own_param():
    data = {"fuel_type": "diesel|hybrid", "year_min": 2018, "filters": [["colour", "zzz"]]}
    assert queries.filter_sources("au", data) == {"fueltype": "fuel_type", "caryear": "year_min", "colour": "filters"}
    offered = parsers.parse_au_filters(load("au_search_cars_toyota.json.gz"))
    with pytest.raises(ValueError, match="^fuel_type: gumtree.com.au takes one value"):
        queries.au_filter_params([["fueltype", "diesel|hybrid"]], offered, names=queries.filter_sources("au", data))
    with pytest.raises(ValueError, match="^filters: 'colour' has no value 'zzz'"):
        queries.au_filter_params([["colour", "zzz"]], offered, names=queries.filter_sources("au", data))
    uk = parsers.parse_uk_filters(state("uk_search_cars_ford"))
    with pytest.raises(ValueError, match="^make: 'vehicle_make' has no value 'zzzz'"):
        queries.check_uk_filters([["vehicle_make", "zzzz"]], uk, names=queries.filter_sources("uk", {"make": "zzzz"}))


def test_named_and_merged_filters():
    data = {"make": "ford", "fuel_type": "diesel", "year_min": 2015, "mileage_max": 30000, "filters": [["Make", "bmw"], ["vehicle_doors", "5"]]}
    assert queries.named_filters("uk", data) == [["vehicle_make", "ford"], ["vehicle_fuel_type", "diesel"],
                                                 ["vehicle_registration_year", "2015-max"], ["vehicle_mileage", "min-30000"]]
    merged = dict(queries.merged_filters("uk", data, [["vehicle_colour", "red"]]))
    assert merged["vehicle_make"] == "bmw" and merged["vehicle_colour"] == "red" and merged["vehicle_doors"] == "5"
    assert dict(queries.merged_filters("au", {"make": "toyota", "year_min": 2018, "year_max": 2020})) == {"carmake": "toyota", "caryear": "2018-2020"}
    with pytest.raises(ValueError):
        queries.named_filters("uk", {"year_min": 2022, "year_max": 2020})


def test_uk_search_params():
    params = queries.uk_search_params(text="laptop", category="laptops", location="Manchester", radius=10, price_min=100,
                                      seller_type="trade", sort="newest", urgent_only=True, with_photos=True,
                                      filters=[["common_for_sale_condition", "New|fair"], ["vehicle_mileage", "min-30000"]], page=3)
    assert params == [["search_category", "laptops"], ["search_location", "Manchester"], ["q", "laptop"], ["distance", 10],
                      ["min_price", 100], ["seller_type", "trade"], ["common_for_sale_condition", "new,fair"],
                      ["max_vehicle_mileage", "30000"], ["urgent_filter", "true"], ["photos_filter", "true"],
                      ["sort", "date"], ["page", 3]]
    assert queries.uk_search_params() == [["search_category", "all"], ["search_location", "uk"], ["sort", "relevance"]]


def test_uk_link_request():
    path_link = refs.resolve_query("https://www.gumtree.com/cars-vans-motorbikes/cars/ford/london/page3?sort=date")["link"]
    assert queries.uk_link_request(path_link, [["seller_type", "trade"]], 2) == (
        "/cars-vans-motorbikes/cars/ford/london/page2", [["sort", "date"], ["seller_type", "trade"]])
    search_link = refs.resolve_query("https://www.gumtree.com/search?search_category=laptops&q=laptop&page=4")["link"]
    assert queries.uk_link_request(search_link, [["sort", "date"]], 1) == (
        "/search", [["search_category", "laptops"], ["q", "laptop"], ["sort", "date"]])
    assert queries.uk_link_request(search_link, [], 2)[1][-1] == ["page", 2]


def test_check_uk_filters():
    offered = parsers.parse_uk_filters(state("uk_search_cars_ford"))
    queries.check_uk_filters([["vehicle_make", "FORD"], ["vehicle_model", "focus|fiesta"], ["vehicle_registration_year", "2020-2022"],
                              ["photos_filter", "true"]], offered, seller_type="trade", flags=["urgent_filter"])
    for pairs, word in (([["nope", "1"]], "no filter 'nope'"), ([["vehicle_make", "zzzz"]], "no value 'zzzz'"),
                        ([["vehicle_make", "ford|bmw"]], "takes one value"), ([["vehicle_registration_year", "new"]], "is a range"),
                        ([["vehicle_fuel_type", "2-3"]], "not a range"), ([["photos_filter", "yes"]], "is a switch")):
        with pytest.raises(ValueError, match=word):
            queries.check_uk_filters(pairs, offered)
    jobs = parsers.parse_uk_filters(state("uk_search_jobs"))
    with pytest.raises(ValueError, match="seller_type"):
        queries.check_uk_filters([], jobs, seller_type="trade")


def test_au_filter_params():
    offered = parsers.parse_au_filters(load("au_search_cars_toyota.json.gz"))
    assert queries.au_filter_params([["carmake", "Toyota"], ["cartransmission", "automatic"], ["caryear", "2020-max"],
                                     ["price_type", "fixed"]], offered) == [
        ["attributeMap[cars.carmake_s]", "toyota"], ["attributeMap[cars.cartransmission_s]", "a"],
        ["attributeMap[cars.caryear_i_FROM]", "2020"], ["priceType", "FIXED"]]
    for pairs, word in (([["nope", "1"]], "no filter 'nope'"), ([["fueltype", "zzz"]], "no value 'zzz'"),
                        ([["fueltype", "diesel|hybrid"]], "one value per filter"), ([["caryear", "new"]], "is a range")):
        with pytest.raises(ValueError, match=word):
            queries.au_filter_params(pairs, offered)
    assert queries.au_seller_type_params("private", offered) == [["attributeMap[cars.forsaleby_s]", "ownr"]]
    assert queries.au_seller_type_params("trade", offered) == [["attributeMap[cars.forsaleby_s]", "delr"]]
    with pytest.raises(ValueError, match="no seller filter"):
        queries.au_seller_type_params("trade", parsers.parse_au_filters(load("au_search_laptops.json.gz")))


def test_au_search_params_and_echo():
    params = queries.au_search_params(text="laptop", category_id=18553, location_id=3003435, radius=50, price_min=100,
                                      sort="newest", ad_type="wanted", urgent_only=True, page=2, size=48)
    assert params == [["categoryId", 18553], ["keywords", "laptop"], ["locationId", 3003435], ["radius", 50], ["minPrice", 100],
                      ["offerType", "WANTED"], ["urgentOnly", "true"], ["pageNum", 2], ["pageSize", 48], ["sortByName", "date"]]
    applied = parsers.au_applied(load("au_search_cars_toyota.json.gz"))
    sent = queries.au_search_params(category_id=18320, sort="newest", filter_params=[["attributeMap[cars.carmake_s]", "toyota"]])
    queries.check_au_echo(sent, applied)
    with pytest.raises(ValueError, match="mileage_asc"):
        queries.check_au_echo(queries.au_search_params(category_id=18320, sort="mileage_asc"), applied)
    with pytest.raises(LookupError, match="location 399"):
        queries.check_au_echo(queries.au_search_params(category_id=18320, location_id=399, sort="newest"), applied)
    with pytest.raises(ValueError, match="did not read"):
        queries.check_au_echo(sent + [["attributeMap[cars.fueltype_s]", "diesel"]], applied)


def test_au_link_filters():
    offered = parsers.parse_au_filters(load("au_search_cars_toyota.json.gz"))
    link = refs.resolve_query("https://www.gumtree.com.au/s-cars-vans-utes/gold-coast-region/carmake-toyota/cartransmission-a/"
                              "page-2/c18320l3006035?sort=price_asc&price=1000.00__20000.00&forsaleby=ownr")["link"]
    pairs, rest = queries.au_link_filters(link, offered)
    assert pairs == [["carmake", "toyota"], ["cartransmission", "a"], ["forsaleby", "ownr"]]
    assert rest == {"sort": "price_asc", "price_min": 1000, "price_max": 20000}
    ranged = refs.resolve_query("https://www.gumtree.com.au/s-cars-vans-utes/perth/caryear-2015__2020/c18320l3008303")["link"]
    assert queries.au_link_filters(ranged, offered)[0] == [["caryear", "2015-2020"]]      # as the site's own page read that link
    with pytest.raises(ValueError, match="cannot read: 'zzz-1'"):
        queries.au_link_filters({**link, "segments": ["gold-coast-region", "zzz-1"]}, offered)
    with pytest.raises(ValueError, match="cannot read: 'x'"):
        queries.au_link_filters({**link, "params": [["x", "1"]]}, offered)
