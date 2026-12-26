# 🚀 Gumtree Scraper

Gumtree Scraper is a **free and open-source** scraper that gets you **unlimited** detailed Gumtree data for free.

## ✨ What Can I Get?

- 🛒 **3.6M+ live ads from Gumtree UK & Australia** — title, price, photos, description, location, posted date, the seller and every attribute
- 🚗 **285K+ cars, vans & bikes for sale** — make, model, year, mileage, bhp, 0-62, top speed, vehicle check, dealer phone & website
- 🏠 **225K+ property ads & 64K+ jobs** — rent, bedrooms, property type, letting agency & its website; salary, hours, contract & recruiter
- ⭐ **The seller behind every one of those ads** — rating with its 1-5 breakdown, reviews, feedback tags, ad counts, member since & dealer licence

## 🚗 Example: A Full Gumtree Ad

```json
{
  "id": 1424060566,
  "title": "2008 Porsche 911 GT2 Coupe Petrol Manual",
  "link": "https://www.gumtree.com/p/porsche/2008-porsche-911-gt2-coupe-petrol-manual/1424060566",
  "description": "2008 .GT2. Rare low mileage only 3k miles . black with black leather and alcantara seats. .ceramic brakes…",
  "price": { "amount": 200000, "currency": "GBP", "text": "£200,000.00" },
  "category": { "id": 10331, "name": "Porsche", "slug": "porsche" },
  "location": { "name": "Maidenhead", "area": "Berkshire", "country": "GB", "latitude": 51.5082, "longitude": -0.747623 },
  "posted_at": "2022-01-20T16:25:28Z",
  "contact_name": "Marlow Cars",
  "website": "http://www.marlowcars.co.uk",
  "phone": "01628822259",
  "is_phone_revealed": true,
  "seller": { "id": "2acf1e7ddb09e6975d54ae080af9ea58", "name": "Marlow Cars", "type": "trade", "is_business": true, "member_for": "9+ years" },
  "attributes": [
    { "key": "vehicle_mileage", "name": "Mileage", "value": "3000", "unit": "miles" },
    { "key": "vehicle_engine_power", "name": "Engine Power", "value": "611.5", "unit": "bhp" },
    { "key": "vehicle_acceleration_0_62", "name": "Acceleration (0-62mph)", "value": "3.5", "unit": "seconds" },
    { "key": "vehicle_top_speed", "name": "Top Speed", "value": "205", "unit": "mph" },
    { "key": "vehicle_derivative", "name": "Derivative", "value": "GT2 RS", "unit": null }
  ],
  "vehicle_check": { "is_checked": true, "is_not_written_off": true, "is_not_imported": true, "has_original_colour": true },
  "favourite_count": 3
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free Gumtree Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/gumtree-scraper
cd gumtree-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

Gumtree works from your own connection, UK and Australia alike. No browser, no proxy.

Searching nonstop? Gumtree UK pauses an address for about 10 minutes after 5 searches. Set `GUMTREE_PROXY=http://user:pass@host:port` to a rotating datacenter proxy and keep going: every request then leaves from a new address.

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/ads/details?ad=1424060566"
```

```json
{
  "country": "uk",
  "id": 1424060566,
  "title": "2008 Porsche 911 GT2 Coupe Petrol Manual",
  "link": "https://www.gumtree.com/p/porsche/2008-porsche-911-gt2-coupe-petrol-manual/1424060566",
  "price": { "amount": 200000, "currency": "GBP", "text": "£200,000.00" },
  "category": { "id": 10331, "name": "Porsche", "slug": "porsche" },
  "location": { "name": "Maidenhead", "area": "Berkshire", "country": "GB", "address": "Maidenhead, Berkshire" },
  "image_count": 1,
  "posted_at": "2022-01-20T16:25:28Z",
  "contact_name": "Marlow Cars",
  "website": "http://www.marlowcars.co.uk",
  "phone": "0162882XXXX",
  "is_phone_revealed": false,
  "seller": { "name": "Marlow Cars", "type": "trade", "is_business": true, "member_for": "9+ years" },
  "attribute_groups": [
    { "name": "Performance", "attributes": [
      { "key": "vehicle_engine_power", "name": "Engine Power", "value": "611.5", "unit": "bhp" },
      { "key": "vehicle_top_speed", "name": "Top Speed", "value": "205", "unit": "mph" }
    ] }
  ],
  "status": "live"
}
```

All 10 endpoints are now live at `http://localhost:8000`. Add `include_phone=true` to get the dealer's full number.

## 📚 Endpoints

10 endpoints cover everything you need, on Gumtree UK and Gumtree Australia (`country=au`).

| Endpoint | Path | Returns |
|---|---|---|
| Ad Details | `/ads/details` | The whole ad in one call: price, photos, attributes, seller, phone (website contacts: hosted API only) |
| Search Suggestions | `/search/suggestions` | Gumtree's own keyword suggestions, with their categories |
| Search Ads | `/ads/search` | 3.6M+ ads by keyword, category, place, price and car filters |
| Similar Ads | `/ads/similar` | The ads Gumtree shows next to an ad |
| Seller Details | `/sellers/details` | Rating, feedback tags, ad counts, dealer licence and website (website contacts: hosted API only) |
| Seller Ads / Reviews | `/sellers/ads`, `/sellers/reviews` | Every live ad of a seller, and the reviews they got |
| Categories / Category Filters | `/categories/list`, `/categories/filters` | Every category with live ad counts, and every filter value |
| Search Locations | `/locations/search` | Place ids and coordinates by name or postcode |

## 🔍 Exploring Parameters

The same API is hosted on Omkar Cloud, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Try the endpoints in the playground](https://www.omkar.cloud/tools/gumtree-scraper/playground?utm_source=github&utm_medium=readme&utm_campaign=gumtree-scraper&utm_content=exploring-parameters). Every parameter is pre-filled, so you see real data in one click. No sign-up needed.
2. [Sign up free](https://www.omkar.cloud/auth/sign-up?redirect=/tools/gumtree-scraper/playground&utm_source=github&utm_medium=readme&utm_campaign=gumtree-scraper&utm_content=exploring-parameters-sign-up) for 1,000 calls every month, no credit card.
3. Open the **Code** tab, copy the code, replace `https://gumtree-scraper.omkar.cloud` with `http://localhost:8000` and drop the `API-Key` header. It now runs against your local API.

```python
import requests

# copied from the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/ads/details",
    params={"ad": "1424060566"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about Gumtree Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/gumtree-scraper-github-whatsapp)

[![Ask Us by Email about Gumtree Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20Gumtree%20Scraper%20API&body=I%20need%20help%20using%20the%20Gumtree%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/gumtree-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/gumtree-scraper)
