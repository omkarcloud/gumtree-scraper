"""What a search asks each site for: the params of gumtree.com's /search
page and of gumtree.com.au's /ws/search.json, and the check of every filter
against the category's own list. Pure functions, no I/O.

Neither site refuses a filter it does not know: gumtree.com answers the
unfiltered list (`vehicle_make=zzzz` and a `vehicle_make` on laptops both
returned every ad, 2026-12-02) and gumtree.com.au drops a param it cannot
read (two values in one param) or finds nothing (an unknown value). So each
filter is checked here, and a value the site would ignore is a ValueError
(HTTP 400) naming the values it does take.

A filter is written key:value. Several values of one filter: a|b
(gumtree.com only; gumtree.com.au takes one). A range: min-max, with `min`
or `max` for an open end (2018-max, min-30000, 2020-2022).
"""
import re

from gumtree import refs
from gumtree.refs import AU, UK

MAX_PAGE = 50                   # both sites: page 51 is answered as page 1
UK_DEPTH = MAX_PAGE * refs.UK_PAGE_SIZE
AU_DEPTH = 1200                 # rows a gumtree.com.au search reaches (its pager's numFound)
MAX_AU_RADIUS_KM = 500
_RANGE_RE = re.compile(r"^(min|-?[0-9]+(?:\.[0-9]+)?)\s*-\s*(max|-?[0-9]+(?:\.[0-9]+)?)$", re.I)


def parse_range(text):
    """'2018-max' -> ('2018', None); 'min-30000' -> (None, '30000');
    '2020-2022' -> ('2020', '2022'); anything else -> None."""
    match = _RANGE_RE.match((text or "").strip())
    if not match:
        return None
    low, high = match.group(1).lower(), match.group(2).lower()
    low, high = (None if low == "min" else low), (None if high == "max" else high)
    if low is None and high is None:
        return None
    if low is not None and high is not None and float(low) > float(high):
        raise ValueError(f"The range '{text}' starts above its end.")
    return low, high


def named_filters(country, data):
    """The filters given as params of their own (make, model, fuel_type,
    transmission, body_type, colour, condition, year_min / year_max,
    mileage_min / mileage_max) as [[site key, value]] pairs."""
    pairs = []
    for name in ("make", "model", "fuel_type", "transmission", "body_type", "colour", "condition"):
        if data.get(name):
            pairs.append([refs.FILTER_ALIASES[name][country], data[name]])
    for name in ("year", "mileage"):
        low, high = data.get(f"{name}_min"), data.get(f"{name}_max")
        if low is not None or high is not None:
            if low is not None and high is not None and low > high:
                raise ValueError(f"{name}_min is above {name}_max.")
            pairs.append([refs.FILTER_ALIASES[name][country], f"{'min' if low is None else low}-{'max' if high is None else high}"])
    return pairs


def filter_sources(country, data):
    """{site key (lower case): the param it was given in}, so a refusal
    names the caller's own param: `fuel_type`, `year_min`, else `filters`."""
    names = {}
    for name in ("make", "model", "fuel_type", "transmission", "body_type", "colour", "condition"):
        if data.get(name):
            names[refs.FILTER_ALIASES[name][country].lower()] = name
    for name in ("year", "mileage"):
        given = [f"{name}_{bound}" for bound in ("min", "max") if data.get(f"{name}_{bound}") is not None]
        if given:
            names[refs.FILTER_ALIASES[name][country].lower()] = " / ".join(given)
    for key, _ in data.get("filters") or []:
        alias = refs.FILTER_ALIASES.get(key.lower())
        names[(alias[country] if alias else key).lower()] = "filters"
    return names


def _param(names, key):
    return (names or {}).get(key.lower(), "filters")


def merged_filters(country, data, link_filters=None):
    """Every filter of a call, later sources winning: a search link's own,
    the named params, then `filters` (whose keys may be this API's names:
    make -> vehicle_make / carmake)."""
    merged = {}
    for key, value in link_filters or []:
        merged[key] = value
    for key, value in named_filters(country, data):
        merged[key] = value
    for key, value in data.get("filters") or []:
        alias = refs.FILTER_ALIASES.get(key.lower())
        merged[alias[country] if alias else key] = value
    return [[key, value] for key, value in merged.items()]


# ---- gumtree.com -----------------------------------------------------------------------

def uk_filter_params(pairs):
    """[[key, value]] -> the params the site's own filter links carry:
    key=a,b for values, min_<key> / max_<key> for a range. (Whether the
    category has the filter is checked against the answer: check_uk_filters.)"""
    params = []
    for key, value in pairs:
        span = parse_range(value)
        if span:
            low, high = span
            if low is not None:
                params.append([f"min_{key}", low])
            if high is not None:
                params.append([f"max_{key}", high])
        else:
            params.append([key, ",".join(v.strip().lower() for v in value.split("|") if v.strip())])
    return params


def uk_search_params(text=None, category=None, location=None, radius=None, price_min=None, price_max=None,
                     seller_type=None, sort=None, urgent_only=False, with_photos=False, filters=None, page=1):
    """The query of a gumtree.com /search page, in the order its own links write it."""
    params = [["search_category", category or "all"], ["search_location", location or "uk"]]
    if text:
        params.append(["q", text])
    if radius:
        params.append(["distance", radius])
    if price_min is not None:
        params.append(["min_price", price_min])
    if price_max is not None:
        params.append(["max_price", price_max])
    if seller_type:
        params.append(["seller_type", seller_type])
    params += uk_filter_params(filters or [])
    if urgent_only:
        params.append(["urgent_filter", "true"])
    if with_photos:
        params.append(["photos_filter", "true"])
    params.append(["sort", refs.SORTS[UK][sort or "relevance"]])
    if page > 1:
        params.append(["page", page])
    return params


def uk_link_request(link, overrides, page):
    """A gumtree.com search link -> (path, params) of the page to ask for:
    the link as it was written, the caller's own params over its query, the
    page as that form of link names it (/search?page=N, or /page<N> in a
    category path)."""
    params = {key: value for key, value in link["params"]}
    for key, value in overrides:
        params[key] = value
    path = link["path"]
    if page > 1:
        if link["is_search_path"]:
            params["page"] = page
        else:
            path = f"{path}/page{page}"
    return path, [[key, value] for key, value in params.items()]


def _values_help(entry):
    values = [v["value"] for v in entry["values"]][:40]
    return ", ".join(values) + (", …" if len(entry["values"]) > 40 else "")


def check_uk_filters(pairs, offered, seller_type=None, flags=(), names=None):
    """Raise ValueError for a filter the category's own list (parse_uk_filters
    of the answer) does not have, or a value it does not list."""
    by_key = {f["key"]: f for f in offered}
    for key in ([*(["seller_type"] if seller_type else []), *flags]):
        if key not in by_key:
            name = {"urgent_filter": "urgent_only", "photos_filter": "with_photos"}.get(key, key)
            raise ValueError(f"{name}: this category has no such filter on gumtree.com.")
    for key, value in pairs:
        entry = by_key.get(key)
        if entry is None:
            raise ValueError(f"{_param(names, key)}: this category has no filter '{key}' on gumtree.com (a filter that depends on "
                             f"another, like vehicle_model on vehicle_make, appears once that one is chosen). "
                             f"/gumtree/categories/filters lists them.")
        span = parse_range(value)
        if entry["type"] == "range":
            if not span:
                raise ValueError(f"{_param(names, key)}: '{key}' is a range: write {key}:min-max (2018-max, min-30000).")
            continue
        if span and entry["type"] != "range" and not any(v["value"] == value for v in entry["values"]):
            raise ValueError(f"{_param(names, key)}: '{key}' is not a range. Its values: {_values_help(entry)}.")
        asked = [v.strip() for v in value.split("|") if v.strip()]
        if entry["type"] == "flag":
            if [v.lower() for v in asked] != ["true"]:
                raise ValueError(f"{_param(names, key)}: '{key}' is a switch: write {key}:true.")
            continue
        if entry["type"] == "choice" and len(asked) > 1:
            raise ValueError(f"{_param(names, key)}: '{key}' takes one value.")
        known = {v["value"].lower() for v in entry["values"]}
        for one in asked:
            if known and one.lower() not in known:
                raise ValueError(f"{_param(names, key)}: '{key}' has no value '{one}'. Its values: {_values_help(entry)}.")


# ---- gumtree.com.au --------------------------------------------------------------------

def _au_value(entry, asked, param="filters"):
    """The site's token for a value given as that token or as its label ('Automatic' -> 'a')."""
    wanted = asked.strip().lower()
    for value in entry["values"]:
        if value["value"].lower() == wanted or (value["name"] or "").lower() == wanted:
            return value["value"]
    raise ValueError(f"{param}: '{entry['key']}' has no value '{asked}' on gumtree.com.au. Its values: {_values_help(entry)}.")


def au_filter_params(pairs, offered, names=None):
    """[[key, value]] checked against the category's own filters
    (parse_au_filters) -> the params the site reads them from."""
    params = []
    for key, value in pairs:
        entry = offered.get(key.lower())
        if entry is None:
            raise ValueError(f"{_param(names, key)}: this category has no filter '{key}' on gumtree.com.au (a filter that depends "
                             f"on another, like carmodel on carmake, appears once that one is chosen). "
                             f"/gumtree/categories/filters lists them.")
        if entry["type"] == "range":
            span = parse_range(value)
            if not span:
                raise ValueError(f"{_param(names, key)}: '{key}' is a range: write {key}:min-max (2018-max, min-50000).")
            low_key, high_key = entry["upstream"]
            if span[0] is not None:
                params.append([low_key, span[0]])
            if span[1] is not None:
                params.append([high_key, span[1]])
            continue
        if "|" in value:
            raise ValueError(f"{_param(names, key)}: gumtree.com.au takes one value per filter ('{key}' was given several).")
        params.append([entry["upstream"], _au_value(entry, value, _param(names, key))])
    return params


def au_seller_type_params(seller_type, offered):
    """private / trade -> the category's own seller filter (cars: 'Private
    seller' / 'Dealer used'). A category without one is a ValueError."""
    entry = next((f for f in offered.values() if f["is_seller_type"]), None)
    if entry is None:
        raise ValueError("seller_type: this category has no seller filter on gumtree.com.au (the car categories have one).")
    start = "private" if seller_type == "private" else "dealer"
    value = next((v["value"] for v in entry["values"] if (v["name"] or "").lower().startswith(start)), None)
    if value is None:
        raise ValueError(f"seller_type: this category's seller filter has no '{seller_type}' value. Its values: {_values_help(entry)}.")
    return [[entry["upstream"], value]]


def au_search_params(text=None, category_id=None, location_id=None, radius=None, price_min=None, price_max=None,
                     sort=None, ad_type=None, urgent_only=False, filter_params=None, page=1, size=24):
    """The query of /ws/search.json, as the site's own page sends it."""
    params = []
    if category_id:
        params.append(["categoryId", category_id])
    if text:
        params.append(["keywords", text])
    if location_id:
        params.append(["locationId", location_id])
        if radius:
            params.append(["radius", radius])
    if price_min is not None:
        params.append(["minPrice", price_min])
    if price_max is not None:
        params.append(["maxPrice", price_max])
    if ad_type:
        params.append(["offerType", refs.AD_TYPES[ad_type]])
    if urgent_only:
        params.append(["urgentOnly", "true"])
    params += filter_params or []
    params += [["pageNum", page], ["pageSize", size], ["sortByName", refs.SORTS[AU][sort or "relevance"]]]
    return params


def check_au_echo(sent, applied):
    """The site names the params it read (searchParams). One it left out was
    dropped, and a sort it replaced is not offered in the category."""
    echoed = applied["params"]
    for key, value in sent:
        if key in ("pageNum", "pageSize", "keywords", "minPrice", "maxPrice", "urgentOnly"):
            continue
        if key == "sortByName":
            if (applied["sort"] or "") != value:
                name = next(n for n, token in refs.SORTS[AU].items() if token == value)
                raise ValueError(f"sort: '{name}' is not offered in this category on gumtree.com.au.")
            continue
        if key in ("categoryId", "locationId"):
            if str(echoed.get(key) or "") != str(value):
                name = "category" if key == "categoryId" else "location"
                raise LookupError(f"{name} {value} not found on gumtree.com.au")
            continue
        if str(echoed.get(key, "")).lower() != str(value).lower():
            raise ValueError(f"The site did not read '{key}={value}'.")


def au_link_filters(link, offered):
    """The filters a gumtree.com.au search link carries -> ([[key, value]],
    the rest of what it asks: sort, price, ad type). A segment or param this
    API cannot read is a ValueError naming it."""
    by_seo = {tuple(f["seo"]): f for f in offered.values() if f.get("seo")}
    ranges = {f["key"]: f for f in offered.values() if f["type"] == "range"}
    pairs, rest = [], {}
    for segment in link["segments"]:
        prefix, sep, value = segment.partition("-")
        entry = by_seo.get(("path", prefix)) if sep else None
        if entry is not None:
            pairs.append([entry["key"], value.replace("+", " ")])
            continue
        entry = ranges.get(prefix) if sep else None
        span = re.match(r"^([0-9]*)__([0-9]*)$", value) if entry is not None else None
        if span and (span.group(1) or span.group(2)):
            pairs.append([entry["key"], f"{span.group(1) or 'min'}-{span.group(2) or 'max'}"])
            continue
        if link.get("location") and "place" not in rest:
            rest["place"] = segment            # the place's slug (/s-laptops/sydney/…): the code's l<id> names the place
            continue
        raise ValueError(f"query: the link carries a part this API cannot read: '{segment}'. Give that filter in `filters`.")
    sorts = {token: name for name, token in refs.SORTS[AU].items()}
    for key, value in link["params"]:
        entry = by_seo.get(("query", key))
        if entry is not None:
            pairs.append([entry["key"], value])
        elif key == "sort":
            if value not in sorts:
                raise ValueError(f"query: the link asks for a sort this API does not know: '{value}'.")
            rest["sort"] = sorts[value]
        elif key == "price":
            low, _, high = value.partition("__")
            rest["price_min"] = int(float(low)) if low else None
            rest["price_max"] = int(float(high)) if high else None
        elif key == "ad":
            rest["ad_type"] = {"offering": "offer", "wanted": "wanted"}.get(value.lower())
        elif key in ("view", "utm_source", "utm_medium", "utm_campaign", "gclid"):
            continue
        else:
            raise ValueError(f"query: the link carries a parameter this API cannot read: '{key}'. Give that filter in `filters`.")
    rest.pop("place", None)
    return pairs, rest
