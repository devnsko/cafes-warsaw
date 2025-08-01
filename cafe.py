import requests
import json

# 1. Define your Overpass query
#    - amenity=cafe
#    - within 10 000 m of Warsaw center (52.2297, 21.0122)
#    - return name, website tags, and coords
OVERPASS_QUERY = """
[out:json][timeout:25];
node
  ["amenity"="cafe"]
  (around:10000,52.2297,21.0122);
out tags geom;
"""

def fetch_cafes():
    url = "https://overpass-api.de/api/interpreter"
    response = requests.post(url, data={"data": OVERPASS_QUERY})
    response.raise_for_status()
    data = response.json().get("elements", [])
    print(data)
    return data

def fetch_wikidata_website(qid: str) -> str | None:
    """
    Given a Wikidata Q-ID (e.g. "Q675808"), returns the first P856 value (website URL),
    or None if no P856 claim exists.
    """
    url = f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
    resp = requests.get(url)
    resp.raise_for_status()
    entity = resp.json()["entities"].get(qid, {})
    claims = entity.get("claims", {})
    if "P856" in claims:
        # take the first site URL
        return claims["P856"][0]["mainsnak"]["datavalue"]["value"]
    return None

def filter_no_website(cafes):
    no_site = []
    for i, cafe in enumerate(cafes):
        tags = cafe.get("tags", {})

        # 1) If the node already has a website tag, skip it immediately.
        website = tags.get("website") or tags.get("contact:website") or tags.get("brand:website")
        if website:
            print(f"{i}: {tags.get('name', 'Unnamed café')} has own website: {website}")
            continue

        # 2) See if there's a Wikidata Q-ID to look up
        qid = tags.get("brand:wikidata") or tags.get("wikidata")
        if qid:
            # Only fetch if we have a valid Q-ID
            website = fetch_wikidata_website(qid)
            if website:
                # If Wikidata has an official site (P856), skip this café
                print(f"{i}: {tags.get('name', 'Unnamed café')} has own website in wikidata: {website}")
                continue

        # 3) No website in tags and none found via Wikidata → include it
        no_site.append({
            "name": tags.get("name", "Unnamed café"),
            "lat": cafe["lat"],
            "lon": cafe["lon"],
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
    cafes = fetch_cafes()
    cafe_no_site = filter_no_website(cafes)
    cafe_no_site.sort(key=lambda cafe: cafe["check_date"] or "", reverse=True)
    with open("target.json", "w") as f:
        json.dump(cafe_no_site, f, indent=4)


    print(f"Found {len(cafe_no_site)} cafés without a website:\n")
    for cafe in cafe_no_site:
        print(f"{cafe['name']} — ({cafe['lat']:.5f}, {cafe['lon']:.5f})")

if __name__ == "__main__":
    main()
