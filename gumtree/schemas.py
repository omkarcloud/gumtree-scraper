"""Marshmallow request schemas for every /gumtree/* route.

Two sites behind every route: gumtree.com (`country=uk`, the default) and
gumtree.com.au (`country=au`). A link names its own site, as do an
Australian category id, place id and seller id, so `country` is only needed
next to a bare ad id, keywords or a category name.

ONE param per input (never a sibling `url` / `id` pair):

    ad        an ad id (1805600373) OR an ad link of either site
    seller    a seller id (the ad's seller.id) OR a profile link
    query     keywords OR a whole search link of either site, whose filters
              then apply (a param given next to it wins over the link's)
    category  gumtree.com: a slug (laptops) or a category link;
              gumtree.com.au: an id (18553), a name (Laptops) or a link
    location  a place name or postcode; gumtree.com.au also a place id
    filters   key:value pairs over the keys of /gumtree/categories/filters

A search page holds what the site's own page holds: 25 ads on gumtree.com
(plus its promoted rows), 24, 48 or 96 on gumtree.com.au. Both sites serve
a search 50 pages deep.
"""
from marshmallow import pre_load

from gumtree import queries, refs
from schema_fields import (BaseSchema, ChoiceField, Flag, PageField, PositiveInt, QueryField, RefField, StrippedString)
from scraper_utils.schema import max_length

MAX_PRICE = 100_000_000
MAX_SELLER_PAGE = 400           # a seller's ads: gumtree.com 25 a page, gumtree.com.au down to 1 a page
MAX_REVIEWS_PAGE = 2000
MAX_AU_SELLER_ADS = 48          # 48 answered all 45 ads of one seller; larger sizes answered no more (2026-11-28)
MAX_AU_REVIEWS = 100            # 100 answered all 92 ratings of one seller (2026-12-02)
MAX_VALUE_LENGTH = 60


class _Schema(BaseSchema):
    @pre_load
    def empty_is_absent(self, data, **kwargs):
        """An optional param sent empty (`category=`, `page=`: a form that
        sends every field) is the absent param; a required one sent empty
        is still refused."""
        required = {field.data_key or name for name, field in self.fields.items() if field.required}
        return {key: value for key, value in data.items()
                if key in required or not (isinstance(value, str) and not value.strip())}


class AdRefField(RefField):
    resolver = staticmethod(refs.resolve_ad)


class SellerRefField(RefField):
    resolver = staticmethod(refs.resolve_seller)


class CategoryRefField(RefField):
    resolver = staticmethod(refs.resolve_category)


class LocationRefField(RefField):
    resolver = staticmethod(refs.resolve_location)


class FiltersRefField(RefField):
    resolver = staticmethod(refs.resolve_filters)


class SearchQueryField(RefField):
    """Keywords -> {"text": ...}; a search link of either site -> {"link": {...}}."""
    resolver = staticmethod(refs.resolve_query)


def _country_field():
    return ChoiceField(dict(refs.COUNTRIES),
                       metadata={"description": "uk (gumtree.com, the default) or au (gumtree.com.au); a link names its own site"})


def _page_field(max_page=queries.MAX_PAGE, description="page number, from 1 (both sites serve 50 pages of a search)"):
    return PageField(max_page=max_page, metadata={"description": description})


def _value_field(description):
    return StrippedString(required=False, load_default=None, validate=max_length(MAX_VALUE_LENGTH),
                          metadata={"description": description})


def _filters_field(description):
    return FiltersRefField(required=False, load_default=None, metadata={"description": description})


# ---- ads -----------------------------------------------------------------------------

class AdsSearchSchema(_Schema):
    query = SearchQueryField(required=False, load_default=None,
                             metadata={"description": "keywords (laptop), or a gumtree.com / gumtree.com.au search link "
                                                      "whose filters then apply"})
    country = _country_field()
    category = CategoryRefField(required=False, load_default=None,
                                metadata={"description": "uk: a category slug (laptops, cars) or link; au: a category id "
                                                         "(18553), name (Laptops) or link; /gumtree/categories/list has them"})
    location = LocationRefField(required=False, load_default=None,
                                metadata={"description": "a place name or postcode (Manchester, M1 1AE, Sydney); au also a "
                                                         "place id of /gumtree/locations/search (3003435)"})
    radius = PositiveInt(max_value=1000,
                         metadata={"description": "around the location. uk: miles, one of 1, 3, 5, 10, 15, 30, 50, 75, 100, "
                                                  "1000; au: km, up to 500"})
    price_min = PositiveInt(max_value=MAX_PRICE, metadata={"description": "lowest price, in pounds (uk) or dollars (au)"})
    price_max = PositiveInt(max_value=MAX_PRICE, metadata={"description": "highest price, in pounds (uk) or dollars (au)"})
    seller_type = ChoiceField(list(refs.SELLER_TYPES),
                              metadata={"description": "private or trade (default: both); au: the car categories only"})
    ad_type = ChoiceField(list(refs.AD_TYPES), metadata={"description": "au only: offer or wanted (default: both)"})
    sort = ChoiceField(list(refs.SORT_NAMES),
                       metadata={"description": "relevance (default), newest, price_asc, price_desc; uk also nearest; "
                                                "au cars also mileage_asc, mileage_desc, year_asc, year_desc"})
    urgent_only = Flag(metadata={"description": "true: only ads marked urgent"})
    with_photos = Flag(metadata={"description": "uk only. true: only ads with a picture"})
    make = _value_field("vehicles: the make, as /gumtree/categories/filters lists it (ford, toyota)")
    model = _value_field("vehicles: the model, with `make` (focus; au: toyota_corolla or Corolla)")
    fuel_type = _value_field("vehicles: the fuel (uk: petrol, diesel, hybrid_electric, electric; au: diesel, hybrid, unleaded)")
    transmission = _value_field("vehicles: the gearbox (uk: manual, automatic, semi_auto; au: Automatic, Manual)")
    body_type = _value_field("vehicles: the body (uk: estate, hatchback, saloon; au: SUV, Sedan, Ute)")
    colour = _value_field("vehicles: the colour (red, white)")
    condition = _value_field("the item's condition (uk: new, as_good_as_new, good, fair; au: new, used)")
    year_min = PositiveInt(max_value=2100, metadata={"description": "vehicles: built in this year or later"})
    year_max = PositiveInt(max_value=2100, metadata={"description": "vehicles: built in this year or earlier"})
    mileage_min = PositiveInt(max_value=10_000_000, metadata={"description": "vehicles: at least this many miles (uk) or km (au)"})
    mileage_max = PositiveInt(max_value=10_000_000, metadata={"description": "vehicles: at most this many miles (uk) or km (au)"})
    filters = _filters_field("the category's other filters as key:value, comma-separated (property_type:flat|house,"
                             "property_number_beds:2-3); /gumtree/categories/filters lists them")
    page = _page_field()
    limit = PositiveInt(max_value=refs.AU_PAGE_SIZES[-1],
                        metadata={"description": "au only: ads per page, 24 (default), 48 or 96. A uk page holds the site's 25"})


class AdsDetailsSchema(_Schema):
    ad = AdRefField(metadata={"description": "ad id (1805600373) or an ad link of gumtree.com or gumtree.com.au"})
    country = _country_field()
    include_phone = Flag(metadata={"description": "uk only. true: the whole phone number where the site's own Reveal "
                                                          "gives it without a sign-in (vehicles, services, commercial "
                                                          "property); else the masked number the page shows"})


class AdsSimilarSchema(_Schema):
    ad = AdRefField(metadata={"description": "ad id (1805600373) or an ad link of gumtree.com or gumtree.com.au"})
    country = _country_field()
    limit = PositiveInt(max_value=10, metadata={"description": "ads to return, up to the 10 the site's ad page carries"})


# ---- sellers -------------------------------------------------------------------------

def _seller_field():
    return SellerRefField(metadata={"description": "seller id (the ad's seller.id: 32 letters and digits on gumtree.com, a "
                                                   "number on gumtree.com.au) or a profile link"})


class SellersDetailsSchema(_Schema):
    seller = _seller_field()
    country = _country_field()


class SellersAdsSchema(_Schema):
    seller = _seller_field()
    country = _country_field()
    page = _page_field(MAX_SELLER_PAGE, "page number, from 1")
    limit = PositiveInt(max_value=MAX_AU_SELLER_ADS,
                        metadata={"description": "au only: ads per page, up to 48 (default 24). A uk page holds the site's 25"})


class SellersReviewsSchema(_Schema):
    seller = _seller_field()
    country = _country_field()
    page = _page_field(MAX_REVIEWS_PAGE, "page number, from 1 (gumtree.com shows the latest 25 reviews, all on page 1)")
    limit = PositiveInt(max_value=MAX_AU_REVIEWS,
                        metadata={"description": "au only: reviews per page, up to 100 (default 20)"})


# ---- suggestions, locations, categories ------------------------------------------------

class SearchSuggestionsSchema(_Schema):
    query = QueryField(max_length=100, metadata={"description": "the start of a search term"})
    country = _country_field()


class LocationsSearchSchema(_Schema):
    query = QueryField(max_length=80, metadata={"description": "the start of a place name or a postcode (two letters or more)"})
    country = _country_field()


class CategoriesListSchema(_Schema):
    category = CategoryRefField(required=False, load_default=None,
                                metadata={"description": "a category whose sub-categories to list (default: the top level; "
                                                         "au: the whole tree)"})
    country = _country_field()


class CategoriesFiltersSchema(_Schema):
    category = CategoryRefField(metadata={"description": "uk: a category slug (cars) or link; au: a category id (18320), "
                                                         "name or link"})
    country = _country_field()
    make = _value_field("vehicles: a make already chosen, to list its models (ford, toyota)")
    filters = _filters_field("filters already chosen, to open the ones that depend on them (vehicle_make:ford lists its models)")
