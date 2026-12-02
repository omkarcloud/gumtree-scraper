"""Offline tests for the /gumtree/* request schemas and the reference resolvers.

    python -m pytest gumtree/test_schemas.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gumtree import refs, schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402

UK_AD = "https://www.gumtree.com/p/laptops/dell-latitude-3420-laptop-intel-core-i5/1805605904"
AU_AD = "https://www.gumtree.com.au/web/listing/laptops/1346041753"
UK_SELLER = "e6c2788bdbd658b69402e95108198d89"


def errors_of(schema_cls, query):
    data, error = load_query(schema_cls, query)
    assert data is None, data
    return error["errors"]


def loaded(schema_cls, query):
    data, error = load_query(schema_cls, query)
    assert error is None, error
    return data


# ---- refs: ads -------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("1805605904", {"id": "1805605904", "country": None}),
    (" 1805605904 ", {"id": "1805605904", "country": None}),
    (UK_AD, {"id": "1805605904", "country": "uk"}),
    (UK_AD + "?utm_source=x#top", {"id": "1805605904", "country": "uk"}),
    ("www.gumtree.com/p/x/y/1805605904", {"id": "1805605904", "country": "uk"}),
    ("gumtree.com/p/macs/1805605904", {"id": "1805605904", "country": "uk"}),
    (AU_AD, {"id": "1346041753", "country": "au"}),
    ("https://www.gumtree.com.au/s-ad/willetton/laptops/dell-latitude/1346041753", {"id": "1346041753", "country": "au"}),
    ("//www.gumtree.com.au/web/listing/cars-vans-utes/1345135372/", {"id": "1345135372", "country": "au"}),
])
def test_resolve_ad(value, expected):
    assert refs.resolve_ad(value) == expected


@pytest.mark.parametrize("value", [
    "", "abc", "12", "1805605904x", "https://example.com/p/laptops/x/1805605904", "https://www.gumtree.com/",
    "https://www.gumtree.com/search?q=laptop", "https://www.gumtree.com/profile/account/" + UK_SELLER,
    "https://www.gumtree.com.au/s-laptops/c18553", "https://www.gumtree.com/sellerads/1805605904",
    "https://www.gumtree.com.au/web/s-user/5893099465525", "https://www.gumtree.co.za/a-laptops/x/1001",
])
def test_resolve_ad_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_ad(value)


def test_another_gumtree_is_named():
    with pytest.raises(ValueError, match="South Africa"):
        refs.resolve_ad("https://www.gumtree.co.za/a-laptops/x/1001")


# ---- refs: sellers ---------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (UK_SELLER, {"id": UK_SELLER, "country": "uk"}),
    (UK_SELLER.upper(), {"id": UK_SELLER, "country": "uk"}),
    (f"https://www.gumtree.com/profile/account/{UK_SELLER}?page=2", {"id": UK_SELLER, "country": "uk"}),
    ("5893099465525", {"id": "5893099465525", "country": "au"}),
    ("https://www.gumtree.com.au/web/s-user/5893099465525", {"id": "5893099465525", "country": "au"}),
])
def test_resolve_seller(value, expected):
    assert refs.resolve_seller(value) == expected


@pytest.mark.parametrize("value, word", [
    ("", "seller id"), ("abc", "seller id"), ("12", "seller id"), (UK_SELLER[:-1], "seller id"),
    ("https://www.gumtree.com.au/s-seller/Yousif/1030709499/rank/1", "older gumtree.com.au seller link"),
    ("https://www.gumtree.com/sellerads/1805605904", "seller.id"), (UK_AD, "seller id"),
    ("https://example.com/profile/account/" + UK_SELLER, "gumtree.com"),
])
def test_resolve_seller_rejects(value, word):
    with pytest.raises(ValueError, match=word):
        refs.resolve_seller(value)


# ---- refs: categories, locations, filters ----------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("laptops", {"value": "laptops", "country": None}),
    ("Laptops", {"value": "Laptops", "country": None}),
    ("Cars, Vans & Utes", {"value": "Cars, Vans & Utes", "country": None}),
    ("18553", {"value": "18553", "country": "au"}),
    ("https://www.gumtree.com/search?search_category=laptops&q=x", {"value": "laptops", "country": "uk"}),
    ("https://www.gumtree.com/for-sale/computers-software/uk/london", {"value": "computers-software", "country": "uk"}),
    ("https://www.gumtree.com/cars-vans-motorbikes/cars", {"value": "cars", "country": "uk"}),
    ("https://www.gumtree.com/for-sale/computers-software/uk/page2", {"value": "computers-software", "country": "uk"}),
    ("https://www.gumtree.com.au/s-laptops/c18553", {"value": "18553", "country": "au"}),
    ("https://www.gumtree.com.au/s-cars-vans-utes/sydney/c18320l3003435", {"value": "18320", "country": "au"}),
])
def test_resolve_category(value, expected):
    assert refs.resolve_category(value) == expected


@pytest.mark.parametrize("value", ["", "a" * 90, "<script>", UK_AD, "https://www.gumtree.com/search?q=laptop",
                                   "https://www.gumtree.com.au/s-sydney/l3003435", "https://example.com/laptops"])
def test_resolve_category_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_category(value)


def test_resolve_location():
    assert refs.resolve_location(" M1  1AE ") == {"value": "M1 1AE", "country": None}
    assert refs.resolve_location("Stoke Newington") == {"value": "Stoke Newington", "country": None}
    assert refs.resolve_location("3003435") == {"value": "3003435", "country": "au"}
    assert refs.resolve_location("2000") == {"value": "2000", "country": None}       # an Australian postcode is a name
    for bad in ("", "x" * 81, "https://www.gumtree.com/uk/london"):
        with pytest.raises(ValueError):
            refs.resolve_location(bad)


def test_resolve_filters():
    assert refs.resolve_filters("vehicle_fuel_type:diesel|petrol, vehicle_mileage:min-30000") == [
        ["vehicle_fuel_type", "diesel|petrol"], ["vehicle_mileage", "min-30000"]]
    assert refs.resolve_filters("council_tax_Inc:true") == [["council_tax_Inc", "true"]]
    for bad, word in (("", "key:value"), ("fuel", "not key:value"), ("fuel:", "not key:value"), ("9x:1", "not key:value"),
                      ("a:1,A:2", "given twice"), (",".join(f"k{i}:1" for i in range(21)), "At most 20")):
        with pytest.raises(ValueError, match=word):
            refs.resolve_filters(bad)


# ---- refs: the site of a call ----------------------------------------------------------

def test_country_of():
    assert refs.country_of(None) == "uk"
    assert refs.country_of(None, asked="au") == "au"
    assert refs.country_of("au", None) == "au"
    assert refs.country_of("au", "au", asked="au") == "au"
    with pytest.raises(ValueError, match="both gumtree.com and gumtree.com.au"):
        refs.country_of("uk", "au")
    with pytest.raises(ValueError, match="uk was asked for"):
        refs.country_of("au", asked="uk")


# ---- refs: search links ----------------------------------------------------------------

def test_resolve_query_keywords():
    assert refs.resolve_query("  mountain   bike ") == {"text": "mountain bike"}
    with pytest.raises(ValueError, match="maximum length"):
        refs.resolve_query("x" * 201)


def test_resolve_uk_search_links():
    link = refs.resolve_query("https://www.gumtree.com/search?search_category=cars&vehicle_make=ford&page=3&requestId=abc&sort=date")["link"]
    assert link == {"country": "uk", "path": "/search", "params": [["search_category", "cars"], ["vehicle_make", "ford"], ["sort", "date"]],
                    "page": 3, "is_search_path": True}
    link = refs.resolve_query("www.gumtree.com/cars-vans-motorbikes/cars/ford/uk/london/page4?seller_type=trade")["link"]
    assert link == {"country": "uk", "path": "/cars-vans-motorbikes/cars/ford/uk/london", "params": [["seller_type", "trade"]],
                    "page": 4, "is_search_path": False}


def test_resolve_au_search_links():
    link = refs.resolve_query("https://www.gumtree.com.au/s-cars-vans-utes/sydney/carmake-toyota/page-2/c18320l3003435r50?sort=price_asc")["link"]
    assert link == {"country": "au", "category": "18320", "location": "3003435", "radius": "50", "keywords": None,
                    "segments": ["sydney", "carmake-toyota"], "params": [["sort", "price_asc"]], "page": 2}
    assert refs.resolve_query("https://www.gumtree.com.au/s-laptops/thinkpad+x1/k0c18553")["link"]["keywords"] == "thinkpad x1"
    keywords_only = refs.resolve_query("https://www.gumtree.com.au/s-thinkpad/k0")["link"]
    assert keywords_only["keywords"] == "thinkpad" and keywords_only["category"] is None


@pytest.mark.parametrize("value, word", [
    (UK_AD, "ads/details"), (AU_AD, "ads/details"), ("https://www.gumtree.com/profile/account/" + UK_SELLER, "sellers/ads"),
    ("https://www.gumtree.com.au/web/s-user/5893099465525", "sellers/ads"), ("https://www.gumtree.com/", "home page"),
    ("https://www.gumtree.com.au/cars", "search link"), ("https://www.ebay.co.uk/sch/i.html?_nkw=x", "gumtree.com"),
])
def test_resolve_query_rejects_other_links(value, word):
    with pytest.raises(ValueError, match=word):
        refs.resolve_query(value)


def test_links():
    assert refs.ad_link("uk", 1805605904) == "https://www.gumtree.com/p/ad/ad/1805605904"
    assert refs.resolve_ad(refs.ad_link("uk", 1805605904)) == {"id": "1805605904", "country": "uk"}
    assert refs.resolve_ad(refs.ad_link("au", 1346041753)) == {"id": "1346041753", "country": "au"}
    assert refs.resolve_seller(refs.seller_link("uk", UK_SELLER))["id"] == UK_SELLER
    assert refs.resolve_seller(refs.seller_link("au", 5893099465525)) == {"id": "5893099465525", "country": "au"}
    assert refs.resolve_category(refs.category_link("uk", "laptops")) == {"value": "laptops", "country": "uk"}
    assert refs.resolve_category(refs.category_link("au", 18553)) == {"value": "18553", "country": "au"}
    assert refs.site_link("au", "/web/listing/laptops/1") == "https://www.gumtree.com.au/web/listing/laptops/1"
    assert refs.site_link("uk", None) is None and refs.ad_link("uk", None) is None


# ---- schemas ---------------------------------------------------------------------------

def test_search_defaults():
    data = loaded(schemas.AdsSearchSchema, {})
    assert data["page"] == 1 and data["query"] is None and data["country"] is None and data["limit"] is None
    assert data["sort"] is None and data["urgent_only"] is None and data["filters"] is None


def test_search_accepts_every_param():
    data = loaded(schemas.AdsSearchSchema, {
        "query": "ford focus", "country": "GB", "category": "cars", "location": "London", "radius": "10", "price_min": "500",
        "price_max": "9000", "seller_type": "Trade", "sort": "PRICE_ASC", "urgent_only": "true", "with_photos": "1",
        "make": "ford", "model": "focus", "fuel_type": "diesel", "transmission": "manual", "body_type": "estate",
        "colour": "red", "condition": "new", "year_min": "2015", "year_max": "2020", "mileage_min": "1000",
        "mileage_max": "60000", "filters": "vehicle_doors:5", "page": "2"})
    assert data["query"] == {"text": "ford focus"} and data["country"] == "uk" and data["seller_type"] == "trade"
    assert data["category"] == {"value": "cars", "country": None} and data["location"] == {"value": "London", "country": None}
    assert data["sort"] == "price_asc" and data["urgent_only"] is True and data["with_photos"] is True
    assert data["filters"] == [["vehicle_doors", "5"]] and data["year_min"] == 2015 and data["page"] == 2
    assert loaded(schemas.AdsSearchSchema, {"country": "au", "ad_type": "wanted", "limit": "48"})["ad_type"] == "wanted"


def test_search_takes_a_link_as_its_query():
    data = loaded(schemas.AdsSearchSchema, {"query": "https://www.gumtree.com.au/s-laptops/c18553"})
    assert data["query"]["link"]["country"] == "au" and data["query"]["link"]["category"] == "18553"


def test_empty_optional_params_are_absent():
    data = loaded(schemas.AdsSearchSchema, {"query": "", "category": " ", "page": "", "sort": ""})
    assert data["query"] is None and data["category"] is None and data["page"] == 1 and data["sort"] is None


@pytest.mark.parametrize("query, field", [
    ({"country": "za"}, "country"), ({"sort": "cheapest"}, "sort"), ({"seller_type": "pro"}, "seller_type"),
    ({"ad_type": "swap"}, "ad_type"), ({"page": "0"}, "page"), ({"page": "51"}, "page"), ({"limit": "0"}, "limit"),
    ({"limit": "97"}, "limit"), ({"radius": "0"}, "radius"), ({"price_min": "-1"}, "price_min"),
    ({"urgent_only": "maybe"}, "urgent_only"), ({"filters": "fuel"}, "filters"), ({"make": "x" * 61}, "make"),
    ({"category": "<b>"}, "category"), ({"location": "https://www.gumtree.com/uk/london"}, "location"),
    ({"query": "https://www.gumtree.com/p/laptops/x/1805605904"}, "query"), ({"year_min": "abc"}, "year_min"),
    ({"colour_scheme": "dark"}, "colour_scheme"),
])
def test_search_rejects(query, field):
    assert field in errors_of(schemas.AdsSearchSchema, query)


def test_details_and_similar():
    data = loaded(schemas.AdsDetailsSchema, {"ad": UK_AD, "include_phone": "true"})
    assert data == {"ad": {"id": "1805605904", "country": "uk"}, "country": None, "include_phone": True}
    assert loaded(schemas.AdsDetailsSchema, {"ad": "1346041753", "country": "au"})["country"] == "au"
    assert "ad" in errors_of(schemas.AdsDetailsSchema, {}) and "ad" in errors_of(schemas.AdsDetailsSchema, {"ad": ""})
    assert "must be an ad id" in errors_of(schemas.AdsDetailsSchema, {"ad": "abc"})["ad"][0].lower()
    assert "url" in errors_of(schemas.AdsDetailsSchema, {"ad": "1805605904", "url": UK_AD})
    assert loaded(schemas.AdsSimilarSchema, {"ad": AU_AD, "limit": "5"})["limit"] == 5
    assert "limit" in errors_of(schemas.AdsSimilarSchema, {"ad": AU_AD, "limit": "11"})


def test_seller_schemas():
    assert loaded(schemas.SellersDetailsSchema, {"seller": UK_SELLER})["seller"] == {"id": UK_SELLER, "country": "uk"}
    data = loaded(schemas.SellersAdsSchema, {"seller": "5893099465525", "page": "3", "limit": "48"})
    assert data["seller"]["country"] == "au" and data["page"] == 3 and data["limit"] == 48
    assert "limit" in errors_of(schemas.SellersAdsSchema, {"seller": UK_SELLER, "limit": "49"})
    assert loaded(schemas.SellersReviewsSchema, {"seller": "5893099465525", "limit": "100"})["limit"] == 100
    assert "limit" in errors_of(schemas.SellersReviewsSchema, {"seller": UK_SELLER, "limit": "101"})
    assert "seller" in errors_of(schemas.SellersDetailsSchema, {"seller": "nobody"})
    assert "seller" in errors_of(schemas.SellersReviewsSchema, {})


def test_suggestions_locations_categories():
    assert loaded(schemas.SearchSuggestionsSchema, {"query": " lap  top "}) == {"query": "lap top", "country": None}
    assert "query" in errors_of(schemas.SearchSuggestionsSchema, {}) and "query" in errors_of(schemas.SearchSuggestionsSchema, {"query": "x" * 101})
    assert loaded(schemas.LocationsSearchSchema, {"query": "syd", "country": "AU"})["country"] == "au"
    assert "query" in errors_of(schemas.LocationsSearchSchema, {"query": ""})
    assert loaded(schemas.CategoriesListSchema, {}) == {"category": None, "country": None}
    assert loaded(schemas.CategoriesListSchema, {"category": "9299"})["category"] == {"value": "9299", "country": "au"}
    data = loaded(schemas.CategoriesFiltersSchema, {"category": "cars", "make": "ford", "filters": "vehicle_model:focus"})
    assert data["make"] == "ford" and data["filters"] == [["vehicle_model", "focus"]]
    assert "category" in errors_of(schemas.CategoriesFiltersSchema, {})


def test_every_field_is_described():
    for name in dir(schemas):
        schema = getattr(schemas, name)
        if isinstance(schema, type) and issubclass(schema, schemas.BaseSchema) and name.endswith("Schema") and not name.startswith("_"):
            for field_name, field in schema().fields.items():
                assert field.metadata.get("description"), f"{name}.{field_name}"
