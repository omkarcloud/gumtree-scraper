"""Gumtree transport: plain curl_cffi with chrome TLS on two sites that share
a name and nothing else. No browser, no login, no captcha.

gumtree.com (United Kingdom)
  Every page carries its data as `window.clientData = "<url-encoded JSON>"`
  (parsers.page_state reads it). Surfaces:

    GET /search?search_category=&search_location=&q=&sort=&page=…   a search page
    GET /<category path>[/uk/<place>][/page<N>]?…                   the same list by its path (search links)
    GET /p/<category>/<slug>/<id>                                   an ad (the two middle segments may be anything)
    GET /profile/account/<public id>[?page=N]                       a seller: profile, 25 ads a page, the latest 25 reviews
    GET /ajax/location/prefix?input=                                place completion (JSON)
    POST /bff-api/search-sug                                        keyword completion (JSON; needs a `reqId`, any uuid)
    GET /ajax/motors/reveal/number/<id>                             the "Reveal" click of an ad's phone number (JSON)

  The site's firewall answers HTTP 247 (a 581-byte script challenge) once one
  ADDRESS has asked for 5 searches or profile pages, and keeps that address
  out for about 10 minutes (2026-11-28: still refused after 5 minutes, let in
  after 10). So the default exit is the UK gateway exit, which sends every
  request from a new address (80 of 80 searches in a row, 2026-12-02); the cookies a
  gateway request was handed are dropped before the next one, since they
  would only tie the addresses together. On any other exit a session serves
  ONE request.

  A missing ad answers 302 to /for-sale?adRemoved=true (a search page, HTTP
  200 once followed), a removed one 410, letters where the id goes 404.
  Redirects are never followed.

gumtree.com.au (Australia)
  Its pages sit behind a browser challenge (HTTP 403); its JSON calls do not:

    GET www.gumtree.com.au/ws/search.json?categoryId=&keywords=&locationId=&pageNum=&pageSize=&sortByName=…
    GET www.gumtree.com.au/ws/vip.json?adId=                        an ad as the older page read it (seller, dealer, attributes, similar ads)
    GET gt-api.gumtree.com.au/web/vip/v2/init-data/<id>             an ad as today's page reads it (404 unknown id, 400 a bad one)
    GET gt-api…/web/user-profile-service/<id>[/listings|/rating-details]?page=&size=
    GET gt-api…/web/category/all-menus                              the category tree
    GET www.gumtree.com.au/j-auto-suggest.json?query=               keyword completion
    GET www.gumtree.com.au/j-suggest-location.json?query=           place completion

  /ws/search.json answers 403 without a search page as its referer, and
  without the `machId` cookie. Any plain JSON
  call hands one out; it is a token the server signed, not tied to the
  address or the session that got it (one opened the search from three other
  addresses, and a four-day-old one still did, 2026-12-02), and a made-up
  value is refused with HTTP 400. ONE is kept for the whole process in an
  identity_pool.Pool (shared mode) and replaced when the search refuses it.
  /ws/vip.json answers 503 with a short page for an ad it does not have, so
  the v2 call decides whether an ad exists.

Egress: config.GUMTREE_EXIT for gumtree.com (the UK gateway exit) and
config.GUMTREE_AU_EXIT for gumtree.com.au (the server's own IP); the last
retry of a call rides the first exit of config.GUMTREE_FALLBACK_EXITS /
GUMTREE_AU_FALLBACK_EXITS. One session per thread and exit; a retryable
failure drops it, so the retry rides a fresh exit.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  GumtreeUpstreamError  transport failure / 5xx / an unexpected body   retryable
  GumtreeBlocked        403 / 429 / the 247 challenge / a page where
                        data was expected                              retryable
  GumtreeBadRequest     the site rejected the parameters (400)         never retried
  GumtreeNotFound       unknown ad / seller / category                 never retried
"""
import json
import threading
import uuid
from urllib.parse import quote, urlencode

import config
import egress
import identity_pool
from gumtree.refs import AU, AU_API, SITES, UK
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import retry, sessions

IMPERSONATE = "chrome"
PAGE_TIMEOUT = 30
GATEWAY_TIMEOUT = 20            # a gateway request gets 29 s at most: fail early, retry on a new address
JSON_TIMEOUT = 25
CHALLENGE_STATUS = 247          # gumtree.com's firewall: a script challenge in place of the page
SESSIONS_PER_THREAD = 4         # (site, exit step) pairs a thread keeps open
AU_WARM_URL = SITES[AU] + "/j-auto-suggest.json?query=a"

# The headers of each kind of call, as the sites' own pages send them
# (samples/pages/*.request.json and samples/calls/*.request.json of the
# research, 2026-11-28). user-agent, the sec-ch-ua hints, accept-encoding and
# the cookies are the session's own; accept-language follows the exit.
UK_PAGE_HEADERS = {
    "accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,image/jxl,image/avif,image/webp,image/apng,"
               "*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"),
    "priority": "u=0, i",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}
UK_AJAX_HEADERS = {
    "accept": "*/*",
    "priority": "u=1, i",
    "referer": SITES[UK] + "/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}
UK_SUGGEST_HEADERS = {**UK_AJAX_HEADERS, "accept": "application/json", "content-type": "application/json",
                      "origin": SITES[UK]}
# what the page's script adds to the "Reveal" call (x-gumtree-token is the ad page's own token)
UK_REVEAL_HEADERS = {**UK_AJAX_HEADERS, "content-type": "application/json", "x-requested-with": "XMLHttpRequest",
                     "x-platform": "desktop_web", "x-source": "reveal"}
# referer: the search page the call is made from. /ws/search.json answers 403 without one, and with the home
# page's (2026-12-02: a /s-… page 3 of 3, the home page and no referer 0 of 2).
AU_SITE_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "priority": "u=1, i",
    "referer": SITES[AU] + "/s-ads",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}
AU_API_HEADERS = {
    "accept": "*/*",
    "content-type": "application/json",
    "origin": SITES[AU],
    "priority": "u=1, i",
    "referer": SITES[AU] + "/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
}


class GumtreeUpstreamError(UpstreamError):
    """Transport failure, 5xx or an unexpected body — retryable."""


class GumtreeBlocked(GumtreeUpstreamError, Blocked):
    """403 / 429, the 247 challenge, or a page where data was expected — retryable."""


class GumtreeBadRequest(BadRequest):
    """The site rejected the parameters (HTTP 400) — never retried."""


class GumtreeNotFound(NotFound):
    """No such ad, seller or category — never retried."""


# ---- sessions --------------------------------------------------------------------------

# One curl session per request thread, site and exit (a curl handle must not
# be shared across threads). A session carries nothing expensive.
_local = threading.local()


def _exits(country):
    """The exits of one site: its knob, then its fallback exits in order."""
    if country == UK:
        return [config.GUMTREE_EXIT, *(e for e in config.GUMTREE_FALLBACK_EXITS if e)]
    return [config.GUMTREE_AU_EXIT, *(e for e in config.GUMTREE_AU_FALLBACK_EXITS if e)]


def _step(country):
    """0 = the site's own exit; 1 = its first fallback, for the last retry of a call."""
    return 1 if getattr(_local, "past_gateway", False) and len(_exits(country)) > 1 else 0


def _is_gateway(exit):
    return bool(config.gateway_exit(exit))


def _session(country):
    step = _step(country)
    return sessions.keyed(sessions.thread_store(_local), (country, step),
                          lambda: egress.exit_session(_exits(country)[step], impersonate=IMPERSONATE),
                          SESSIONS_PER_THREAD)


def _drop_session(country=None):
    """Close the thread's sessions (of one site, or all) so the retry rides a fresh exit."""
    store = sessions.thread_store(_local)
    for key in [k for k in store if country is None or k[0] == country]:
        sessions.drop_keyed(store, key)


def _retrying(fn, country):
    """fn() under the shared retry policy: only GumtreeUpstreamError (Blocked
    included) is retried, each time on a fresh session; the last retry rides
    the site's fallback exit. NotFound and BadRequest surface at once."""
    def failed(error):
        print(f"gumtree: {SITES[country].split('//www.')[1]} attempt failed: {type(error).__name__}: {error}")
        _drop_session(country)
    return retry.run_flagged(fn, config, GumtreeUpstreamError, failed, _local)


# ---- gumtree.com -----------------------------------------------------------------------

def is_challenge(status, text):
    """gumtree.com's firewall answer: HTTP 247, or its script page under another status."""
    head = (text or "")[:600]
    return status == CHALLENGE_STATUS or "window.rbzns=" in head and "winsocks()" in head


def classify_uk(status, text, label, location=None):
    """A 200 passes. The 247 challenge / 403 / 429 -> Blocked; 404, 410 and
    the redirect of a missing ad -> NotFound; 400 -> BadRequest; any other
    redirect or status -> upstream error."""
    if is_challenge(status, text) or status in (401, 403, 429):
        raise GumtreeBlocked(f"HTTP {status} (challenge) for {label}")
    if status == 200:
        return
    if status in (404, 410):
        raise GumtreeNotFound(f"{label} not found" + (": it was removed" if status == 410 else ""))
    if status in (301, 302, 303, 307, 308):
        if "adRemoved" in (location or "") or "/error/404" in (location or ""):
            raise GumtreeNotFound(f"{label} not found")
        raise GumtreeUpstreamError(f"HTTP {status} to {location!r} for {label}")
    if status == 400:
        raise GumtreeBadRequest(f"the site rejected {label}")
    raise GumtreeUpstreamError(f"HTTP {status} for {label}")


def _same_site_move(status, location):
    """The gumtree.com link a list page is redirected to: a category path
    to its full form (301: /laptops/uk -> /for-sale/…/laptops/uk), a page
    past the last one of a filtered keyword search to the list's first page
    (303). None for any other answer, the redirect of a missing ad included."""
    if status not in (301, 302, 303, 307, 308) or not location or "adRemoved" in location or "/error/" in location:
        return None
    if location.startswith("/"):
        return SITES[UK] + location
    return location if location.startswith(SITES[UK] + "/") else None


def _uk_call(method, url, label, headers, body=None, statuses=(), moves=0, read=None):
    """One gumtree.com request -> (status, text). `statuses` are answers the
    caller reads itself (the reveal call's 400 / 401); `moves` is how many
    redirects inside the site are followed (a list page's). `read(text)`
    turns a passed answer into what the caller wants: it runs inside the
    attempt, so a body it refuses is retried like any other failure."""
    def once():
        target = url
        for hop in range(moves + 1):
            sess = _session(UK)
            gateway = _is_gateway(_exits(UK)[_step(UK)])
            if gateway:
                sess.cookies.clear()            # every gateway request leaves from another address
            try:
                if method == "POST":
                    resp = sess.post(target, data=json.dumps(body, separators=(",", ":")).encode("utf-8"), headers=headers,
                                     timeout=GATEWAY_TIMEOUT if gateway else JSON_TIMEOUT, allow_redirects=False)
                else:
                    resp = sess.get(target, headers=headers, timeout=GATEWAY_TIMEOUT if gateway else PAGE_TIMEOUT,
                                    allow_redirects=False)
            except Exception as e:
                raise GumtreeUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")
            finally:
                if not gateway:
                    _drop_session(UK)           # the site counts requests per address: one request a session
            status, text = resp.status_code, resp.text
            moved = _same_site_move(status, resp.headers.get("location")) if hop < moves else None
            if moved is None:
                break
            target = moved
        if status not in statuses:
            classify_uk(status, text, label, resp.headers.get("location"))
            if read is not None:
                text = read(text)
        return status, text
    return _retrying(once, UK)


def uk_url(path, params=None):
    """A gumtree.com link: the path, then the params in order ([[key, value]], a repeated key kept)."""
    query = urlencode([(k, v) for k, v in params or [] if v not in (None, "")], quote_via=quote)
    return SITES[UK] + quote(path, safe="/-_.~") + ("?" + query if query else "")


def fetch_uk_page(path, params=None, label=None, moves=0):
    """One gumtree.com page -> its HTML. A page without its data is a block."""
    label = label or path

    def page(text):
        if "window.clientData" not in text:
            raise GumtreeBlocked(f"{label}: the page came without its data ({len(text)} characters)")
        return text
    return _uk_call("GET", uk_url(path, params), label, UK_PAGE_HEADERS, moves=moves, read=page)[1]


def fetch_uk_ad(ad_id, path=None):
    """An ad page. Unknown or removed ad -> NotFound."""
    return fetch_uk_page(path or f"/p/ad/ad/{ad_id}", label=f"ad {ad_id}")


def fetch_uk_seller(seller_id, page=1):
    """A seller's profile page (their ads 25 a page, the latest 25 reviews)."""
    return fetch_uk_page(f"/profile/account/{seller_id}", [["page", page]] if page > 1 else None,
                         label=f"seller {seller_id}")


def _json(text, label, error=GumtreeBlocked):
    try:
        return json.loads(text)
    except ValueError:
        raise error(f"non-JSON answer for {label}: {(text or '')[:120]!r}")


def fetch_uk_locations(text):
    """The site's place completion: {"locationList": [...]} ([] when it finds none)."""
    label = f"locations {text!r}"
    return _uk_call("GET", uk_url("/ajax/location/prefix", [["input", text]]), label, UK_AJAX_HEADERS,
                    read=lambda answer: _json(answer, label))[1]


def fetch_uk_suggestions(text):
    """The site's keyword completion: {"code": 200, "hits": [...]}."""
    label = f"suggestions {text!r}"
    body = {"completion": text, "experiments": "control", "reqId": str(uuid.uuid4()), "platform": "web", "isChips": False}

    def hits(answer):
        payload = _json(answer, label)
        if not isinstance(payload, dict) or payload.get("code") != 200:
            raise GumtreeUpstreamError(f"{label} answered {str(payload)[:120]!r}")
        return payload
    return _uk_call("POST", SITES[UK] + "/bff-api/search-sug", label, UK_SUGGEST_HEADERS, body=body, read=hits)[1]


def fetch_uk_phone(ad_id, token, referer):
    """The ad page's "Reveal" click, as a signed-out visitor -> the phone
    number, or None where the site asks for a sign-in first (401), has no
    number for the ad (400) or answers nothing."""
    label = f"phone of ad {ad_id}"
    headers = {**UK_REVEAL_HEADERS, "referer": quote(referer or SITES[UK] + "/", safe=":/?&=%#-_.~")}     # a title may hold a "£"
    if token:
        headers["x-gumtree-token"] = token
    status, payload = _uk_call("GET", f"{SITES[UK]}/ajax/motors/reveal/number/{ad_id}", label, headers, statuses=(400, 401),
                               read=lambda text: _json(text, label, GumtreeUpstreamError) if (text or "").strip() else None)
    if status != 200:
        return None
    return payload.get("data") if isinstance(payload, dict) and payload.get("valid") else None


# ---- gumtree.com.au --------------------------------------------------------------------

def _mint_search_token(key, hint):
    """One plain JSON call: the site hands every visitor a `machId` cookie."""
    sess = egress.exit_session(_exits(AU)[0], impersonate=IMPERSONATE)
    try:
        resp = sess.get(AU_WARM_URL, headers=AU_SITE_HEADERS, timeout=JSON_TIMEOUT)
        token = next((c.value for c in sess.cookies.jar if c.name == "machId"), None)
    except Exception as e:
        raise GumtreeUpstreamError(f"the search token call failed: {type(e).__name__}: {e}")
    finally:
        sessions.close_quietly(sess)
    if not token:
        raise GumtreeBlocked(f"the search token call answered HTTP {resp.status_code} without a machId")
    return identity_pool.Identity(token)


# The one search token of the process (module docstring). min_interval: a
# refusal wave on the server's address is not a token gone bad, so the second
# replacement inside it hands the same token back and the caller fails as it would have.
_search_tokens = identity_pool.Pool("gumtree-au", _mint_search_token,
                                    max_age=lambda: config.GUMTREE_AU_TOKEN_MAX_AGE, min_interval=30)


def classify_au(status, text, label):
    """A 200 passes. 404 -> NotFound; 400 -> BadRequest; 401 / 403 / 429 or
    the challenge page -> Blocked; anything else -> upstream error."""
    if status == 200:
        return
    if status == 404:
        raise GumtreeNotFound(f"{label} not found")
    if status == 400:
        raise GumtreeBadRequest(f"the site rejected {label}: {(text or '')[:120]}")
    if status in (401, 403, 429):
        raise GumtreeBlocked(f"HTTP {status} for {label}")
    raise GumtreeUpstreamError(f"HTTP {status} for {label}")


def _au_call(url, label, headers, with_token=False, statuses=(), read=None):
    """One gumtree.com.au JSON call -> (status, decoded JSON or None).
    `read(payload)` checks the decoded answer inside the attempt, so a body
    it refuses is retried like any other failure."""
    def once():
        sess = _session(AU)
        token = _search_tokens.get() if with_token else None
        if token is not None:
            sess.cookies.set("machId", token.value, "www.gumtree.com.au")
        try:
            resp = sess.get(url, headers=headers, timeout=JSON_TIMEOUT)
        except Exception as e:
            raise GumtreeUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")
        status, text = resp.status_code, resp.text
        if status in statuses:
            return status, None
        if token is not None and status in (400, 403):
            _search_tokens.get(replace=token)       # refused: one new token for every thread
            raise GumtreeBlocked(f"HTTP {status} for {label} (the search token was refused)")
        classify_au(status, text, label)
        payload = _json(text, label)
        return status, read(payload) if read is not None else payload
    return _retrying(once, AU)


def fetch_au_search(params):
    """One /ws/search.json answer for the params queries built ([[key, value]])."""
    url = f"{SITES[AU]}/ws/search.json?" + urlencode([(k, v) for k, v in params if v not in (None, "")], quote_via=quote)

    def results(payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict) or "results" not in payload["data"]:
            raise GumtreeUpstreamError(f"search answered no results block: {str(payload)[:120]!r}")
        return payload
    return _au_call(url, "search", AU_SITE_HEADERS, with_token=True, read=results)[1]


def fetch_au_ad(ad_id):
    """An ad as today's page reads it. Unknown ad -> NotFound."""
    label = f"ad {ad_id}"

    def ad(payload):
        if not isinstance(payload, dict) or not payload.get("id"):
            raise GumtreeUpstreamError(f"{label} answered {str(payload)[:120]!r}")
        return payload
    return _au_call(f"{AU_API}/vip/v2/init-data/{ad_id}", label, AU_API_HEADERS, read=ad)[1]


def fetch_au_ad_extras(ad_id):
    """The same ad as the older page read it (seller profile, dealer record,
    attributes, similar ads); None when that call has nothing (HTTP 503)."""
    status, payload = _au_call(f"{SITES[AU]}/ws/vip.json?adId={ad_id}", f"ad {ad_id} (older call)", AU_SITE_HEADERS,
                               statuses=(503,))
    return payload if status == 200 and isinstance(payload, dict) and isinstance(payload.get("data"), dict) else None


def fetch_au_seller(seller_id):
    """A seller's profile. Unknown seller -> NotFound."""
    label = f"seller {seller_id}"
    _, payload = _au_call(f"{AU_API}/user-profile-service/{seller_id}", label, AU_API_HEADERS)
    if not isinstance(payload, dict) or not payload.get("userId"):
        raise GumtreeNotFound(f"{label} not found")
    return payload


def fetch_au_seller_ads(seller_id, page, size):
    """One page of a seller's ads (page is 1-based here, 0-based upstream)."""
    url = f"{AU_API}/user-profile-service/{seller_id}/listings?page={max(page - 1, 0)}&size={size}"
    _, payload = _au_call(url, f"ads of seller {seller_id}", AU_API_HEADERS)
    return payload if isinstance(payload, dict) else {}


def fetch_au_seller_reviews(seller_id, page, size):
    """One page of the ratings a seller received (page is 1-based here)."""
    url = f"{AU_API}/user-profile-service/{seller_id}/rating-details?page={max(page - 1, 0)}&size={size}"
    _, payload = _au_call(url, f"reviews of seller {seller_id}", AU_API_HEADERS)
    return payload if isinstance(payload, dict) else {}


def fetch_au_categories():
    """The whole category tree (a list of top categories with their children)."""

    def tree(payload):
        if not isinstance(payload, list) or not payload:
            raise GumtreeUpstreamError(f"categories answered {str(payload)[:120]!r}")
        return payload
    return _au_call(f"{AU_API}/category/all-menus", "categories", AU_API_HEADERS, read=tree)[1]


def fetch_au_suggestions(text):
    url = f"{SITES[AU]}/j-auto-suggest.json?" + urlencode({"query": text}, quote_via=quote)
    _, payload = _au_call(url, f"suggestions {text!r}", AU_SITE_HEADERS)
    return payload if isinstance(payload, dict) else {}


def fetch_au_locations(text):
    """The site's place completion: {"_<place id>": "<name>, <state>"}; {} when it finds none."""
    url = f"{SITES[AU]}/j-suggest-location.json?" + urlencode({"query": text}, quote_via=quote)
    _, payload = _au_call(url, f"locations {text!r}", AU_SITE_HEADERS)
    return payload if isinstance(payload, dict) else {}


def reset():
    """Tests: no session, no search token."""
    _drop_session()
    _search_tokens.reset()

