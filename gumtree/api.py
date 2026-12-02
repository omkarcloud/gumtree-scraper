"""The /gumtree/* endpoint functions (route_glue's route_table calls them
with the schema's loaded kwargs).

Every endpoint serves two sites: gumtree.com ("uk", the default) and
gumtree.com.au ("au"). The site is the one a link or an id names, else the
`country` param (refs.country_of).

Caching (cache.cached_call) sits here, on the answers and on the pieces
several endpoints read:

  gumtree.search        a search page
  gumtree.ad            one ad's upstream page, parsed: ads/details and
                        ads/similar slice it, so both cost one fetch
  gumtree.phone         a gumtree.com ad's phone number, once revealed
  gumtree.seller_page   a gumtree.com profile page, parsed: sellers/details,
                        the first page of sellers/ads and sellers/reviews
  gumtree.seller        a gumtree.com.au profile
  gumtree.place         a place name gumtree.com.au's location search placed
  gumtree.au_filters    the filters of a gumtree.com.au category (a search
                        there is checked against them before it is sent)
  the category tree     gumtree.com.au's, parsed once per process a day

The routes that take website contacts (ads/details, sellers/details) are
given no TTL by their wrapper: the answers are cached here.
"""
import threading

import config
from cache import cached_call
from gumtree import cache_config as ttl
from gumtree import parsers, queries, refs
from gumtree.fetch import (GumtreeNotFound, GumtreeUpstreamError, fetch_au_ad, fetch_au_ad_extras, fetch_au_categories,
                           fetch_au_locations, fetch_au_search, fetch_au_seller, fetch_au_seller_ads,
                           fetch_au_seller_reviews, fetch_au_suggestions, fetch_uk_ad, fetch_uk_locations,
                           fetch_uk_page, fetch_uk_phone, fetch_uk_seller, fetch_uk_suggestions)
from gumtree.refs import AU, UK
from scraper_utils import memo

SITE_NAMES = {UK: "gumtree.com", AU: "gumtree.com.au"}
UK_WIDE = ("uk", "united kingdom")
AU_DEFAULT_SIZE = refs.AU_PAGE_SIZES[0]
AU_SELLER_ADS_SIZE = 24         # the profile page asks for 12; 48 answered all 45 ads of one seller (2026-11-28)
AU_REVIEWS_SIZE = 20            # the profile page asks for 10; 100 answered all 92 ratings of one seller (2026-12-02)
MAX_SIMILAR = 10                # both sites' ad pages carry 9-10 similar ads

_tree_store = {}
_tree_lock = threading.Lock()


def _state(html, label):
    state = parsers.page_state(html)
    if state is None:
        raise GumtreeUpstreamError(f"{label}: the page's data could not be read")
    return state


# ---- gumtree.com.au: the category tree and places (shared) -------------------------------

def _build_tree():
    tree = parsers.parse_au_categories(fetch_au_categories())
    flat = parsers.flat_categories(tree)
    return {"tree": tree, "by_id": {c["id"]: c for c in flat},
            "by_name": {c["name"].casefold(): c for c in reversed(flat) if c["name"]}}


def _tree():
    """gumtree.com.au's categories, parsed (one fetch per process a day)."""
    return memo.expiring(_tree_store, _tree_lock, "tree", ttl.TREE_SECONDS, _build_tree)


def _au_category(value):
    """`category` as given (an id or a name) -> its record in the tree. An
    unknown one is NotFound: the site would search every category instead."""
    tree = _tree()
    text = str(value)
    record = tree["by_id"].get(int(text)) if text.isdigit() else tree["by_name"].get(text.casefold())
    if record is None:
        raise GumtreeNotFound(f"category '{value}' not found on gumtree.com.au. /gumtree/categories/list?country=au lists them.")
    return record


def _fetch_place(text):
    """The place gumtree.com.au's own completion gives for a name: the one
    named exactly so, else its region ('Sydney' -> 'Sydney Region, NSW'), else the first."""
    rows = parsers.parse_au_locations(fetch_au_locations(text))
    names = {row["name"].partition(",")[0].casefold(): row for row in reversed(rows)}
    wanted = text.casefold()
    return names.get(wanted) or names.get(wanted + " region") or (rows[0] if rows else None)


def _au_place(value):
    """A gumtree.com.au place as given -> its id: a place id is one already
    (refs.resolve_location's reading: a shorter number is a postcode), a name
    or postcode is what the site's own location search places first (cached)."""
    if refs.AU_PLACE_ID_RE.match(str(value)):
        return int(value)
    found = cached_call("gumtree.place", {"text": str(value).casefold()}, _fetch_place, ttl.LOCATIONS_CACHE)
    if not found:
        raise GumtreeNotFound(f"location '{value}' not found on gumtree.com.au. /gumtree/locations/search?country=au finds "
                              f"the places it knows.")
    return found["id"]


def _fetch_au_filters(category_id, make):
    """The filters and sorts gumtree.com.au offers in a category (with a
    make chosen, its models too), read from a search answer."""
    params = queries.au_search_params(category_id=category_id, sort="newest", size=AU_DEFAULT_SIZE)
    if make:
        params.insert(1, [make[0], make[1]])
    payload = fetch_au_search(params)
    return {"filters": parsers.parse_au_filters(payload), "sorts": parsers.parse_au_sorts(payload)}


def _au_offered(category_id, pairs):
    """A category's own filters. Its models hang on a make: when the call
    names one, the list is read with that make chosen."""
    base = cached_call("gumtree.au_filters", {"category_id": category_id, "make": None}, _fetch_au_filters, ttl.FILTERS_CACHE)
    make_key = refs.FILTER_ALIASES["make"][AU]
    chosen = next((value for key, value in pairs if key.lower() == make_key), None)
    entry = base["filters"].get(make_key)
    if not chosen or entry is None:
        return base
    upstream = queries.au_filter_params([[make_key, chosen]], base["filters"], names={make_key: "make"})[0]
    with_make = cached_call("gumtree.au_filters", {"category_id": category_id, "make": upstream}, _fetch_au_filters,
                            ttl.FILTERS_CACHE)
    # with a make chosen the site lists only its popular makes: the full list of makes stays
    return {"filters": {**with_make["filters"], make_key: entry}, "sorts": with_make["sorts"]}


# ---- ads/search --------------------------------------------------------------------------

def _refuse(data, names):
    """A param the site of this call has no use for is a 400 saying which site takes it."""
    for name, reason in names.items():
        if data.get(name) not in (None, False):
            raise ValueError(f"{name}: {reason}")


def _uk_search(data, link):
    _refuse(data, {
        "ad_type": "gumtree.com keeps wanted ads in categories of their own (category=stuff-wanted); gumtree.com.au takes it.",
        "limit": "a gumtree.com page holds the site's own 25 ads (plus its promoted rows); gumtree.com.au takes 24, 48 or 96.",
    })
    sort = data.get("sort")
    if sort and sort not in refs.SORTS[UK]:
        raise ValueError(f"sort: gumtree.com has no '{sort}'. Its sorts: {', '.join(refs.SORTS[UK])}.")
    category = (data.get("category") or {}).get("value")
    location = (data.get("location") or {}).get("value")
    radius = data.get("radius")
    if radius is not None and radius not in refs.UK_DISTANCES:
        raise ValueError(f"radius: gumtree.com takes {', '.join(str(d) for d in refs.UK_DISTANCES)} (miles; 1000 = nationwide).")
    page = data["page"]
    pairs = queries.merged_filters(UK, data)
    text = (data.get("query") or {}).get("text")
    if link:
        if (category or location) and not link["is_search_path"]:
            raise ValueError("category / location: that search link names them in its own path. Give the link alone, or "
                             "the params without a link.")
        overrides = [pair for pair in queries.uk_search_params(
            category=category, location=location, radius=radius, price_min=data.get("price_min"),
            price_max=data.get("price_max"), seller_type=data.get("seller_type"), sort=sort,
            urgent_only=bool(data.get("urgent_only")), with_photos=bool(data.get("with_photos")), filters=pairs)
            if not (pair[0] == "search_category" and not category) and not (pair[0] == "search_location" and not location)
            and not (pair[0] == "sort" and not sort)]
        path, params = queries.uk_link_request(link, overrides, page)
    else:
        path = "/search"
        params = queries.uk_search_params(
            text=text, category=category, location=location, radius=radius, price_min=data.get("price_min"),
            price_max=data.get("price_max"), seller_type=data.get("seller_type"), sort=sort,
            urgent_only=bool(data.get("urgent_only")), with_photos=bool(data.get("with_photos")), filters=pairs, page=page)
    try:
        html = fetch_uk_page(path, params, label="search", moves=2)
    except GumtreeNotFound:
        if link:
            raise GumtreeNotFound("that search link opens no page on gumtree.com")
        raise GumtreeNotFound(f"category '{category}' not found on gumtree.com. /gumtree/categories/list lists them.")
    state = _state(html, "search")
    if "resultsPage" not in state:
        raise GumtreeNotFound("that link opens no list of ads on gumtree.com")
    applied = parsers.uk_applied(state)
    if location and location.casefold() not in UK_WIDE and len(applied["location_path"]) <= 1:
        raise GumtreeNotFound(f"location '{location}' not found on gumtree.com. /gumtree/locations/search finds the places it knows.")
    if radius and (not location or location.casefold() in UK_WIDE) and not link:
        raise ValueError("radius needs a place or a postcode in `location`.")
    offered = parsers.parse_uk_filters(state)
    queries.check_uk_filters(pairs, offered, seller_type=data.get("seller_type"),
                             flags=[key for key, on in (("urgent_filter", data.get("urgent_only")),
                                                        ("photos_filter", data.get("with_photos"))) if on],
                             names=queries.filter_sources(UK, data))
    found = parsers.parse_uk_search(state, page)
    sorts = {token: name for name, token in refs.SORTS[UK].items()}
    category_now = applied["category"] if applied["category"] and applied["category"]["slug"] != "all" else None
    return {
        "country": UK,
        "query": applied["query"],
        "category": {"id": None, "slug": category_now["slug"], "name": category_now["name"]} if category_now else None,
        "location": applied["location"],
        "radius": radius,
        "sort": sorts.get(applied["sort"], applied["sort"]),
        "filters": applied["filters"],
        **found,
    }


def _au_search(data, link):
    _refuse(data, {"with_photos": "gumtree.com.au has no such filter; gumtree.com takes it."})
    link = link or {}
    category = (data.get("category") or {}).get("value") or link.get("category")
    location = (data.get("location") or {}).get("value")
    record = _au_category(category) if category else None
    category_id = record["id"] if record else None
    # a link's l<id> is a place id whatever its length; `location` may be an id, a name or a postcode
    place_id = _au_place(location) if location else int(link["location"]) if link.get("location") else None
    pairs = queries.merged_filters(AU, data)
    seller_type = data.get("seller_type")
    asked = {"sort": data.get("sort"), "price_min": data.get("price_min"), "price_max": data.get("price_max"),
             "ad_type": data.get("ad_type")}
    filter_params = []
    if pairs or seller_type or link.get("segments") or link.get("params"):
        if category_id:
            make_key = refs.FILTER_ALIASES["make"][AU]
            in_link = [[make_key, seg.partition("-")[2]] for seg in link.get("segments") or [] if seg.startswith(make_key + "-")]
            offered = _au_offered(category_id, pairs + in_link)
        elif pairs or seller_type:
            raise ValueError("category: filters and seller_type need a category on gumtree.com.au (each category has its own).")
        else:
            offered = {"filters": {}, "sorts": []}
        if link:
            from_link, rest = queries.au_link_filters(link, offered["filters"])
            pairs = queries.merged_filters(AU, data, from_link)
            asked = {key: asked[key] if asked[key] is not None else rest.get(key) for key in asked}
        filter_params = queries.au_filter_params(pairs, offered["filters"], names=queries.filter_sources(AU, data))
        if seller_type:
            filter_params += queries.au_seller_type_params(seller_type, offered["filters"])
    sort = asked["sort"]
    if sort and sort not in refs.SORTS[AU]:
        raise ValueError(f"sort: gumtree.com.au has no '{sort}'. Its sorts: {', '.join(refs.SORTS[AU])}.")
    radius = data.get("radius") if data.get("radius") is not None else (int(link["radius"]) if link.get("radius") else None)
    if radius is not None and not place_id:
        raise ValueError("radius needs a place in `location`.")
    if radius is not None and radius > queries.MAX_AU_RADIUS_KM:
        raise ValueError(f"radius: at most {queries.MAX_AU_RADIUS_KM} (km) on gumtree.com.au.")
    size = data.get("limit") or AU_DEFAULT_SIZE
    if size not in refs.AU_PAGE_SIZES:
        raise ValueError(f"limit: gumtree.com.au takes {', '.join(str(s) for s in refs.AU_PAGE_SIZES)}.")
    page = data["page"]
    text = (data.get("query") or {}).get("text") or link.get("keywords")
    params = queries.au_search_params(text=text, category_id=category_id, location_id=place_id, radius=radius,
                                      price_min=asked["price_min"], price_max=asked["price_max"], sort=sort,
                                      ad_type=asked["ad_type"], urgent_only=bool(data.get("urgent_only")),
                                      filter_params=filter_params, page=page, size=size)
    payload = fetch_au_search(params)
    applied = parsers.au_applied(payload)
    try:
        queries.check_au_echo(params, applied)
    except LookupError as e:
        raise GumtreeNotFound(f"{e}. /gumtree/locations/search?country=au finds the places it knows.")
    found = parsers.parse_au_search(payload, page, size)
    sorts = {token: name for name, token in refs.SORTS[AU].items()}
    return {
        "country": AU,
        "query": applied["query"],
        "category": {"id": record["id"], "slug": None, "name": record["name"]} if record else None,
        "location": applied["location"],
        "radius": applied["radius"],
        "sort": sorts.get(applied["sort"], applied["sort"]),
        "filters": [{"key": key, "value": value} for key, value in pairs]
        + ([{"key": "seller_type", "value": seller_type}] if seller_type else []),
        **found,
    }


def _ads_search(**data):
    link = (data.get("query") or {}).get("link")
    country = refs.country_of(link and link["country"], (data.get("category") or {}).get("country"),
                              (data.get("location") or {}).get("country"), asked=data.get("country"))
    return _uk_search(data, link) if country == UK else _au_search(data, link)


def ads_search(**data):
    return cached_call("gumtree.search", data, _ads_search, ttl.SEARCH_CACHE)


# ---- ads/details, ads/similar ------------------------------------------------------------

def _other_site(country):
    other = AU if country == UK else UK
    return f"For a {SITE_NAMES[other]} ad, give its link or country={other}."


def _fetch_ad_page(country, ad_id):
    """One ad's upstream page, parsed: {"ad", "similar", "reveal"}. Unknown ad -> NotFound."""
    missing = GumtreeNotFound(f"ad {ad_id} not found on {SITE_NAMES[country]}: it does not exist, or it was removed. "
                              + _other_site(country))
    if country == UK:
        try:
            state = _state(fetch_uk_ad(ad_id), f"ad {ad_id}")
        except GumtreeNotFound:
            raise missing
        ad = parsers.parse_uk_ad(state, show_hidden_location=config.GUMTREE_HIDDEN_LOCATION)
        if ad is None:
            raise missing
        whole, is_whole = parsers.uk_phone_of(state)
        return {"ad": ad, "similar": parsers.parse_uk_similar(state),
                "reveal": {"phone": whole if is_whole else None, "token": parsers.uk_reveal_token(state)}}
    try:
        payload = fetch_au_ad(ad_id)
    except GumtreeNotFound:
        raise missing
    extras = fetch_au_ad_extras(ad_id)
    ad = parsers.parse_au_ad(payload, extras, show_hidden_location=config.GUMTREE_HIDDEN_LOCATION,
                             show_dealer_phone=config.GUMTREE_AU_DEALER_PHONE)
    if ad is None:
        raise missing
    return {"ad": ad, "similar": parsers.parse_au_similar(extras), "reveal": None}


def _ad_page(country, ad_id):
    return cached_call("gumtree.ad", {"country": country, "ad_id": ad_id}, _fetch_ad_page, ttl.AD_CACHE)


def _fetch_phone(ad_id, token, link):
    return {"phone": fetch_uk_phone(ad_id, token, link)}


def _ad_ref(data):
    ad = data["ad"]
    return refs.country_of(ad["country"], asked=data.get("country")), ad["id"]


def _ads_details(**data):
    country, ad_id = _ad_ref(data)
    page = _ad_page(country, ad_id)
    ad = dict(page["ad"])
    if data.get("include_phone"):
        if country == AU:
            raise ValueError("include_phone: gumtree.com.au reveals a seller's number to signed-in members only; "
                             "gumtree.com reveals it without a sign-in on some ads.")
        reveal = page["reveal"] or {}
        number = reveal.get("phone")
        if not number and ad["phone"]:
            number = cached_call("gumtree.phone", {"ad_id": ad_id, "token": reveal.get("token"), "link": ad["link"]},
                                 _fetch_phone, ttl.PHONE_CACHE)["phone"]
        if number:
            ad["phone"], ad["is_phone_revealed"] = number, True
    return {"country": country, **ad}


def ads_details(**data):
    return cached_call("gumtree.details", data, _ads_details, ttl.AD_CACHE)


def ads_similar(**data):
    country, ad_id = _ad_ref(data)
    rows = _ad_page(country, ad_id)["similar"][:data.get("limit") or MAX_SIMILAR]
    return {"country": country, "ad_id": int(ad_id), "count": len(rows), "ads": rows}


# ---- sellers -----------------------------------------------------------------------------

def _seller_ref(data):
    seller = data["seller"]
    return refs.country_of(seller["country"], asked=data.get("country")), seller["id"]


def _missing_seller(country, seller_id):
    return GumtreeNotFound(f"seller {seller_id} not found on {SITE_NAMES[country]}")


def _fetch_uk_seller_page(seller_id, page):
    """A gumtree.com profile page, parsed: the seller, that page of their ads, their latest reviews."""
    try:
        state = _state(fetch_uk_seller(seller_id, page), f"seller {seller_id}")
    except GumtreeNotFound:
        raise _missing_seller(UK, seller_id)
    seller = parsers.parse_uk_seller(state, seller_id)
    if seller is None:
        raise _missing_seller(UK, seller_id)
    return {"seller": seller, "ads": parsers.parse_uk_seller_ads(state, page), "reviews": parsers.parse_uk_reviews(state)}


def _uk_seller_page(seller_id, page=1):
    return cached_call("gumtree.seller_page", {"seller_id": seller_id, "page": page}, _fetch_uk_seller_page,
                       ttl.SELLER_CACHE if page == 1 else ttl.SEARCH_CACHE)


def _fetch_au_seller(seller_id):
    try:
        seller = parsers.parse_au_seller(fetch_au_seller(seller_id), show_dealer_phone=config.GUMTREE_AU_DEALER_PHONE)
    except GumtreeNotFound:
        raise _missing_seller(AU, seller_id)
    if seller is None:
        raise _missing_seller(AU, seller_id)
    return seller


def _au_seller(seller_id):
    return cached_call("gumtree.seller", {"seller_id": seller_id}, _fetch_au_seller, ttl.SELLER_CACHE)


def sellers_details(**data):
    country, seller_id = _seller_ref(data)
    return _uk_seller_page(seller_id)["seller"] if country == UK else _au_seller(seller_id)


def _seller_head(seller):
    return {"country": seller["country"], "seller_id": seller["id"], "seller_name": seller["name"], "seller_link": seller["link"]}


def _sellers_ads(**data):
    country, seller_id = _seller_ref(data)
    page = data["page"]
    if country == UK:
        if data.get("limit"):
            raise ValueError("limit: a gumtree.com profile page holds the site's own 25 ads; gumtree.com.au takes up to 48.")
        first = _uk_seller_page(seller_id)
        # the site answers a page far past the end with an error: learn the last page from the first
        last = first["ads"]["pagination"]["total_pages"] or 1
        shown = first if page == 1 else _uk_seller_page(seller_id, page) if page <= last else None
        ads = shown["ads"]["ads"] if shown else []
        return {**_seller_head(first["seller"]), "ads": ads, "pagination": {**first["ads"]["pagination"], "page": page}}
    size = data.get("limit") or AU_SELLER_ADS_SIZE
    seller = _au_seller(seller_id)
    found = parsers.parse_au_seller_ads(fetch_au_seller_ads(seller_id, page, size), page, size)
    if found["pagination"]["total_count"] is None:      # a page past the end: the site sends no total with it
        found["pagination"] = parsers._pagination(page, size, seller["active_ads_count"])
    return {**_seller_head(seller), **found}


def sellers_ads(**data):
    return cached_call("gumtree.seller_ads", data, _sellers_ads, ttl.SEARCH_CACHE)


def _sellers_reviews(**data):
    country, seller_id = _seller_ref(data)
    page = data["page"]
    if country == UK:
        if data.get("limit"):
            raise ValueError("limit: gumtree.com shows a seller's latest 25 reviews, all on one page; gumtree.com.au takes up to 100.")
        found = _uk_seller_page(seller_id)
        reviews = found["reviews"]
        return {**_seller_head(found["seller"]), "rating": found["seller"]["rating"], "feedback_tags": found["seller"]["feedback_tags"],
                "reviews": reviews if page == 1 else [],
                "pagination": parsers._pagination(page, len(reviews) or 25, len(reviews), 1)}
    size = data.get("limit") or AU_REVIEWS_SIZE
    seller = _au_seller(seller_id)
    found = parsers.parse_au_reviews(fetch_au_seller_reviews(seller_id, page, size), page, size)
    return {**_seller_head(seller), "rating": seller["rating"], "feedback_tags": seller["feedback_tags"], **found}


def sellers_reviews(**data):
    return cached_call("gumtree.reviews", data, _sellers_reviews, ttl.SELLER_CACHE)


# ---- search/suggestions, locations/search ------------------------------------------------

def _search_suggestions(query, country):
    country = country or UK
    rows = (parsers.parse_uk_suggestions(fetch_uk_suggestions(query)) if country == UK
            else parsers.parse_au_suggestions(fetch_au_suggestions(query)))
    return {"country": country, "query": query, "count": len(rows), "suggestions": rows}


def search_suggestions(**data):
    return cached_call("gumtree.suggestions", data, _search_suggestions, ttl.SUGGESTIONS_CACHE)


def _locations_search(query, country):
    country = country or UK
    rows = (parsers.parse_uk_locations(fetch_uk_locations(query)) if country == UK
            else parsers.parse_au_locations(fetch_au_locations(query)))
    return {"country": country, "query": query, "count": len(rows), "locations": rows}


def locations_search(**data):
    return cached_call("gumtree.locations", data, _locations_search, ttl.LOCATIONS_CACHE)


# ---- categories --------------------------------------------------------------------------

def _uk_category_state(slug, pairs=None):
    """The gumtree.com list page of a category (newest first, the whole UK), for its filters and sub-categories."""
    params = queries.uk_search_params(category=slug, sort="newest", filters=pairs)
    try:
        state = _state(fetch_uk_page("/search", params, label=f"category {slug or 'all'}"), f"category {slug}")
    except GumtreeNotFound:
        raise GumtreeNotFound(f"category '{slug}' not found on gumtree.com. /gumtree/categories/list lists them.")
    if "resultsPage" not in state:
        raise GumtreeNotFound(f"category '{slug}' not found on gumtree.com. /gumtree/categories/list lists them.")
    return state


def _category_ref(data, required=False):
    category = data.get("category") or {}
    country = refs.country_of(category.get("country"), asked=data.get("country"))
    if required and not category.get("value"):
        raise ValueError("category is required.")
    return country, category.get("value")


def _categories_list(**data):
    country, value = _category_ref(data)
    if country == UK:
        found = parsers.parse_uk_categories(_uk_category_state(value))
        rows = found["categories"]
        return {"country": UK, "parent": found["path"][-1] if value and found["path"] else None,
                "path": found["path"], "count": len(parsers.flat_categories(rows)), "categories": rows}
    tree = _tree()
    if value:
        record = _au_category(value)
        rows, parent, path = record["subcategories"], {"id": record["id"], "name": record["name"]}, []
        node = record
        while node:
            path.insert(0, {"id": node["id"], "name": node["name"]})
            node = tree["by_id"].get(node["parent"]) if node["parent"] else None
    else:
        rows, parent, path = tree["tree"], None, []
    return {"country": AU, "parent": parent, "path": path, "count": len(parsers.flat_categories(rows)), "categories": rows}


def categories_list(**data):
    return cached_call("gumtree.categories", data, _categories_list, ttl.CATEGORIES_CACHE)


def _categories_filters(**data):
    country, value = _category_ref(data, required=True)
    pairs = queries.merged_filters(country, data)
    if country == UK:
        state = _uk_category_state(value, pairs)
        offered = parsers.parse_uk_filters(state)
        queries.check_uk_filters(pairs, offered, names=queries.filter_sources(UK, data))
        applied = parsers.uk_applied(state)
        return {"country": UK, "category": {"id": None, "slug": value, "name": (applied["category"] or {}).get("name")},
                "chosen": [{"key": key, "value": val} for key, val in pairs],
                "sorts": parsers.parse_uk_sorts(state), "count": len(offered), "filters": offered}
    record = _au_category(value)
    offered = _au_offered(record["id"], pairs)
    queries.au_filter_params(pairs, offered["filters"], names=queries.filter_sources(AU, data))
    rows = parsers.public_filters(offered["filters"])
    return {"country": AU, "category": {"id": record["id"], "slug": None, "name": record["name"]},
            "chosen": [{"key": key, "value": val} for key, val in pairs],
            "sorts": offered["sorts"], "count": len(rows), "filters": rows}


def categories_filters(**data):
    return cached_call("gumtree.category_filters", data, _categories_filters, ttl.FILTERS_CACHE)
