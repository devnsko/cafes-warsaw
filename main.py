import requests
import json
import time

# --- OSM tag presets ---
PLACE_PRESETS = {
    "computer shop":   [("shop", "computer")],
    "cafe":            [("amenity", "cafe")],
    "restaurant":      [("amenity", "restaurant")],
    "pharmacy":        [("amenity", "pharmacy")],
    "bookstore":       [("shop", "books")],
    "supermarket":     [("shop", "supermarket")],
    "bicycle shop":    [("shop", "bicycle")],
    "bank":            [("amenity", "bank")],
    "hotel":           [("tourism", "hotel")],
    "gym":             [("leisure", "fitness_centre")],
}

def geocode_city(city_name: str) -> tuple[float, float]:
    """Convert a city name to (lat, lon) using Nominatim."""
    url = "https://nominatim.openstreetmap.org/search"
    resp = requests.get(url, params={
        "q": city_name,
        "format": "json",
        "limit": 1,
    }, headers={"User-Agent": "osm-scraper/1.0"})
    resp.raise_for_status()
    results = resp.json()
    if not results:
        raise ValueError(f"City not found: {city_name!r}")
    lat = float(results[0]["lat"])
    lon = float(results[0]["lon"])
    print(f"Geocoded {city_name!r} → ({lat:.4f}, {lon:.4f})")
    return lat, lon

def build_query(lat: float, lon: float, tag_pairs: list, radius_m: int = 10000) -> str:
    """Build an Overpass QL query from coordinates and OSM key=value pairs."""
    lines = []
    for key, value in tag_pairs:
        for osm_type in ("node", "way", "relation"):
            lines.append(f'  {osm_type}["{key}"="{value}"](around:{radius_m},{lat},{lon});')
    inner = "\n".join(lines)
    return f'[out:json][timeout:25];\n(\n{inner}\n);\nout center tags geom;'

def fetch_dots(query: str) -> list:
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://lz4.overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
    ]
    last_exc = None
    for url in endpoints:
        try:
            resp = requests.get(url, params={"data": query},
                                headers={"User-Agent": "osm-scraper/1.0"}, timeout=30)
            if resp.status_code == 429:
                print(f"{url} → rate limited, waiting 10s...")
                time.sleep(10)
                continue
            if resp.status_code == 406:
                last_exc = RuntimeError(f"406 from {url}: {resp.text[:200]}")
                continue
            resp.raise_for_status()
            data = resp.json().get("elements", [])
            print(f"Fetched {len(data)} elements from {url}")
            return data
        except Exception as e:
            print(f"Error querying {url}: {e}")
            last_exc = e
    raise RuntimeError(f"All endpoints failed. Last: {last_exc}")

def pick_place_type() -> tuple[str, list]:
    """Interactive menu to pick a place type."""
    presets = list(PLACE_PRESETS.keys())
    print("\nAvailable place types:")
    for i, name in enumerate(presets, 1):
        print(f"  {i}. {name}")
    print(f"  {len(presets)+1}. Custom (enter your own OSM key=value)")

    choice = input("\nChoose a number: ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(presets):
        name = presets[int(choice) - 1]
        return name, PLACE_PRESETS[name]
    else:
        # custom fallback
        raw = input("Enter OSM tag as key=value (e.g. amenity=bar): ").strip()
        key, value = raw.split("=", 1)
        return raw, [(key.strip(), value.strip())]


def fetch_wikidata_website(qid: str) -> str | None:
    """
    Given a Wikidata Q-ID (e.g. "Q675808"), returns the first P856 value (website URL),
    or None if no P856 claim exists.
    """
    url = f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
    try:
        resp = requests.get(url)
        resp.raise_for_status()
        entity = resp.json()["entities"].get(qid, {})
        claims = entity.get("claims", {})
        if "P856" in claims:
            # take the first site URL
            return claims["P856"][0]["mainsnak"]["datavalue"]["value"]
    except Exception as e:
        print(f"Error fetching Wikidata for {qid}: {e}")
    return None

def filter_no_website(dots):
    no_site = []
    for i, dot in enumerate(dots):
        tags = dot.get("tags", {})

        # 1) If the node already has a website tag, skip it immediately.
        website = tags.get("website") or tags.get("contact:website") or tags.get("brand:website")
        if website:
            print(f"{i}: {tags.get('name', 'xX Unnamed Xx')} has own website: {website}")
            continue

        # 2) See if there's a Wikidata Q-ID to look up
        qid = tags.get("brand:wikidata") or tags.get("wikidata")
        if qid:
            # Only fetch if we have a valid Q-ID
            website = fetch_wikidata_website(qid)
            if website:
                # If Wikidata has an official site (P856), skip this café
                print(f"{i}: {tags.get('name', 'xX Unnamed Xx')} has own website in wikidata: {website}")
                continue

        # 3) No website in tags and none found via Wikidata → include it
        lat = dot.get("lat") or dot.get("center", {}).get("lat")
        lon = dot.get("lon") or dot.get("center", {}).get("lon")
        
        no_site.append({
            "name": tags.get("name", "Unnamed"),
            "lat": lat,
            "lon": lon,
            "check_date": tags.get("check_date", None),
            "contacts": {
                "email": tags.get("email", None) or tags.get("contact:email", None),
                "facebook": tags.get("facebook", None) or tags.get("contact:facebook", None),
                "instagram": tags.get("instagram", None) or tags.get("contact:instagram", None),
                "phone": tags.get("phone", None) or tags.get("contact:phone", None) or tags.get("contact:mobile", None)
            }
        })

    return no_site

def main():
    city = input("Enter city name: ").strip()
    lat, lon = geocode_city(city)

    place_name, tag_pairs = pick_place_type()

    radius = input("Search radius in meters (default 10000): ").strip()
    radius = int(radius) if radius.isdigit() else 10000

    query = build_query(lat, lon, tag_pairs, radius)
    dots = fetch_dots(query)

    print(f"\nGot {len(dots)} raw results for {place_name!r} in {city!r}.")

    dots_no_site = filter_no_website(dots)
    dots_no_site.sort(key=lambda dot: dot["check_date"] or "", reverse=True)
    json_name = place_name.replace(" ", "_") + "_data.json"
    with open(json_name, "w") as f:
        json.dump(dots_no_site, f, indent=4)


    print(f"Found {len(dots_no_site)} dots without a website:\n")
    for dot in dots_no_site:
        lat = dot.get("lat")
        lon = dot.get("lon")
        coord_str = f"({lat:.5f}, {lon:.5f})" if lat and lon else "(no coords)"
        print(f"{dot['name']} — {coord_str}")

if __name__ == "__main__":
    main()