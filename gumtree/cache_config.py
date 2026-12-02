"""Cache TTL per /gumtree/* surface (cache.py, keyed on the validated
params). Gumtree is a live classifieds board on both sites: the newest ads
of a busy search are minutes old, and an ad can be sold or taken down at
any moment.
"""
from datetime import timedelta

# ads/search and sellers/ads: new ads land every minute, and "newest" is
# the sort buyers watch
SEARCH_CACHE = timedelta(minutes=10)
# ads/details and ads/similar (one upstream page serves both): an ad's
# price and whether it is still live change without notice
AD_CACHE = timedelta(minutes=30)
# an ad's phone number, once the site's own Reveal gave it: a seller keeps
# the number for the life of the ad
PHONE_CACHE = timedelta(hours=6)
# sellers/details and sellers/reviews: "last active" moves through the day,
# a rating arrives after a sale
SELLER_CACHE = timedelta(hours=6)
# search/suggestions: the completion follows what people type, slowly
SUGGESTIONS_CACHE = timedelta(hours=24)
# locations/search and a place name resolved for a search: places do not move
LOCATIONS_CACHE = timedelta(days=30)
# categories/list: gumtree.com's answer carries live ad counts, which drift
# by the hour; the tree itself changes a few times a year
CATEGORIES_CACHE = timedelta(hours=6)
# categories/filters and the filter list a search is checked against: a
# category gains a make or a model now and then; the counts drift
FILTERS_CACHE = timedelta(hours=12)

# gumtree.com.au's category tree (625 categories), kept parsed in the
# process for this long: one fetch per process a day
TREE_SECONDS = 24 * 3600
