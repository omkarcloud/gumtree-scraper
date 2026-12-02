"""Reference resolvers, link builders and the choice tables for /gumtree/*.

Gumtree is two sites that share a name and nothing else: gumtree.com (the
United Kingdom, country "uk") and gumtree.com.au (Australia, "au"). A link
names its site by its host, so a link decides the country by itself.

ONE param per input: `ad` accepts an ad id OR an ad link; `seller` a
seller id OR a profile link; `query` keywords OR a whole search link;
`category` a category slug / id OR a category link. Resolvers raise
ValueError with a user-facing message (RefField turns it into a 400).

Identifier shapes (2026-12-02):
  * ad        digits. UK 10 today (1805600373; old ads have fewer), the
              last path segment of /p/<category>/<slug>/<id> (the two
              middle segments may be anything). AU 10 (1346041753), the last
              segment of /web/listing/<category>/<id> or of the older
              /s-ad/<place>/<category>/<slug>/<id>.
  * seller    UK: the 32-hex public id of /profile/account/<id> (the ad's
              seller.id). The numeric user id the site also carries opens
              no page. AU: the number of /web/s-user/<id> (13 digits today),
              the ad's seller.id. The older AU link /s-seller/<name>/<old
              id>/rank/1 holds another number, which only the site's own
              page can turn into the new one.
  * category  UK: a slug (laptops, cars, property-to-rent), the value of
              ?search_category= and the last segment of a category path.
              AU: a number (18553 Laptops), the `c<id>` of a search link.
  * location  UK: a place name, a postcode or a place slug, as typed into
              the site's own box. AU: a place id (3003435 Sydney Region),
              the `l<id>` of a search link, or a name the site's own
              location search places.
"""
import re
from urllib.parse import parse_qsl, unquote, urlparse

UK, AU = "uk", "au"
SITES = {UK: "https://www.gumtree.com", AU: "https://www.gumtree.com.au"}
AU_API = "https://gt-api.gumtree.com.au/web"
_HOSTS = {"gumtree.com": UK, "gumtree.com.au": AU}
COUNTRIES = {"uk": UK, "gb": UK, "au": AU}          # the `country` param -> the site

AD_ID_RE = re.compile(r"^[0-9]{6,12}$")
UK_SELLER_RE = re.compile(r"^[0-9a-f]{32}$", re.I)
AU_SELLER_RE = re.compile(r"^[0-9]{6,16}$")
UK_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NUMBER_RE = re.compile(r"^[0-9]{1,9}$")
AU_PLACE_ID_RE = re.compile(r"^[0-9]{5,9}$")        # a gumtree.com.au place id (3003435); a shorter number is a postcode

MAX_LOCATION_LENGTH = 80
MAX_FILTERS = 20
MAX_QUERY_LENGTH = 200

_AD_HELP = ("Must be an ad id (1805600373) or an ad link (https://www.gumtree.com/p/laptops/<title>/1805600373, "
            "https://www.gumtree.com.au/web/listing/laptops/1346041753).")
_SELLER_HELP = ("Must be a seller id (the ad's seller.id: e6c2788bdbd658b69402e95108198d89 on gumtree.com, "
                "5893099465525 on gumtree.com.au) or a profile link "
                "(https://www.gumtree.com/profile/account/<id>, https://www.gumtree.com.au/web/s-user/<id>).")
_CATEGORY_HELP = ("Must be a category slug (laptops, cars: gumtree.com), a category id (18553: gumtree.com.au), "
                  "a category name of gumtree.com.au (Laptops) or a category link. /gumtree/categories/list has them.")
_LOCATION_HELP = ("Must be a place name or postcode (Manchester, M1 1AE, Sydney), or a gumtree.com.au place id "
                  "(3003435). /gumtree/locations/search finds them.")
_FILTERS_HELP = ("Must be key:value pairs separated by commas, with the keys and values of "
                 "/gumtree/categories/filters: vehicle_fuel_type:diesel|petrol for several values, "
                 "vehicle_mileage:min-30000 or vehicle_registration_year:2020-2022 for a range.")
_OTHER_SITE = "gumtree.co.za (South Africa) is another site this API does not read; only gumtree.com and gumtree.com.au."


def country_of(*found, asked=None):
    """The site a call goes to: the country its link (or id shape) names,
    else the `country` param, else the UK. A link of one site next to the
    other site's `country` is a ValueError naming both."""
    named = [c for c in found if c]
    for country in named[1:]:
        if country != named[0]:
            raise ValueError("The values given name both gumtree.com and gumtree.com.au.")
    if named and asked and asked != named[0]:
        raise ValueError(f"country: {asked} was asked for, but the value given belongs to "
                         f"{SITES[named[0]].split('//www.')[1]}.")
    return named[0] if named else asked or UK


def is_link(value):
    lowered = (value or "").lower()
    return lowered.startswith(("http://", "https://", "//")) or bool(re.match(r"^(?:www\.|m\.|my\.)?gumtree\.co", lowered))


def site_url(value):
    """A gumtree.com / gumtree.com.au link -> (country, its parsed URL);
    None when the value is no link. Another host is a ValueError."""
    value = (value or "").strip()
    if not is_link(value):
        return None
    url = value
    if url.startswith("//"):
        url = "https:" + url
    elif not url.lower().startswith("http"):
        url = "https://" + url
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == "gumtree.co.za" or host.endswith(".gumtree.co.za"):
        raise ValueError(_OTHER_SITE)
    for name, country in _HOSTS.items():
        if host == name or host.endswith("." + name):
            return country, parsed
    raise ValueError("Must be a gumtree.com or gumtree.com.au link.")


def _segments(parsed):
    return [unquote(p) for p in (parsed.path or "").split("/") if p]


# ---- ads -----------------------------------------------------------------------------

def _ad_of_path(country, parts):
    if not parts or not AD_ID_RE.match(parts[-1]):
        return None
    if country == UK and parts[0] == "p" and len(parts) >= 2:
        return parts[-1]
    if country == AU and (parts[0] == "s-ad" or parts[:2] == ["web", "listing"]) and len(parts) >= 3:
        return parts[-1]
    return None


def resolve_ad(value):
    """Ad id or ad link -> {"id": the id as text, "country": the site the
    link names, None for a bare id}."""
    value = (value or "").strip()
    found = site_url(value)
    if found is not None:
        country, parsed = found
        ad_id = _ad_of_path(country, _segments(parsed))
        if ad_id:
            return {"id": ad_id, "country": country}
        raise ValueError(_AD_HELP)
    if AD_ID_RE.match(value):
        return {"id": value, "country": None}
    raise ValueError(_AD_HELP)


# ---- sellers -------------------------------------------------------------------------

def resolve_seller(value):
    """Seller id or profile link -> {"id", "country"}. The id's own shape
    names the site: 32 hex characters on gumtree.com, a number on
    gumtree.com.au."""
    value = (value or "").strip()
    found = site_url(value)
    if found is not None:
        country, parsed = found
        parts = _segments(parsed)
        if country == UK and parts[:2] == ["profile", "account"] and len(parts) >= 3 and UK_SELLER_RE.match(parts[2]):
            return {"id": parts[2].lower(), "country": UK}
        if country == AU and parts[:2] == ["web", "s-user"] and len(parts) >= 3 and AU_SELLER_RE.match(parts[2]):
            return {"id": parts[2], "country": AU}
        if country == AU and parts[:1] == ["s-seller"]:
            raise ValueError("That is the older gumtree.com.au seller link, whose number only the site's own page "
                             "turns into the seller id. Use the ad's seller.id (/gumtree/ads/details) or a "
                             "https://www.gumtree.com.au/web/s-user/<id> link.")
        if country == UK and parts[:1] == ["sellerads"]:
            raise ValueError("That link lists a seller's ads by one of their ads. Use the ad's seller.id "
                             "(/gumtree/ads/details) or a https://www.gumtree.com/profile/account/<id> link.")
        raise ValueError(_SELLER_HELP)
    if UK_SELLER_RE.match(value):
        return {"id": value.lower(), "country": UK}
    if AU_SELLER_RE.match(value):
        return {"id": value, "country": AU}
    raise ValueError(_SELLER_HELP)


# ---- categories ----------------------------------------------------------------------

_AU_CODE_RE = re.compile(r"^(?P<keyword>k0)?(?:c(?P<category>[0-9]+))?(?:l(?P<location>[0-9]+))?(?:r(?P<radius>[0-9]+))?$")
_UK_PAGE_RE = re.compile(r"^page([0-9]+)$")
_AU_PAGE_RE = re.compile(r"^page-([0-9]+)$")
_CATEGORY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &,/'+-]{0,79}$")


def au_code(segment):
    """The last segment of a gumtree.com.au search link (k0c18553l3003435r50)
    -> {"keyword": bool, "category", "location", "radius"} with the numbers
    as text; None when the segment is not such a code."""
    match = _AU_CODE_RE.match(segment or "")
    if not match or not any(match.groups()):
        return None
    return {"keyword": bool(match.group("keyword")), "category": match.group("category"),
            "location": match.group("location"), "radius": match.group("radius")}


def uk_category_of_path(parts):
    """The category slug of a gumtree.com category path: the last segment
    before the place (/for-sale/computers-software/uk/london ->
    computers-software), a page segment left out."""
    parts = [p for p in parts if not _UK_PAGE_RE.match(p)]
    if "uk" in parts:
        parts = parts[:parts.index("uk")]
    return parts[-1].lower() if parts and UK_SLUG_RE.match(parts[-1].lower()) else None


def resolve_category(value):
    """Category slug / id / name or category link -> {"value", "country"}:
    a slug of gumtree.com, a number of gumtree.com.au, or a name api.py
    looks up in the Australian category tree."""
    value = " ".join((value or "").split())
    found = site_url(value)
    if found is not None:
        country, parsed = found
        parts = _segments(parsed)
        if country == UK:
            slug = dict(parse_qsl(parsed.query)).get("search_category") if parts[:1] == ["search"] else None
            slug = slug or (None if parts[:1] in (["search"], ["p"], ["profile"], ["sellerads"]) else uk_category_of_path(parts))
            if slug and UK_SLUG_RE.match(slug.lower()):
                return {"value": slug.lower(), "country": UK}
        else:
            code = au_code(parts[-1]) if parts else None
            if code and code["category"]:
                return {"value": code["category"], "country": AU}
        raise ValueError(_CATEGORY_HELP)
    if _NUMBER_RE.match(value):
        return {"value": str(int(value)), "country": AU}
    if _CATEGORY_NAME_RE.match(value):
        return {"value": value, "country": None}
    raise ValueError(_CATEGORY_HELP)


# ---- locations -----------------------------------------------------------------------

def resolve_location(value):
    """A place as typed -> {"value", "country"}: a number is a
    gumtree.com.au place id, anything else a name or postcode."""
    value = " ".join((value or "").split())
    if not value or len(value) > MAX_LOCATION_LENGTH or is_link(value):
        raise ValueError(_LOCATION_HELP)
    if AU_PLACE_ID_RE.match(value):
        return {"value": str(int(value)), "country": AU}
    return {"value": value, "country": None}


# ---- filters -------------------------------------------------------------------------

_FILTER_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,59}$")


def resolve_filters(value):
    """'vehicle_fuel_type:diesel|petrol, vehicle_mileage:min-30000' ->
    [["vehicle_fuel_type", "diesel|petrol"], ["vehicle_mileage",
    "min-30000"]] (api.py checks each against the category's own filters)."""
    pairs = []
    for raw in str(value or "").split(","):
        item = raw.strip()
        if not item:
            continue
        key, sep, val = item.partition(":")
        key, val = key.strip(), " ".join(val.split())
        if not sep or not val or not _FILTER_KEY_RE.match(key):
            raise ValueError(f"'{item}' is not key:value. {_FILTERS_HELP}")
        if any(key.lower() == k.lower() for k, _ in pairs):
            raise ValueError(f"The filter '{key}' is given twice; write its values as {key}:a|b.")
        pairs.append([key, val])
    if not pairs:
        raise ValueError(_FILTERS_HELP)
    if len(pairs) > MAX_FILTERS:
        raise ValueError(f"At most {MAX_FILTERS} filters.")
    return pairs


# ---- search links --------------------------------------------------------------------

# what a gumtree.com search link carries that is not one of the site's filters
_UK_LINK_SKIPPED = ("requestid", "guess_search_category", "hitrecallallcateflag", "utm_source", "utm_medium",
                    "utm_campaign", "utm_content", "utm_term", "gclid")
_NOT_A_SEARCH = {
    UK: {"p": "an ad", "profile": "a seller", "sellerads": "a seller"},
    AU: {"s-ad": "an ad", "s-seller": "a seller", "s-user": "a seller"},
}


def _uk_search_link(parsed, parts):
    """A gumtree.com search link -> {"path", "params", "page"}: the path
    without its page segment and the query without its page, as the site
    wrote them. Two forms: /search?<params> and the category path
    /<category path>[/uk/<place>][/page<N>]?<params>."""
    page, kept = None, []
    for part in parts:
        match = _UK_PAGE_RE.match(part)
        if match:
            page = int(match.group(1))
        else:
            kept.append(part)
    params = []
    for key, val in parse_qsl(parsed.query, keep_blank_values=False):
        if key.lower() in _UK_LINK_SKIPPED or not val.strip():
            continue
        if key == "page":
            page = int(val) if val.isdigit() and int(val) >= 1 else page
            continue
        params.append([key, val.strip()])
    if not kept:
        raise ValueError("That is the gumtree.com home page, not a search link.")
    return {"path": "/" + "/".join(kept), "params": params, "page": page, "is_search_path": kept == ["search"]}


def _au_search_link(parsed, parts):
    """A gumtree.com.au search link -> {"category", "location", "radius",
    "keywords", "segments", "params", "page"}: what its code segment
    (k0c18553l3003435r50) names, the keyword segment before it, the filter
    segments (carmake-toyota) and the query (sort, price, forsaleby...) for
    api.py to read against the category's own filters."""
    if not parts or not parts[0].startswith("s-"):
        raise ValueError("Must be a gumtree.com.au search link (https://www.gumtree.com.au/s-laptops/c18553).")
    code = au_code(parts[-1])
    body = parts[:-1] if code else parts
    code = code or {"keyword": False, "category": None, "location": None, "radius": None}
    page, segments = None, []
    for part in body[1:]:
        match = _AU_PAGE_RE.match(part)
        if match:
            page = int(match.group(1))
        else:
            segments.append(part)
    keywords = None
    if code["keyword"]:
        # the keyword is the segment right before the code; a link of keywords alone is /s-<keywords>/k0
        keywords = segments.pop() if segments else body[0][2:]
        keywords = " ".join(keywords.replace("+", " ").split()) or None
    params = [[k, v.strip()] for k, v in parse_qsl(parsed.query, keep_blank_values=False) if v.strip()]
    return {"category": code["category"], "location": code["location"], "radius": code["radius"],
            "keywords": keywords, "segments": segments, "params": params, "page": page}


def resolve_search_link(value):
    """A search link of either site -> {"country", ...what it asks for}."""
    found = site_url(value)
    if found is None:
        raise ValueError("Must be a gumtree.com or gumtree.com.au search link.")
    country, parsed = found
    parts = _segments(parsed)
    kind = _NOT_A_SEARCH[country].get(parts[0] if parts else "")
    if kind or (country == AU and parts[:1] == ["web"]):
        endpoint = "/gumtree/ads/details reads one ad" if kind == "an ad" or parts[:2] == ["web", "listing"] \
            else "/gumtree/sellers/ads lists a seller's ads"
        raise ValueError(f"That is {kind or 'an ad or seller'} link: {endpoint}. `query` takes keywords or a search link.")
    link = _uk_search_link(parsed, parts) if country == UK else _au_search_link(parsed, parts)
    return {"country": country, **link}


def resolve_query(value):
    """`query`: keywords -> {"text": ...}; a search link -> {"link": {...}}."""
    value = " ".join((value or "").split())
    if is_link(value):
        return {"link": resolve_search_link(value)}
    if len(value) > MAX_QUERY_LENGTH:
        raise ValueError(f"Longer than maximum length {MAX_QUERY_LENGTH}.")
    return {"text": value}


# ---- links ---------------------------------------------------------------------------

def site_link(country, path):
    """A path of one site -> its full link; a full link stays; None for nothing."""
    if not path:
        return None
    if path.startswith("http"):
        return path
    return SITES[country] + (path if path.startswith("/") else "/" + path)


def ad_link(country, ad_id):
    if not ad_id:
        return None
    return f"{SITES[UK]}/p/ad/ad/{ad_id}" if country == UK else f"{SITES[AU]}/web/listing/ad/{ad_id}"


def seller_link(country, seller_id):
    if not seller_id:
        return None
    return f"{SITES[UK]}/profile/account/{seller_id}" if country == UK else f"{SITES[AU]}/web/s-user/{seller_id}"


def category_link(country, value):
    if not value:
        return None
    return f"{SITES[UK]}/search?search_category={value}" if country == UK else f"{SITES[AU]}/s-ads/c{value}"


# ---- choice tables -------------------------------------------------------------------

# public sort name -> the site's own token. gumtree.com's menu (sortFilter): Most relevant, Most recent,
# Price low to high / high to low, Nearest first. gumtree.com.au's (availableSortBy): Best Match, Most
# Recent, Cheapest, Most Expensive, and in the car categories kilometres and year both ways.
SORTS = {
    UK: {"relevance": "relevance", "newest": "date", "price_asc": "price_lowest_first",
         "price_desc": "price_highest_first", "nearest": "distance"},
    AU: {"relevance": "rank", "newest": "date", "price_asc": "price_asc", "price_desc": "price_desc",
         "mileage_asc": "carmileageinkms_a", "mileage_desc": "carmileageinkms_d",
         "year_asc": "caryear_a", "year_desc": "caryear_d"},
}
SORT_NAMES = ("relevance", "newest", "price_asc", "price_desc", "nearest", "mileage_asc", "mileage_desc",
              "year_asc", "year_desc")
SELLER_TYPES = ("private", "trade")
AD_TYPES = {"offer": "OFFER", "wanted": "WANTED"}       # gumtree.com.au's offerType
# miles around a gumtree.com place: the site's own distance menu (distanceFilter)
UK_DISTANCES = (1, 3, 5, 10, 15, 30, 50, 75, 100, 1000)
AU_PAGE_SIZES = (24, 48, 96)                            # resultsPerPageOptions; 200 is answered as 96
UK_PAGE_SIZE = 25                                       # organic ads on a gumtree.com page; promoted rows come on top

# this API's own filter names -> the site's filter: gumtree.com's key, and the attribute name of
# gumtree.com.au (its key is attributeMap[<category>.<name>_s], read from the category's own menus)
FILTER_ALIASES = {
    "make": {UK: "vehicle_make", AU: "carmake"},
    "model": {UK: "vehicle_model", AU: "carmodel"},
    "fuel_type": {UK: "vehicle_fuel_type", AU: "fueltype"},
    "transmission": {UK: "vehicle_transmission", AU: "cartransmission"},
    "body_type": {UK: "vehicle_body_type", AU: "carbodytype"},
    "colour": {UK: "vehicle_colour", AU: "colour"},
    "condition": {UK: "common_for_sale_condition", AU: "condition"},
    "year": {UK: "vehicle_registration_year", AU: "caryear"},
    "mileage": {UK: "vehicle_mileage", AU: "carmileageinkms"},
}
