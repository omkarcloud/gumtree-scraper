"""HTML / JSON -> clean dicts for every /gumtree/* endpoint. Pure functions, no I/O.

Two sites, one shape: an ad, a seller, a review, a category and a filter
come out with the same keys from gumtree.com ("uk") and gumtree.com.au
("au"); a key one site has no value for is null.

Fixtures (gumtree/fixtures/). gumtree.com pages are 0.5-1.1 MB of HTML whose
data is one `window.clientData = "<url-encoded JSON>"`; two are kept as the
page itself, the rest as that JSON decoded (`*.state.json.gz`, exactly what
page_state() returns for the page). gumtree.com.au answers are the raw JSON.
Captured 2026-11-28 and 2026-12-02:

  uk_search_page.html.gz              GET /search?search_category=laptops&q=laptop&sort=date, the page itself
  uk_challenge_247.html               the firewall's script challenge (HTTP 247)
  uk_not_found_404.html.gz            the 404 page of an unknown seller
  uk_search_laptop.state.json.gz      a keyword search, most relevant first (promoted rows on top)
  uk_search_cars_ford.state.json.gz   a car search with a make (the car filters, the models of the make)
  uk_search_jobs.state.json.gz        job rows (no price, salary in the attributes)
  uk_search_rent_london.state.json.gz property rows in a place
  uk_search_no_result.state.json.gz   a search that finds nothing (the site adds ads from nearby)
  uk_search_past_end.state.json.gz    page 51 of 50: the site answers page 1
  uk_search_unknown_location.state.json.gz   a place the site does not know: it searches the whole UK
  uk_search_categories_all.state.json.gz     the top of the category tree with live counts
  uk_ad_for_sale_business.state.json.gz      a business seller's ad with ratings and feedback tags
  uk_ad_for_sale_private.state.json.gz       a private seller's ad (the sparse record)
  uk_ad_car_trade.state.json.gz       a dealer's car: grouped attributes, the phone number unmasked in the page
  uk_ad_car_private.state.json.gz     a private car with a vehicle check
  uk_ad_job.state.json.gz             a job ad (salary, hours, recruiter)
  uk_ad_property_agency.state.json.gz a letting agency's ad with its own website
  uk_ad_service_reviews.state.json.gz a service ad with skills, Google reviews, a logo, ID verification
  uk_ad_removed_410.state.json.gz     the page of a removed ad (HTTP 410)
  uk_ad_missing.state.json.gz         where a missing ad's redirect lands: a search page
  uk_seller_business.state.json.gz    /profile/account/<id>: 76 ads, 63 ratings, the latest 25 reviews
  uk_seller_business_page_5.state.json.gz    ... page 5 of 4 (no ads)
  uk_seller_private.state.json.gz     ... a private seller without reviews
  uk_locations_man.json               /ajax/location/prefix?input=man
  uk_locations_postcode.json          ... a postcode
  uk_locations_none.json              ... nothing found
  uk_suggestions_lapt.json            POST /bff-api/search-sug
  uk_phone_revealed.json              /ajax/motors/reveal/number/<id> of a dealer's car
  uk_phone_not_revealed.json          ... of an ad without a number (HTTP 400)
  au_search_laptops.json.gz           /ws/search.json?categoryId=18553&sortByName=date
  au_search_cars_toyota.json.gz       ... cars of one make (the car filters and sorts)
  au_search_no_result.json            ... a keyword that finds nothing
  au_search_past_end.json.gz          ... page 51 of 50: the site answers page 1
  au_ad_laptop.json                   gt-api /web/vip/v2/init-data/<id>, a private seller's ad
  au_ad_laptop_extras.json.gz         /ws/vip.json of the same ad
  au_ad_car_dealer.json               the v2 call of a dealer's car
  au_ad_car_dealer_extras.json.gz     /ws/vip.json of a dealer's car (dealer record with its website)
  au_ad_not_found.txt                 the v2 call's answer for an unknown id (HTTP 404)
  au_seller_private.json              gt-api /web/user-profile-service/<id>
  au_seller_dealer.json               ... a car dealer (business record)
  au_seller_rated.json                ... a seller with 92 ratings
  au_seller_ads.json                  .../listings?page=0&size=12
  au_seller_ads_past_end.json         ... a page past the end
  au_reviews.json                     .../rating-details?page=0&size=10
  au_reviews_none.json                ... of a seller without ratings
  au_categories.json.gz               gt-api /web/category/all-menus
  au_suggestions_lap.json             /j-auto-suggest.json?query=lap
  au_locations_syd.json               /j-suggest-location.json?query=syd
  au_challenge_403.html.gz            the browser challenge the site's pages answer with

Units as the sites send them: gumtree.com prices are text in pounds
("£1,495.00", "£700.00pm" a month); gumtree.com.au prices are whole
dollars with their text ("$47,490"). gumtree.com dates are epoch
milliseconds and come out as UTC; gumtree.com.au dates are ISO with
Sydney's offset on the v2 ad call (out as UTC) and only "12 minutes ago" /
"13/02/2025" (day first) everywhere else. gumtree.com descriptions are a
list of lines, gumtree.com.au's are HTML on the older call and plain text
on the v2 call.
"""
import json
import re
from urllib.parse import parse_qsl, quote_plus, unquote, urlparse

from gumtree import refs
from gumtree.refs import AU, UK
from scraper_utils.dates import day_first_date, epoch_utc, iso_datetime, iso_day, iso_utc, year_month
from scraper_utils.links import website_of
from scraper_utils.text import clean, html_to_text, lower_snake, multiline, plain
from scraper_utils.values import amount, as_dict, as_list, bool_or_none, first_float, g, num, rating as stars, to_int

CURRENCIES = {UK: "GBP", AU: "AUD"}
_STATE_RE = re.compile(r'window\.clientData\s*=\s*"([^"]*)"')
_PERIODS = {"pm": "month", "pw": "week", "pa": "year", "ph": "hour", "pd": "day"}
# attributes that say nothing a field does not already say, or that are not for reading
_SKIPPED_ATTRIBUTES = {"posted", "nvic"}
_NO_VALUE = ("", "-", None)


# ---- shared helpers --------------------------------------------------------------------

def _epoch_ms(value):
    """Epoch milliseconds -> '2026-11-28T07:23:10Z'; None for nothing."""
    number = num(value)
    return epoch_utc(number / 1000) if number else None


def _flag(value):
    return value if isinstance(value, bool) else None


def _text(value):
    """A value as trimmed text; '' and '-' -> None."""
    found = clean(value) if isinstance(value, str) else None
    return None if found in _NO_VALUE else found


def _price(country, text=None, value=None, kind=None, negotiable=None, previous=None, note=None, fee=None):
    """One price block: the amount as a number, the site's own text next to it."""
    text = _text(text)
    number = num(value) if value not in _NO_VALUE else None
    if number is None and text:
        number = first_float(text)
    if number == 0 and not text:
        number = None                       # gumtree.com.au sends 0 for "no price given"
    tail = re.search(r"[0-9]\s*([a-z]{2})$", text or "")
    return {
        "amount": amount(number) if number is not None else None,
        "currency": CURRENCIES[country] if number is not None else None,
        "text": text,
        "type": _text(kind).lower() if _text(kind) else None,
        "period": _PERIODS.get(tail.group(1)) if tail else None,
        "is_negotiable": _flag(negotiable),
        "previous_text": _text(previous),
        "note": _text(note),
        "buyer_protection_fee": amount(first_float(fee)) if _text(fee) else None,
    }


def _attribute(key, name, value, unit=None):
    value = _text(str(value)) if value is not None and not isinstance(value, (dict, list)) else None
    if value == "List()":                   # gumtree.com prints an empty list so (a job row's level and language)
        value = None
    if value is None or (key or "").lower() in _SKIPPED_ATTRIBUTES:
        return None
    return {"key": key, "name": _text(name), "value": value, "unit": _text(unit)}


def _attributes(rows):
    """The site's attribute rows [{key, name, value, unit}] -> ours, repeats dropped."""
    out, seen = [], set()
    for row in as_list(rows):
        if not isinstance(row, dict):
            continue
        item = _attribute(row.get("key"), row.get("name"), row.get("value"), row.get("unit"))
        if item and item["key"] not in seen:
            seen.add(item["key"])
            out.append(item)
    return out


def _attribute_value(attributes, key):
    return next((a["value"] for a in attributes if a["key"] == key), None)


def _seller(**given):
    """One seller block: every key present, whatever the site carries."""
    block = {
        "id": None, "user_id": None, "account_id": None, "name": None, "link": None, "ads_link": None, "type": None,
        "is_business": None, "member_since": None, "member_for": None, "rating": None, "feedback_tags": [], "badges": [],
        "ads_count": None, "ads_posted_last_year": None, "categories": [], "last_active_at": None,
        "last_active_ago": None, "reply_rate": None, "reply_speed": None, "is_id_verified": None,
        "is_phone_verified": None, "logo": None, "licence_number": None, "address": None,
    }
    unknown = set(given) - set(block)
    assert not unknown, unknown
    block.update(given)
    return block


def _row_seller(**given):
    block = {"id": None, "user_id": None, "account_id": None, "name": None, "type": None, "is_business": None}
    block.update(given)
    return block


def _location(**given):
    block = {"id": None, "name": None, "area": None, "state": None, "country": None, "address": None,
             "latitude": None, "longitude": None, "is_map_shown": None, "distance_text": None}
    block.update(given)
    return block


def _rating(average, count, breakdown=None, source=None):
    """A seller's score: None when nobody rated them yet."""
    count = to_int(count) or 0
    if not count:
        return None
    return {
        "average": stars(average),
        "count": count,
        "breakdown": {str(star): to_int(as_dict(breakdown).get(str(star))) or 0 for star in (5, 4, 3, 2, 1)} if breakdown else None,
        "source": {"gt": "gumtree"}.get((source or "").lower(), _text(source).lower() if _text(source) else None),
    }


def _tags(rows):
    """[{title, type, count}] -> the feedback tags that have a title."""
    out = []
    for row in as_list(rows):
        if isinstance(row, dict) and _text(row.get("title") or row.get("displayName")):
            out.append({"name": _text(row.get("title") or row.get("displayName")),
                        "type": _text(row.get("type")).lower() if _text(row.get("type")) else None,
                        "count": to_int(row.get("count"))})
    return out


def _review(**given):
    block = {"id": None, "rating": None, "text": None, "tags": [], "category": None, "posted_at": None,
             "posted_ago": None, "is_reviewer_seller": None, "source": None,
             "reviewer": {"id": None, "name": None, "link": None, "member_since": None, "avatar": None}}
    reviewer = given.pop("reviewer", {})
    block.update(given)
    block["reviewer"].update(reviewer)
    return block


def _pagination(page, per_page, total, total_pages=None):
    total = to_int(total)
    if total_pages is None and total is not None and per_page:
        total_pages = -(-total // per_page)
    return {"page": page, "items_per_page": per_page, "total_pages": total_pages, "total_count": total}


# ---- gumtree.com: the page's data ------------------------------------------------------

def page_state(html):
    """A gumtree.com page -> the data it carries (its `window.clientData`,
    url-decoded and parsed); None for a page without it (a challenge)."""
    match = _STATE_RE.search(html or "")
    if not match:
        return None
    try:
        state = json.loads(unquote(match.group(1)))
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def page_type(state):
    """What kind of page a state belongs to: 'srp' (a list), 'vip' (an ad),
    'profile', 'error-404'... as the site names it."""
    return g(state, "page", "type", default=None)


def _uk_ago(text):
    text = _text(text)
    return text if text and not re.match(r"^\d{4}-", text) else None


def _uk_category_slug(path):
    parts = [p for p in (path or "").split("/") if p]
    return unquote(parts[1]) if len(parts) >= 3 and parts[0] == "p" else None


def _uk_place(text):
    """'Leicester, Leicestershire' -> (place, area); a single name has no area."""
    name, _, area = (_text(text) or "").partition(",")
    return _text(name), _text(area)


def uk_ad_row(row):
    """One ad of a gumtree.com list (a search, a seller's ads, similar ads)."""
    if not isinstance(row, dict) or not row.get("id"):
        return None
    attributes = _attributes(row.get("attributes"))
    images = [u for u in [row.get("imageUrl"), *as_list(row.get("additionalImageUrls"))] if isinstance(u, str) and u]
    place, area = _uk_place(row.get("location"))
    shown = bool(row.get("visibleOnMap"))
    seller_type = _attribute_value(attributes, "seller_type")
    return {
        "id": to_int(row.get("id")),
        "title": _text(row.get("title")),
        "link": refs.site_link(UK, row.get("path")),
        "description": multiline(row.get("shortDescription")),
        "price": _price(UK, row.get("price")),
        "category": {"id": to_int(row.get("categoryId")), "name": _text(g(row, "srpListingTrackData", "listingCategory", default=None)),
                     "slug": _uk_category_slug(row.get("path"))},
        "location": _location(id=to_int(row.get("adLocationId")), name=place, area=area, country="GB",
                              latitude=num(row.get("latitude")) if shown else None,
                              longitude=num(row.get("longitude")) if shown else None,
                              is_map_shown=_flag(row.get("visibleOnMap")), distance_text=_text(row.get("distanceVO"))),
        "image": images[0] if images else None,
        "images": images,
        "image_count": to_int(row.get("numberOfImages")),
        "has_video": _flag(row.get("hasVideo")),
        "posted_at": _epoch_ms(row.get("date")),
        "posted_ago": _uk_ago(row.get("postedDate")),
        "seller": _row_seller(user_id=to_int(row.get("sellerId")), account_id=to_int(row.get("accountId")),
                              type=seller_type.lower() if seller_type else None, is_business=_flag(row.get("proAccount"))),
        "attributes": attributes,
        "ad_type": None,
        "status": _text(row.get("status")).lower() if _text(row.get("status")) else None,
        "is_featured": _flag(row.get("featured")),
        "is_urgent": _flag(row.get("urgent")),
        "is_premium": _flag(row.get("premium")),
        "is_highlighted": _flag(row.get("standout")),
        "is_bumped": _flag(row.get("bumpup")),
        "favourite_count": to_int(row.get("favouriteCount")),
        "has_delivery": _flag(row.get("supportShipping")),
    }


def _uk_rows(rows):
    return [ad for ad in (uk_ad_row(row) for row in as_list(rows)) if ad]


def uk_applied(state):
    """What a gumtree.com list page says it searched: the keywords, the
    category and place it settled on, the sort, and every filter in force."""
    page = as_dict(state.get("resultsPage"))
    current = as_dict(page.get("currentFilterStates"))
    dictionary = as_dict(page.get("filtersDictionary"))
    category_path = [{"slug": _text(p.get("value")), "name": _text(p.get("label"))}
                     for p in as_list(g(dictionary, "search_category", "parents", default=[])) if isinstance(p, dict)]
    place_path = [{"slug": _text(p.get("value")), "name": _text(p.get("label"))}
                  for p in as_list(g(dictionary, "search_location", "parents", default=[])) if isinstance(p, dict)]
    filters = []
    for key, value in current.items():
        if key in ("q", "sort", "search_category", "search_location", "guess_search_category", "hitRecallAllCateFlag",
                   "distance") or value in ("", [], None):
            continue
        filters.append({"key": key, "value": "|".join(str(v) for v in value) if isinstance(value, list) else str(value)})
    return {
        "query": _text(page.get("query")),
        "category": category_path[-1] if category_path else None,
        "category_path": category_path,
        "location": _text(page.get("locationTitle")),
        "location_path": place_path,
        "location_type": _text(page.get("searchLocationType")),
        "sort": _text(current.get("sort")),
        "filters": filters,
    }


def parse_uk_search(state, page):
    """A gumtree.com list page. The site answers a page past the last one
    with page 1: that is an empty page here."""
    block = as_dict(state.get("resultsPage"))
    paging = as_dict(block.get("adsPagination"))
    total_pages = to_int(paging.get("numberOfPages")) or 1
    current = to_int(paging.get("currentPage")) or 1
    past_end = current != page
    ads = [] if past_end else _uk_rows(block.get("searchAds"))
    return {
        "ads": ads,
        "nearby_ads": [] if past_end else _uk_rows(g(block, "nearbyAds", "ads", default=[])),
        "suggested_keywords": [name for name in (_text(s.get("name")) for s in as_list(block.get("alternativeKeywordSuggestions"))
                                                 if isinstance(s, dict)) if name],
        "pagination": _pagination(page, refs.UK_PAGE_SIZE, block.get("searchResultAbundance"), total_pages),
    }


_UK_FILTER_TYPES = {"boolean": "flag", "enum": "choice", "multiple_selection": "multi_choice",
                    "enum_range": "range", "range_freeform": "range", "range": "range"}
_UK_OWN_PARAMS = ("search_category", "search_location", "suggested_searches")


def _uk_values(rows):
    out = []
    for row in as_list(rows):
        if not isinstance(row, dict) or row.get("value") in _NO_VALUE or str(row.get("value")).lower().startswith("no m"):
            continue
        out.append({"value": str(row["value"]), "name": _text(str(row.get("label") or "")), "count": to_int(row.get("abundance"))})
    return out


def uk_filter_keys(key, entry):
    """The params one gumtree.com filter is sent as: (min, max) for a range, else (key,)."""
    if _UK_FILTER_TYPES.get(as_dict(entry).get("type")) == "range":
        return entry.get("minKey") or f"min_{key}", entry.get("maxKey") or f"max_{key}"
    return (key,)


def parse_uk_filters(state):
    """The filters a gumtree.com list page offers for its category, in the
    site's own order: [{key, name, type, values, min_values, max_values}].
    type: flag (true), choice (one value), multi_choice (several: a|b),
    range (min-max). Category and place are params of their own and left out."""
    block = as_dict(state.get("resultsPage"))
    dictionary = as_dict(block.get("filtersDictionary"))
    order = [k for k in as_list(block.get("filtersOrder")) if k in dictionary]
    order += [k for k in dictionary if k not in order]
    out = []
    for key in order:
        entry = dictionary.get(key)
        kind = _UK_FILTER_TYPES.get(as_dict(entry).get("type"))
        if key in _UK_OWN_PARAMS or not kind:
            continue
        out.append({
            "key": key,
            "name": _text(entry.get("label")),
            "type": kind,
            "values": _uk_values(entry.get("values")) if kind in ("choice", "multi_choice") else [],
            "min_values": [v["value"] for v in _uk_values(entry.get("minValues"))] if kind == "range" else [],
            "max_values": [v["value"] for v in _uk_values(entry.get("maxValues"))] if kind == "range" else [],
        })
    return out


def parse_uk_sorts(state):
    tokens = {token: name for name, token in refs.SORTS[UK].items()}
    return [{"value": tokens[s.get("value")], "name": _text(s.get("displayValue"))}
            for s in as_list(g(state, "resultsPage", "sortFilter", default=[]))
            if isinstance(s, dict) and s.get("value") in tokens]


def parse_uk_categories(state):
    """The category a gumtree.com list page stands in: its path from the top
    and its sub-categories with their live ad counts."""
    entry = as_dict(g(state, "resultsPage", "filtersDictionary", "search_category", default={}))
    parents = [{"slug": _text(p.get("value")), "name": _text(p.get("label"))} for p in as_list(entry.get("parents"))
               if isinstance(p, dict) and p.get("value") not in ("all", None, "")]
    # the site's own menu names the second level of every top category (without counts)
    menu = {item.get("seoName"): as_list(item.get("subitems")) for item in as_list(g(state, "categoryNav", "items", default=[]))
            if isinstance(item, dict)}
    children = []
    for row in as_list(entry.get("values")):
        if isinstance(row, dict) and row.get("value") not in _NO_VALUE:
            slug = str(row["value"])
            below = [{"id": None, "slug": sub["seoName"], "name": _text(sub.get("name")), "link": refs.category_link(UK, sub["seoName"]),
                      "ads_count": None, "parent": slug, "subcategories": []}
                     for sub in (menu.get(slug) or [] if not parents else []) if isinstance(sub, dict) and sub.get("seoName")]
            children.append({"id": None, "slug": slug, "name": _text(row.get("label")),
                             "link": refs.category_link(UK, slug), "ads_count": to_int(row.get("abundance")),
                             "parent": parents[-1]["slug"] if parents else None, "subcategories": below})
    return {"path": parents, "categories": children}


# ---- gumtree.com: one ad ---------------------------------------------------------------

def _uk_attribute_groups(attributes):
    groups = as_list(as_dict(attributes).get("attributeGroups")) if isinstance(attributes, dict) else []
    out = []
    for group in groups:
        rows = _attributes(as_dict(group).get("attributes"))
        if rows:
            out.append({"name": _text(group.get("label")), "attributes": rows})
    return out


def _uk_job(details, attributes):
    if details.get("l1CategorySeoName") != "jobs":
        return None
    low, high = num(details.get("gfjMinSalary")), num(details.get("gfjMaxSalary"))
    period = _text(details.get("gfjSalaryPeriod"))
    return {
        "company": _text(details.get("gfjHiringOrganizationName")),
        "employment_type": _text(details.get("gfjEmploymentType")).lower() if _text(details.get("gfjEmploymentType")) else None,
        "salary_text": _attribute_value(attributes, "salary_text"),
        "salary_min": amount(low) if low else None,
        "salary_max": amount(high) if high else None,
        "salary_period": period.lower() if period else None,
        "salary_currency": CURRENCIES[UK] if low or high else None,
        "is_remote": _flag(details.get("gfjWorkingFromHome")),
        "industry": _text(details.get("gfjIndustry")),
    }


def _uk_vehicle_check(check):
    check = as_dict(check)
    if not check or "checked" not in check:
        return None
    return {
        "is_checked": _flag(check.get("checked")),
        "is_extended_check": _flag(check.get("extended")),
        "is_not_written_off": (all(check.get(k) for k in ("notCatAorB", "notCatCorD", "notCatSorN"))
                               if all(k in check for k in ("notCatAorB", "notCatCorD", "notCatSorN")) else None),
        "is_not_imported": bool_or_none(check.get("notImported")),
        "has_original_number_plate": bool_or_none(check.get("originalNumberPlate")),
        "has_original_colour": bool_or_none(check.get("originalColour")),
    }


def _uk_ad_reviews(rows):
    out = []
    for row in as_list(rows):
        if isinstance(row, dict):
            out.append(_review(rating=to_int(row.get("rating")), text=multiline(row.get("text")),
                               posted_at=_epoch_ms(row.get("date")), posted_ago=_uk_ago(row.get("formattedDate")),
                               is_reviewer_seller=_flag(row.get("seller")),
                               source={"gt": "gumtree"}.get((row.get("type") or "").lower(), _text(row.get("type"))),
                               reviewer={"name": _text(row.get("reviewerName"))}))
    return out


def uk_phone_of(state):
    """(the number as the ad page holds it, True when it is whole). The page
    shows '0752297XXXX' until its Reveal is clicked; for a dealer's vehicle
    it already carries the whole number."""
    contact = as_dict(state.get("sellerContactDetails"))
    whole = _text(contact.get("revealNumberUnmasked"))
    if whole:
        return whole, True
    masked = _text(contact.get("replyPhone"))
    return masked, bool(masked) and "X" not in masked.upper()


def uk_reveal_token(state):
    return _text(g(state, "sellerContactDetails", "revealSellerTelephoneNumberToken", default=None))


def parse_uk_ad(state, show_hidden_location=False):
    """A gumtree.com ad page -> the ad in full; None when the state is not
    an ad's (the list page a missing ad redirects to, an error page).
    `phone` is what the page holds before its Reveal is clicked."""
    details = as_dict(state.get("adDetails"))
    if not details.get("id"):
        return None
    contact = as_dict(state.get("sellerContactDetails"))
    seller_info = as_dict(state.get("vipSellerInfo"))
    score = as_dict(state.get("sellerRating")) or as_dict(details.get("scoreAndReviews"))
    stats = as_dict(state.get("sellerStats"))
    map_details = as_dict(state.get("mapDetails"))
    attributes = _attributes(details.get("allAttributes")) or _attributes(details.get("attributes"))
    public_id = _text(score.get("accountPublicId"))
    crumbs = [c for c in as_list(g(state, "breadcrumbs", "links", default=[])) if isinstance(c, dict) and c.get("url") not in ("/", None)]
    slug = _uk_category_slug(urlparse(g(state, "baseConfig", "canonicalUrl", default="") or "").path) or \
        (uk_category_path_slug(details.get("currentPageUrl")))
    shown = bool(map_details.get("visibleOnMap"))
    phone = _text(contact.get("replyPhone"))
    verified = as_dict(details.get("identityVerificationData"))
    seller_type = _text(details.get("sellerType"))
    website = website_of(contact.get("websiteUrl")) if _text(contact.get("websiteUrl")) else None
    place, area = _uk_place(details.get("address"))
    location = _location(id=to_int(details.get("locationId")), name=_text(details.get("subArea")) or place,
                         area=_text(details.get("area")) or area, country=_text(details.get("gfjLocationCountry")),
                         address=_text(details.get("address")),
                         latitude=num(map_details.get("latitude")) if shown or show_hidden_location else None,
                         longitude=num(map_details.get("longitude")) if shown or show_hidden_location else None,
                         is_map_shown=_flag(map_details.get("visibleOnMap")))
    if show_hidden_location:
        location["postcode"] = _text(details.get("postcode"))
    return {
        "id": to_int(details.get("id")),
        "title": _text(details.get("title")),
        "link": _text(g(state, "baseConfig", "canonicalUrl", default=None)) or refs.ad_link(UK, details.get("id")),
        "description": multiline("\n".join(str(line).rstrip("\r") for line in as_list(details.get("description")))
                                 if isinstance(details.get("description"), list) else details.get("description")),
        "price": _price(UK, details.get("price"), value=details.get("priceInPounds"), note=details.get("vatInfo"),
                        fee=details.get("buyerProtectionPrice")),
        "category": {"id": to_int(details.get("leafCategoryId")), "name": _text(details.get("categoryName")), "slug": slug},
        "breadcrumbs": [{"name": _text(c.get("name")), "link": refs.site_link(UK, c.get("url"))} for c in crumbs],
        "location": location,
        "images": [u for u in as_list(state.get("images")) if isinstance(u, str) and u],
        "image_count": len(as_list(state.get("images"))),
        "videos": [("https:" + u if u.startswith("//") else u) for u in as_list(g(state, "video", "urls", default=[]))
                   if isinstance(u, str) and u],
        "posted_at": _epoch_ms(details.get("postedDate")),
        "posted_ago": _uk_ago(next((a.get("value") for a in as_list(details.get("allAttributes"))
                                    if isinstance(a, dict) and a.get("key") == "Posted"), None)),
        "created_at": _epoch_ms(details.get("createdDate")),
        "modified_at": _epoch_ms(details.get("lastModifiedDate")),
        "expires_at": iso_day(details.get("gfjValidThroughInISOFormat")),
        "contact_name": _text(contact.get("contactName")),
        "contact_methods": [],
        "website": website,
        "phone": phone,
        "is_phone_revealed": "X" not in phone.upper() if phone else None,
        "seller": _seller(
            id=public_id, user_id=to_int(contact.get("sellerUserId")) or None, account_id=to_int(score.get("accountId")),
            name=_text(score.get("contactName")) or _text(contact.get("contactName")),
            link=refs.seller_link(UK, public_id), ads_link=refs.site_link(UK, details.get("sellerOtherAds")),
            type=seller_type.lower() if seller_type else None, is_business=_flag(details.get("pro")),
            member_for=_text(stats.get("postingSince") or details.get("postingSince")),
            rating=_rating(score.get("average"), score.get("total"), score.get("breakdown"), score.get("type")),
            feedback_tags=_tags(g(seller_info, "reviewItemAndFeedbackSummary", "feedbackSummaryList", default=[]))
            or _tags(seller_info.get("filteredSortedFeedbackTags")),
            badges=[b for b in (_text(x if isinstance(x, str) else as_dict(x).get("label")) for x in as_list(contact.get("badges"))) if b],
            ads_count=to_int(seller_info.get("totalAdvertCount")) or None,
            ads_posted_last_year=to_int(seller_info.get("adsPostedLastYear")) or None,
            categories=[{"name": name, "ads_count": to_int(count)} for name, count in as_dict(seller_info.get("categoriesCount")).items()
                        if to_int(count)],
            last_active_at=iso_datetime(seller_info.get("lastActiveStatus")) if _text(seller_info.get("lastActiveStatus")) else None,
            reply_rate=_text(stats.get("replyRate")), reply_speed=_text(stats.get("replySpeed")),
            is_id_verified=verified.get("status") == "VERIFIED" if verified else None,
            logo=_text(details.get("logoUrl"))),
        "attributes": attributes,
        "attribute_groups": _uk_attribute_groups(details.get("attributes")),
        "vehicle_check": _uk_vehicle_check(state.get("vhcData") or details.get("vhcData")),
        "job": _uk_job(details, attributes),
        "skills": [s for s in (_text(x) for x in as_list(state.get("sellerSkills"))) if s],
        "highlights": [label for label in (_text(as_dict(x).get("label")) for x in as_list(state.get("overview"))
                                           if not g(x, "link", "action", default=None)) if label],
        "reviews": _uk_ad_reviews(state.get("adReviews")),
        "ad_type": None,
        "status": "live",
        "is_featured": _flag(details.get("featured")),
        "is_urgent": _flag(details.get("urgent")),
        "is_premium": None,
        "is_highlighted": _flag(details.get("standout")),
        "is_bumped": _flag(details.get("bumpup")),
        "favourite_count": to_int(details.get("favouriteCount")),
        "has_delivery": None,
        "can_make_offer": _flag(g(state, "sellerActions", "showMakeAnOffer", "showMakeAnOffer", default=None)),
    }


def uk_category_path_slug(path):
    """'/for-sale/computers-software/computers-pcs-laptops/laptops/uk/sunderland' -> 'laptops'."""
    return refs.uk_category_of_path([p for p in (path or "").split("/") if p])


def parse_uk_similar(state):
    return _uk_rows(state.get("similarAds"))


# ---- gumtree.com: sellers --------------------------------------------------------------

def parse_uk_seller(state, seller_id):
    """A gumtree.com profile page -> the seller; None when the state is not a profile's."""
    user = as_dict(state.get("userDetails"))
    if not user or "createdBy" not in user:
        return None
    adverts = as_dict(g(state, "userAdverts", "adverts", default={}))
    rows = as_list(adverts.get("adverts"))
    first = rows[0] if rows and isinstance(rows[0], dict) else {}
    place, area = _uk_place(first.get("location"))
    score = as_dict(user.get("sellerRating"))
    verified = as_dict(user.get("identityVerificationData"))
    return {
        "id": seller_id,
        "name": _text(user.get("createdBy")),
        "link": refs.seller_link(UK, seller_id),
        "country": UK,
        "is_business": _flag(first.get("proAccount")) if first else None,
        "member_since": None,
        "member_for": _text(user.get("postingSince")),
        "location": {"name": place, "area": area, "state": None} if place else None,
        "avatar": _text(user.get("userAvatarUrl")),
        "rating": _rating(score.get("average"), score.get("total"), score.get("breakdown"), "gt"),
        "feedback_tags": _tags(user.get("feedbackSummary")),
        "badges": [b for b in (_text(x if isinstance(x, str) else as_dict(x).get("label")) for x in as_list(user.get("badges"))) if b],
        "active_ads_count": to_int(adverts.get("totalAdverts")),
        "sold_ads_count": None,
        "total_ads_count": to_int(user.get("totalAdvertCount")),
        "categories": [{"name": name, "ads_count": to_int(count)} for name, count in as_dict(user.get("categoriesCount")).items()
                       if to_int(count)],
        "last_active_at": iso_datetime(user.get("lastActiveStatus")) if _text(user.get("lastActiveStatus")) else None,
        "last_active_ago": None,
        "is_id_verified": verified.get("status") == "VERIFIED" if verified else None,
        "is_email_verified": None,
        "is_phone_verified": None,
        "website": None,
        "business": None,
    }


def parse_uk_seller_ads(state, page):
    adverts = as_dict(g(state, "userAdverts", "adverts", default={}))
    paging = as_dict(adverts.get("pagination"))
    total_pages = to_int(paging.get("numberOfPages")) or 1
    return {"ads": _uk_rows(adverts.get("adverts")) if page <= total_pages else [],
            "pagination": _pagination(page, refs.UK_PAGE_SIZE, adverts.get("totalAdverts"), total_pages)}


def parse_uk_reviews(state):
    """The reviews a gumtree.com profile page carries: the latest 25."""
    out = []
    for row in as_list(g(state, "userDetails", "reviews", default=[])):
        if not isinstance(row, dict):
            continue
        reviewer_id = _text(row.get("reviewerPublicAccountId"))
        out.append(_review(
            rating=to_int(row.get("rating")),
            tags=[t["name"] for t in _tags(row.get("feedback"))],
            category=_text(row.get("category")),
            posted_at=_epoch_ms(row.get("date")), posted_ago=_uk_ago(row.get("formattedDate")),
            is_reviewer_seller=_flag(row.get("seller")),
            source={"gt": "gumtree"}.get((row.get("type") or "").lower(), _text(row.get("type"))),
            reviewer={"id": reviewer_id, "name": _text(row.get("reviewerName")), "link": refs.seller_link(UK, reviewer_id)}))
    return out


# ---- gumtree.com: completion -----------------------------------------------------------

def parse_uk_locations(payload):
    out = []
    for row in as_list(as_dict(payload).get("locationList")):
        if isinstance(row, dict) and _text(row.get("name")):
            out.append({"id": to_int(row.get("id")), "name": _text(row.get("name")), "value": _text(row.get("name")),
                        "type": _text(row.get("type")), "area": _text(row.get("city")), "state": None,
                        "latitude": num(row.get("latitude")), "longitude": num(row.get("longitude"))})
    return out


def parse_uk_suggestions(payload):
    """Keyword completions; one the site ties to categories lists them, deepest last."""
    out = []
    for hit in as_list(as_dict(payload).get("hits")):
        if not isinstance(hit, dict) or not _text(hit.get("completion")):
            continue
        categories = [{"id": to_int(c.get("id")), "name": _text(c.get("name")), "slug": _text(c.get("canonicalName"))}
                      for c in as_list(hit.get("categoryPath")) if isinstance(c, dict) and c.get("canonicalName") != "all"]
        out.append({"text": _text(hit.get("completion")), "categories": categories})
    return out


# ---- gumtree.com.au: lists -------------------------------------------------------------

_AU_RELATIVE_RE = re.compile(r"ago$|^yesterday$|^today$|^just now$", re.I)
_AU_DATE_RE = re.compile(r"^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$")


def _au_age(text):
    """gumtree.com.au writes an ad's age as '12 minutes ago', 'Yesterday' or
    a day-first date -> (posted_at as a date or None, posted_ago or None)."""
    text = _text(text)
    if not text:
        return None, None
    if _AU_RELATIVE_RE.search(text):
        return None, text
    return day_first_date(text), None


def _au_attributes(data, extra=None):
    """{name or key: value} -> attribute rows. The site keys them by its own
    label ('Body Type') on an ad and by its attribute name ('carbodytype') in a list."""
    out, seen = [], set()
    for source in (data, extra):
        source = as_dict(source)
        for raw_key, value in as_dict(source.get("data") if isinstance(source.get("data"), dict) else source).items():
            key = lower_snake(str(raw_key)) or str(raw_key)
            if key in ("date_listed", "last_edited"):
                continue
            if isinstance(value, str) and _AU_DATE_RE.match(value.strip()):
                value = day_first_date(value.strip()) or value
            item = _attribute(key, raw_key if re.search(r"[A-Z ]", str(raw_key)) else None, value)
            if item and key not in seen:
                seen.add(key)
                out.append(item)
    return out


def _au_description(value):
    """A gumtree.com.au description as plain text: the older call sends HTML, the v2 call text that may keep a <br>."""
    if not _text(value):
        return None
    value = re.sub(r"[ \t]*\r?\n?[ \t]*<br\s*/?>", "\n", value)          # a <br> after a line break is that one break
    return html_to_text(value) if re.search(r"<[a-zA-Z/][^>]*>", value) else multiline(value)


def _au_images(row):
    urls = [row.get("mainImageUrl"), *as_list(row.get("extraImageUrls"))]
    return [u for u in urls if isinstance(u, str) and u]


def _au_slug(link):
    parts = [p for p in urlparse(link or "").path.split("/") if p]
    return parts[2] if parts[:2] == ["web", "listing"] and len(parts) >= 4 else None


def au_ad_row(row, featured=None):
    """One ad of a gumtree.com.au list (a search, similar ads, a seller's other ads)."""
    if not isinstance(row, dict) or not row.get("id"):
        return None
    images = _au_images(row)
    posted_at, posted_ago = _au_age(row.get("age"))
    attributes = _au_attributes(row.get("mainAttributes"), row.get("autosAttributes"))
    if _text(row.get("carVin")) and not _attribute_value(attributes, "vin"):
        attributes.append({"key": "vin", "name": "VIN", "value": _text(row.get("carVin")), "unit": None})
    seller_kind = _attribute_value(attributes, "forsaleby")
    dealer = _flag(row.get("isPostedByCarDealer"))
    return {
        "id": to_int(row.get("id")),
        "title": _text(row.get("title")),
        "link": refs.site_link(AU, row.get("url")) or refs.ad_link(AU, row.get("id")),
        "description": _au_description(row.get("description")),
        "price": _price(AU, row.get("priceText"), value=row.get("price"), kind=row.get("priceType"),
                        negotiable=row.get("isNegotiable"), previous=row.get("previousPriceString")),
        "category": {"id": to_int(row.get("categoryId")) or None, "name": None, "slug": _au_slug(row.get("url"))},
        "location": _location(name=_text(row.get("location")), area=_text(row.get("locationArea")),
                              state=_text(row.get("locationState")), country="AU", distance_text=_text(row.get("distance"))),
        "image": images[0] if images else None,
        "images": images,
        "image_count": len(images),
        "has_video": _flag(row.get("hasVideo")),
        "posted_at": posted_at,
        "posted_ago": posted_ago,
        "seller": _row_seller(name=_text(row.get("sellerName")),
                              type=("trade" if dealer or (seller_kind or "").lower().startswith("dealer") else
                                    "private" if (seller_kind or "").lower().startswith("private") else None),
                              is_business=dealer),
        "attributes": attributes,
        "ad_type": "wanted" if row.get("isWanted") else "offer",
        "status": None,
        "is_featured": (bool(featured) or bool(row.get("isFeatured"))) if featured is not None or "isFeatured" in row else None,
        "is_urgent": _flag(row.get("isUrgent")),
        "is_premium": _flag(row.get("isPremium")),
        "is_highlighted": _flag(row.get("isHighlighted")),
        "is_bumped": None,
        "favourite_count": None,
        "has_delivery": None,
    }


def parse_au_search(payload, page, size):
    """A /ws/search.json answer. Top ads (the site's promoted rows) come
    first, flagged; a page past the last one is answered as page 1 by the
    site and is an empty page here."""
    data = as_dict(as_dict(payload).get("data"))
    results = as_dict(data.get("results"))
    pager = as_dict(data.get("pager"))
    past_end = (to_int(results.get("pageNum")) or 1) != page
    ads = []
    if not past_end:
        top = [ad for ad in (au_ad_row(row, featured=True) for row in as_list(results.get("topAds"))) if ad]
        seen = {ad["id"] for ad in top}
        ads = top + [ad for ad in (au_ad_row(row, featured=False) for row in as_list(results.get("resultList")))
                     if ad and ad["id"] not in seen]
    reachable = to_int(pager.get("numFound"))
    return {
        "ads": ads,
        "nearby_ads": [] if past_end else [ad for ad in (au_ad_row(r) for r in as_list(results.get("alternativeSearchAds"))) if ad],
        "suggested_keywords": [s for s in (_text(x if isinstance(x, str) else as_dict(x).get("keyword"))
                                           for x in as_list(results.get("suggestedKeywordSearches"))) if s],
        "pagination": _pagination(page, size, results.get("numberFound"),
                                  to_int(pager.get("lastPageNum")) or (-(-reachable // size) if reachable else 1)),
    }


def au_applied(payload):
    """What a /ws/search.json answer says it searched (its searchParams)."""
    data = as_dict(as_dict(payload).get("data"))
    params = as_dict(data.get("searchParams"))
    results = as_dict(data.get("results"))
    category_id = to_int(params.get("categoryId")) or None
    return {
        "query": _text(results.get("keywords")),
        "category": {"id": category_id, "name": _text(params.get("categoryName"))} if category_id else None,
        "location": _text(params.get("locationStr")),
        "location_id": to_int(params.get("locationId")) or None,
        "radius": to_int(params.get("radius")) or None,
        "sort": _text(params.get("sortByName")),
        "page_size": to_int(params.get("pageSize")),
        "params": {k: str(v) for k, v in params.items() if v not in ("", None)},
    }


# ---- gumtree.com.au: filters -----------------------------------------------------------

_AU_ATTRIBUTE_RE = re.compile(r"^attributeMap\[(?P<category>[a-z0-9_]+)\.(?P<name>[a-z0-9_]+?)_(?:s|i|d|b|l|f)(?P<bound>_FROM|_TO)?\]$", re.I)
# menus that are params of their own (category, location, price_min / price_max, ad_type) or promotion flags
_AU_OWN_MENUS = ("CATEGORY_TYPE", "LOCATION_TYPE", "PRICE", "AD_TYPE", "FEATURES_TYPE")
_AU_PLAIN_KEYS = {"priceType": "price_type"}


def _au_public_key(filter_key):
    match = _AU_ATTRIBUTE_RE.match(filter_key or "")
    if match:
        return match.group("name").lower(), match.group("bound")
    return _AU_PLAIN_KEYS.get(filter_key), None


def _au_seo_token(item):
    """How the site writes one filter value in a search link: ('path',
    'carmake') for /carmake-toyota/, ('query', 'forsaleby') for ?forsaleby=ownr."""
    value, link = str(item.get("filterValue") or ""), item.get("seoUrl") or ""
    if not value or not link:
        return None
    parsed = urlparse(link)
    for name, val in parse_qsl(parsed.query):
        if val.lower() == value.lower() and name not in ("sort",):
            return "query", name
    for part in [p for p in parsed.path.split("/") if p]:
        prefix, sep, rest = part.partition("-")
        if sep and unquote(rest).replace("+", " ").lower() == value.lower() or sep and rest.lower() == quote_plus(value).lower():
            return "path", prefix
    return None


def parse_au_filters(payload):
    """The filters a /ws/search.json answer offers for its category, keyed
    by this API's name for each: {key: {key, name, type, values, min_values,
    max_values, upstream, seller_type}}. `upstream` is the site's own param
    (a (from, to) pair for a range); `seo` how its links write it."""
    menus = as_list(g(payload, "data", "filters", "orderedMenus", default=[]))
    found = {}
    for menu in menus:
        if not isinstance(menu, dict) or menu.get("menuType") in _AU_OWN_MENUS:
            continue
        items = [i for i in as_list(menu.get("menuItems")) if isinstance(i, dict)]
        ranged = next((i for i in items if as_list(i.get("minMenuItems")) or as_list(i.get("maxMenuItems"))), None)
        if ranged:
            low = [i for i in as_list(ranged.get("minMenuItems")) if isinstance(i, dict)]
            high = [i for i in as_list(ranged.get("maxMenuItems")) if isinstance(i, dict)]
            low_key = next((i.get("filterKey") for i in low if i.get("filterKey")), None)
            high_key = next((i.get("filterKey") for i in high if i.get("filterKey")), None)
            key = _au_public_key(low_key or high_key)[0]
            if not key or not (low_key and high_key):
                continue
            found[key] = {"key": key, "name": _text(menu.get("filterName")), "type": "range", "values": [],
                          "min_values": [str(i["filterValue"]) for i in low if i.get("filterValue") not in _NO_VALUE],
                          "max_values": [str(i["filterValue"]) for i in high if i.get("filterValue") not in _NO_VALUE],
                          "upstream": (low_key, high_key), "seo": None, "is_seller_type": False}
            continue
        for item in items:
            key, bound = _au_public_key(item.get("filterKey"))
            if not key or bound or item.get("filterValue") in _NO_VALUE:
                continue
            entry = found.setdefault(key, {"key": key, "name": _text(menu.get("filterName")), "type": "choice", "values": [],
                                           "min_values": [], "max_values": [], "upstream": item["filterKey"], "seo": None,
                                           "is_seller_type": menu.get("menuType") == "SELLER_TYPE"})
            if entry["type"] != "choice":
                continue
            entry["seo"] = entry["seo"] or _au_seo_token(item)
            value = str(item["filterValue"])
            known = next((v for v in entry["values"] if v["value"] == value), None)
            count = to_int(item.get("adCount")) or None            # the site sends 0 where it does not count (its popular makes)
            if known is None:
                entry["values"].append({"value": value, "name": _text(item.get("filterName")), "count": count})
            elif not known["count"]:
                known["count"] = count
    return found


def public_filters(filters):
    """parse_au_filters' answer as the endpoint lists it (no upstream names)."""
    return [{k: f[k] for k in ("key", "name", "type", "values", "min_values", "max_values")} for f in filters.values()]


def parse_au_sorts(payload):
    tokens = {token: name for name, token in refs.SORTS[AU].items()}
    return [{"value": tokens[s.get("value")], "name": _text(s.get("name"))}
            for s in as_list(g(payload, "data", "availableSortBy", default=[]))
            if isinstance(s, dict) and s.get("value") in tokens]


# ---- gumtree.com.au: one ad ------------------------------------------------------------

def _au_summary(rows):
    """The v2 call's summary rows -> attributes (the place and the seller's name are fields of their own)."""
    out = []
    for row in as_list(rows):
        if not isinstance(row, dict) or row.get("name") in ("Location", "Listed By"):
            continue
        values = row.get("value") if "value" in row else ", ".join(
            str(as_dict(v).get("text")) for v in as_list(row.get("values")) if as_dict(v).get("text"))
        item = _attribute(lower_snake(str(row.get("name") or "")), row.get("name"), values)
        if item:
            out.append(item)
    return out


def _au_website(value):
    text = _text(value)
    return website_of(text) if text else None


def _au_member_since(poster, profile):
    return year_month(poster.get("memberSince")) or year_month(profile.get("memberYearStart"))


def parse_au_ad(payload, extras=None, show_hidden_location=False, show_dealer_phone=False):
    """A gumtree.com.au ad: the v2 call's answer, filled in from the older
    call's (`extras`: the seller's profile, a dealer's record, attributes,
    the ad's flags) where there is one."""
    ad = as_dict(payload)
    if not ad.get("id"):
        return None
    older = as_dict(as_dict(extras).get("data"))
    vip = as_dict(older.get("vipAd"))
    profile = as_dict(older.get("sellerProfile"))
    dealer = as_dict(older.get("proSeller"))
    poster = as_dict(ad.get("adPosterData"))
    place = as_dict(ad.get("adLocationData"))
    money = as_dict(ad.get("adPriceData"))
    media = as_dict(ad.get("media"))
    images = [u for u in (as_dict(i).get("large") or as_dict(i).get("baseurl") for i in as_list(media.get("images"))) if u]
    seller_id = to_int(poster.get("randomUserId")) or to_int(profile.get("userId"))
    attributes = _au_attributes(vip.get("mainAttributes")) or _au_summary(ad.get("summaryInfo"))
    address_shown = bool(dealer.get("addressDisplayEnabled")) or bool(vip.get("displayAddress"))
    hidden = show_hidden_location
    business = bool(poster.get("proseller") or poster.get("carDealer") or profile.get("proseller"))
    kind = _attribute_value(attributes, "seller_type") or ""
    crumbs = [c for c in as_list(g(ad, "breadCrumbs", "breadCrumbs", default=[])) if isinstance(c, dict)]
    reviews = as_dict(older.get("reviews"))
    link = refs.site_link(AU, older.get("vipSeoUrl")) or refs.ad_link(AU, ad.get("id"))
    last_slug = _au_slug(older.get("vipSeoUrl"))        # the link built from the id alone names no category
    status = _text(ad.get("status"))
    location = _location(id=to_int(place.get("locationId")), name=_text(place.get("suburb")), state=_text(place.get("state")),
                         country="AU", address=_text(place.get("mapAddress")),
                         latitude=num(place.get("latitude")) if address_shown or hidden else None,
                         longitude=num(place.get("longitude")) if address_shown or hidden else None,
                         is_map_shown=address_shown if older else None)
    if hidden:
        location["postcode"] = _text(place.get("postcode"))
    dealer_phone = _text(poster.get("publicPhoneNumber")) if show_dealer_phone else None
    return {
        "id": to_int(ad.get("id")),
        "title": _text(ad.get("title")) or _text(g(ad, "adHeadingData", "title", default=None)),
        "link": link,
        "description": _au_description(ad.get("description")) or _au_description(vip.get("description")),
        "price": _price(AU, money.get("priceText"), value=money.get("amount"), kind=money.get("type"),
                        negotiable=vip.get("isNegotiable") if vip else None, previous=vip.get("previousPriceString"),
                        note=money.get("priceSubText")),
        "category": {"id": to_int(ad.get("categoryId")), "name": _text(ad.get("categoryName")), "slug": last_slug},
        "breadcrumbs": [{"name": _text(c.get("name")), "link": refs.site_link(AU, c.get("url"))} for c in crumbs],
        "location": location,
        "images": images,
        "image_count": len(images),
        "videos": [u for u in (as_dict(v).get("url") or (v if isinstance(v, str) else None) for v in as_list(media.get("videos"))) if u],
        "posted_at": iso_utc(ad.get("datePosted")) if _text(ad.get("datePosted")) else None,
        "posted_ago": None,
        "created_at": None,
        "modified_at": None,
        "expires_at": iso_utc(ad.get("validThrough")) if _text(ad.get("validThrough")) else None,
        "contact_name": _text(poster.get("name")),
        "contact_methods": [m.lower() for m in as_list(older.get("contactMethods")) if isinstance(m, str)],
        "website": _au_website(dealer.get("webUrl")) or _au_website(vip.get("website")),
        "phone": dealer_phone,
        "is_phone_revealed": True if dealer_phone else None,
        "seller": _seller(
            id=seller_id, user_id=to_int(vip.get("userId")), name=_text(poster.get("name")) or _text(profile.get("name")),
            link=refs.seller_link(AU, seller_id), ads_link=refs.seller_link(AU, seller_id),
            type="trade" if business or kind.lower().startswith("dealer") else "private",
            is_business=business, member_since=_au_member_since(poster, profile),
            rating=_rating(reviews.get("averageScoreOverall"), reviews.get("numberOfReviews"), source="gt"),
            ads_count=to_int(profile.get("numberOfAds")),
            last_active_ago=_text(profile.get("lastOnGumtree")),
            reply_rate=_text(profile.get("replyRate")), reply_speed=_text(profile.get("replySpeed")),
            is_phone_verified=_flag(poster.get("phoneVerified")),
            logo=_text(profile.get("businessLogo")) or _text(dealer.get("companyLogoLargeUrl")) or _text(poster.get("profileImageUrl"))
            or _text(profile.get("profilePhotoUrl")),
            licence_number=_text(poster.get("dealerLicenceNumber")),
            address=_text(poster.get("address")) or _text(dealer.get("locationAddress"))),
        "attributes": attributes,
        "attribute_groups": [],
        "vehicle_check": None,
        "job": None,
        "skills": [s for s in (_text(x if isinstance(x, str) else as_dict(x).get("name")) for x in as_list(vip.get("areasOfExpertise"))) if s],
        "highlights": [t for t in (_text(as_dict(x).get("title")) for x in as_list(g(ad, "ancillaryInfo", "buyWithConfidence", default=[]))) if t],
        "reviews": [],
        "ad_type": ("wanted" if vip.get("isWanted") or vip.get("adType") == "WANTED" else "offer") if vip else None,
        "status": status.lower() if status else None,
        "is_featured": _flag(vip.get("isFeatured")),
        "is_urgent": _flag(vip.get("isUrgent")),
        "is_premium": _flag(vip.get("isPremium")),
        "is_highlighted": _flag(vip.get("isHighlighted")),
        "is_bumped": None,
        "favourite_count": None,
        "has_delivery": None,
        "can_make_offer": _flag(ad.get("showMakeAnOffer")),
    }


def parse_au_similar(extras):
    return [ad for ad in (au_ad_row(row) for row in as_list(g(extras, "data", "similarAds", default=[]))) if ad]


# ---- gumtree.com.au: sellers -----------------------------------------------------------

def parse_au_seller(payload, show_dealer_phone=False):
    """A gumtree.com.au profile -> the seller."""
    user = as_dict(payload)
    if not user.get("userId"):
        return None
    score = as_dict(user.get("userProfileRating"))
    company = as_dict(user.get("businessInfo"))
    seller_id = to_int(user.get("userId"))
    active_ago = re.sub(r"^Active\s+", "", _text(user.get("activeLabel")) or "") or None
    joined = re.sub(r"^Joined\s+", "", _text(user.get("joinedLabel")) or "") or None
    business = None
    if company:
        business = {
            "name": _text(company.get("name")),
            "address": _text(company.get("businessAddress")),
            "latitude": num(company.get("latitude")) if _text(company.get("businessAddress")) else None,
            "longitude": num(company.get("longitude")) if _text(company.get("businessAddress")) else None,
            "licence_number": _text(company.get("dealerLicenseNo")),
            "phone": _text(company.get("phoneNumber")) if show_dealer_phone else None,
            "opening_hours": [h for h in (_text(x if isinstance(x, str) else json.dumps(x)) for x in as_list(company.get("tradingHours"))) if h],
        }
    return {
        "id": seller_id,
        "name": _text(user.get("displayName")) or _text(user.get("prosellerName")),
        "link": refs.seller_link(AU, seller_id),
        "country": AU,
        "is_business": _flag(user.get("proseller")),
        "member_since": year_month(joined),
        "member_for": None,
        "location": {"name": _uk_place(user.get("suburb"))[0], "area": None, "state": _uk_place(user.get("suburb"))[1]}
        if _text(user.get("suburb")) else None,
        "avatar": _text(user.get("profilePhotoUrl")),
        "rating": _rating(score.get("overallRating"), score.get("totalRatingCount"), source="gt"),
        "feedback_tags": _tags(score.get("tags")),
        "badges": [b for b in (_text(as_dict(x).get("displayName")) for x in as_list(score.get("badges"))) if b],
        "active_ads_count": to_int(user.get("activeListingCount")),
        "sold_ads_count": to_int(user.get("soldListingCount")),
        "total_ads_count": None,
        "categories": [],
        "last_active_at": None,
        "last_active_ago": active_ago,
        "is_id_verified": None,
        "is_email_verified": _flag(user.get("emailVerified")),
        "is_phone_verified": _flag(g(user, "userPhoneVerification", "phoneVerified", default=None)),
        "website": _au_website(company.get("websiteUrl")),
        "business": business,
    }


def au_listing_row(row):
    """One ad of a seller's list on gumtree.com.au (a short record: no date, one picture)."""
    if not isinstance(row, dict) or not row.get("id"):
        return None
    was = _text(row.get("highestPrice"))                # the highest price the ad has had: "$48,990.00"
    lowered = was if was and first_float(was) != first_float(row.get("price")) else None
    base = au_ad_row({"id": row.get("id"), "title": row.get("title"), "priceText": row.get("price"),
                      "priceType": row.get("priceType"), "description": row.get("description"),
                      "mainImageUrl": row.get("image"), "previousPriceString": lowered})
    place, state = _uk_place(row.get("suburb"))
    base["category"]["id"] = to_int(row.get("categoryId")) or None
    base["location"].update(name=place, state=state)
    base["price"]["note"] = _text(row.get("priceInformation"))
    base["ad_type"] = None
    base["is_featured"] = None
    return base


def parse_au_seller_ads(payload, page, size):
    data = as_dict(payload)
    rows = [ad for ad in (au_listing_row(row) for row in as_list(data.get("profileListingList"))) if ad]
    total = to_int(data.get("totalCount"))
    # a page past the end is answered with no rows AND a total of 0
    return {"ads": rows, "pagination": _pagination(page, size, total if rows or page == 1 else None)}


def parse_au_reviews(payload, page, size):
    data = as_dict(payload)
    out = []
    for row in as_list(data.get("ratings")):
        if not isinstance(row, dict):
            continue
        reviewer_id = to_int(row.get("reviewerRandomId"))
        out.append(_review(
            id=to_int(row.get("id")), rating=to_int(row.get("reviewRating")), text=multiline(row.get("reviewText")),
            posted_ago=_text(row.get("reviewDate")), source="gumtree",
            reviewer={"id": reviewer_id, "name": _text(row.get("userName")), "link": refs.seller_link(AU, reviewer_id),
                      "member_since": year_month(re.sub(r"^Joined\s+", "", _text(row.get("joinedLabel")) or "")),
                      "avatar": _text(row.get("profilePhotoUrl"))}))
    return {"reviews": out, "pagination": _pagination(page, size, data.get("totalCount"))}


# ---- gumtree.com.au: categories and completion -----------------------------------------

def _au_category(node, parent=None):
    node = as_dict(node)
    category_id = to_int(node.get("id"))
    return {
        "id": category_id,
        "slug": None,
        "name": _text(node.get("name")),
        "link": refs.site_link(AU, node.get("seoUrl")),
        "ads_count": None,
        "parent": parent,
        "subcategories": [_au_category(child, category_id) for child in as_list(node.get("children")) if as_dict(child).get("id")],
    }


def parse_au_categories(payload):
    """The whole gumtree.com.au category tree, three levels deep."""
    return [_au_category(node) for node in as_list(payload) if as_dict(node).get("id")]


def flat_categories(tree):
    """Every category of a tree, parents before children."""
    out = []
    for node in tree:
        out.append(node)
        out.extend(flat_categories(node["subcategories"]))
    return out


def parse_au_locations(payload):
    """{"_3003435": "Sydney Region, NSW"} -> places, in the site's order."""
    out = []
    for key, label in as_dict(payload).items():
        place_id = to_int(str(key).lstrip("_"))
        if not place_id or not _text(label):
            continue
        _, state = _uk_place(label)
        out.append({"id": place_id, "name": _text(label), "value": str(place_id), "type": None, "area": None,
                    "state": state, "latitude": None, "longitude": None})
    return out


def parse_au_suggestions(payload):
    """Keyword completions, each with the categories the site ties it to."""
    out, by_text = [], {}
    data = as_dict(payload)
    for block in ("suggestionsWithCategory", "suggestions"):
        for row in as_dict(data.get(block)).values():
            text = plain(row.get("term")) if isinstance(row, dict) else None
            if not text:
                continue
            entry = by_text.get(text)
            if entry is None:
                entry = by_text[text] = {"text": text, "categories": []}
                out.append(entry)
            category_id = to_int(row.get("categoryId")) or None
            if category_id and all(c["id"] != category_id for c in entry["categories"]):
                entry["categories"].append({"id": category_id, "name": _text(row.get("categoryName")), "slug": None})
    return out
