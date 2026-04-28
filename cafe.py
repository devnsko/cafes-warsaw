import requests
import json

# 1. Define your Overpass query
#    - amenity=cafe
#    - within 10 000 m of Warsaw center (52.2297, 21.0122)
#    - return name, website tags, and coords

# Computer Services at Wroclaw (radius-based, 10 km around city centre)
OVERPASS_QUERY = """
[out:json][timeout:25];
(
    node["amenity"="computer"](around:10000,51.1079,17.0385);
    way["amenity"="computer"](around:10000,51.1079,17.0385);
    relation["amenity"="computer"](around:10000,51.1079,17.0385);

    node["shop"="computer"](around:10000,51.1079,17.0385);
    way["shop"="computer"](around:10000,51.1079,17.0385);
    relation["shop"="computer"](around:10000,51.1079,17.0385);

    node["service"="computer"](around:10000,51.1079,17.0385);
    way["service"="computer"](around:10000,51.1079,17.0385);
    relation["service"="computer"](around:10000,51.1079,17.0385);
);
out center tags geom;
"""

def fetch_dots(query=OVERPASS_QUERY):
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://lz4.overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
    ]
    headers = {
        "User-Agent": "cafes-warsaw-script/1.0",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"
    }

    last_exc = None
    for url in endpoints:
        try:
            response = requests.post(url, data={"data": query}, headers=headers, timeout=30)
            if response.status_code == 406:
                print(f"Endpoint {url} returned 406 Not Acceptable, trying next...")
                continue
            response.raise_for_status()
            data = response.json().get("elements", [])
            print(f"Fetched {len(data)} elements from {url}")
            return data
        except Exception as e:
            print(f"Error querying {url}: {e}")
            last_exc = e
            continue

    raise RuntimeError(f"All Overpass endpoints failed. Last error: {last_exc}")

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
    query_name = "computer_services"

    dots = fetch_dots()
    dots_no_site = filter_no_website(dots)
    dots_no_site.sort(key=lambda dot: dot["check_date"] or "", reverse=True)
    json_name = query_name.replace(" ", "_") + "_data.json"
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
