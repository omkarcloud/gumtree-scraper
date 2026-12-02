"""Configuration for the Gumtree Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT            port the API listens on (default 8000)
    GUMTREE_PROXY   proxy URL for every request, e.g. http://user:pass@host:port
                    (default: none, requests go out from your own connection)

It works on your own connection. Gumtree UK pauses an address for about 10 minutes
after 5 searches, so for steady searching set GUMTREE_PROXY to a rotating datacenter
proxy (http://user:pass@host:port): every request opens a new connection, and a
rotating proxy gives each one a new address. Gumtree Australia needs no proxy.
    CACHE           0 fetches anew on every call (default 1: an answer is kept in memory for
                    a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

GUMTREE_PROXY = os.environ.get("GUMTREE_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
GUMTREE_AU_DEALER_PHONE = False
GUMTREE_AU_EXIT = GUMTREE_PROXY      # the service's 'direct' exit: in a direct run, your proxy, or direct
GUMTREE_AU_FALLBACK_EXITS = ()
GUMTREE_AU_TOKEN_MAX_AGE = 86400
GUMTREE_EXIT = GUMTREE_PROXY      # the exit every session leaves through: your proxy, or direct
GUMTREE_FALLBACK_EXITS = ()
GUMTREE_HIDDEN_LOCATION = False
MAX_RETRIES = 3
RETRY_BACKOFF = 2
def gateway_exit(exit=None):
    return None

