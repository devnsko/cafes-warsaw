import argparse
import json
import logging
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# OSM tag presets
# ---------------------------------------------------------------------------
PLACE_PRESETS: dict[str, list[tuple[str, str]]] = {
    "computer shop":  [("shop", "computer")],
    "cafe":           [("amenity", "cafe")],
    "restaurant":     [("amenity", "restaurant")],
    "pharmacy":       [("amenity", "pharmacy")],
    "bookstore":      [("shop", "books")],
    "supermarket":    [("shop", "supermarket")],
    "bicycle shop":   [("shop", "bicycle")],
    "bank":           [("amenity", "bank")],
    "hotel":          [("tourism", "hotel")],
    "gym":            [("leisure", "fitness_centre")],
    "bar":            [("amenity", "bar")],
    "hairdresser":    [("shop", "hairdresser")],
    "car repair":     [("shop", "car_repair")],
    "clothing":       [("shop", "clothes")],
    "electronics":    [("shop", "electronics")],
}

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class DigitalPresence:
    website:      str | None = None
    facebook:     str | None = None
    instagram:    str | None = None
    twitter:      str | None = None
    youtube:      str | None = None
    linkedin:     str | None = None
    tiktok:       str | None = None
    tripadvisor:  str | None = None
    yelp:         str | None = None
    google_plus:  str | None = None   # legacy, still in OSM data

    @property
    def score(self) -> int:
        """Count of known digital platforms (0 = fully offline)."""
        return sum(1 for v in asdict(self).values() if v)

    @property
    def platforms(self) -> list[str]:
        return [k for k, v in asdict(self).items() if v]


@dataclass
class Address:
    street:   str | None = None
    number:   str | None = None
    postcode: str | None = None
    city:     str | None = None
    country:  str | None = None

    def __str__(self) -> str:
        parts = filter(None, [
            f"{self.street} {self.number}".strip() or None,
            self.postcode,
            self.city,
            self.country,
        ])
        return ", ".join(parts)


@dataclass
class Place:
    # Identity
    osm_id:   int
    osm_type: str          # node / way / relation
    name:     str

    # Location
    lat: float | None
    lon: float | None
    address: Address = field(default_factory=Address)

    # Digital presence
    digital: DigitalPresence = field(default_factory=DigitalPresence)

    # Contact (non-web)
    phone:  str | None = None
    email:  str | None = None
    mobile: str | None = None

    # Operational
    opening_hours: str | None = None
    operator:      str | None = None
    brand:         str | None = None
    description:   str | None = None
    cuisine:       str | None = None   # relevant for restaurants/cafes

    # OSM meta
    check_date:   str | None = None
    wikidata:     str | None = None
    osm_tags_raw: dict = field(default_factory=dict)   # full tag dump for future use

    def to_dict(self) -> dict:
        d = asdict(self)
        d["digital_score"] = self.digital.score
        d["digital_platforms"] = self.digital.platforms
        d["address_str"] = str(self.address)
        return d

# ---------------------------------------------------------------------------
# Geocoding
# ---------------------------------------------------------------------------
def geocode_city(city_name: str) -> tuple[float, float]:
    resp = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": city_name, "format": "json", "limit": 1},
        headers={"User-Agent": "osm-presence-scanner/1.0"},
        timeout=10,
    )
    resp.raise_for_status()
    results = resp.json()
    if not results:
        raise ValueError(f"City not found: {city_name!r}")
    lat, lon = float(results[0]["lat"]), float(results[0]["lon"])
    log.info("Geocoded %r → (%.4f, %.4f)", city_name, lat, lon)
    return lat, lon

# ---------------------------------------------------------------------------
# Overpass
# ---------------------------------------------------------------------------
def build_overpass_query(
    lat: float, lon: float, tag_pairs: list[tuple[str, str]], radius_m: int
) -> str:
    lines = [
        f'  {osm_type}["{key}"="{value}"](around:{radius_m},{lat},{lon});'
        for key, value in tag_pairs
        for osm_type in ("node", "way", "relation")
    ]
    return (
        f"[out:json][timeout:25];\n"
        f"(\n{chr(10).join(lines)}\n);\n"
        f"out center tags geom;"
    )


def fetch_overpass(query: str) -> list[dict]:
    last_exc: Exception | None = None
    for url in OVERPASS_ENDPOINTS:
        try:
            resp = requests.get(
                url,
                params={"data": query},
                headers={"User-Agent": "osm-presence-scanner/1.0"},
                timeout=30,
            )
            if resp.status_code == 429:
                log.warning("%s → rate limited, sleeping 15s", url)
                time.sleep(15)
                continue
            if resp.status_code == 406:
                log.warning("%s → 406: %s", url, resp.text[:120])
                last_exc = RuntimeError(f"406 from {url}")
                continue
            resp.raise_for_status()
            elements = resp.json().get("elements", [])
            log.info("Fetched %d elements from %s", len(elements), url)
            return elements
        except Exception as exc:
            log.warning("Error from %s: %s", url, exc)
            last_exc = exc
    raise RuntimeError(f"All Overpass endpoints failed. Last error: {last_exc}")

# ---------------------------------------------------------------------------
# Wikidata
# ---------------------------------------------------------------------------
_wikidata_cache: dict[str, str | None] = {}

def fetch_wikidata_website(qid: str) -> str | None:
    if qid in _wikidata_cache:
        return _wikidata_cache[qid]
    try:
        resp = requests.get(
            f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json",
            timeout=10,
        )
        resp.raise_for_status()
        entity = resp.json()["entities"].get(qid, {})
        claims = entity.get("claims", {})
        result = claims["P856"][0]["mainsnak"]["datavalue"]["value"] if "P856" in claims else None
    except Exception as exc:
        log.debug("Wikidata lookup failed for %s: %s", qid, exc)
        result = None
    _wikidata_cache[qid] = result
    return result

# ---------------------------------------------------------------------------
# Tag extraction helpers
# ---------------------------------------------------------------------------
def _first(*keys: str, tags: dict) -> str | None:
    return next((tags[k] for k in keys if tags.get(k)), None)

def extract_digital_presence(tags: dict) -> DigitalPresence:
    return DigitalPresence(
        website=_first("website", "contact:website", "url", tags=tags),
        facebook=_first("facebook", "contact:facebook", tags=tags),
        instagram=_first("instagram", "contact:instagram", tags=tags),
        twitter=_first("twitter", "contact:twitter", tags=tags),
        youtube=_first("youtube", "contact:youtube", tags=tags),
        linkedin=_first("linkedin", "contact:linkedin", tags=tags),
        tiktok=_first("tiktok", "contact:tiktok", tags=tags),
        tripadvisor=_first("tripadvisor", "contact:tripadvisor", tags=tags),
        yelp=_first("yelp", "contact:yelp", tags=tags),
        google_plus=_first("google_plus", "contact:google_plus", tags=tags),
    )

def extract_address(tags: dict) -> Address:
    return Address(
        street=tags.get("addr:street"),
        number=tags.get("addr:housenumber"),
        postcode=tags.get("addr:postcode"),
        city=tags.get("addr:city"),
        country=tags.get("addr:country"),
    )

def parse_element(el: dict) -> Place:
    tags = el.get("tags", {})
    lat = el.get("lat") or el.get("center", {}).get("lat")
    lon = el.get("lon") or el.get("center", {}).get("lon")

    digital = extract_digital_presence(tags)

    # Wikidata fallback for website
    if not digital.website:
        qid = tags.get("brand:wikidata") or tags.get("wikidata")
        if qid:
            digital.website = fetch_wikidata_website(qid)

    return Place(
        osm_id=el.get("id", 0),
        osm_type=el.get("type", "node"),
        name=tags.get("name") or tags.get("brand") or "Unnamed",
        lat=lat,
        lon=lon,
        address=extract_address(tags),
        digital=digital,
        phone=_first("phone", "contact:phone", tags=tags),
        email=_first("email", "contact:email", tags=tags),
        mobile=_first("mobile", "contact:mobile", tags=tags),
        opening_hours=tags.get("opening_hours"),
        operator=tags.get("operator"),
        brand=tags.get("brand"),
        description=tags.get("description"),
        cuisine=tags.get("cuisine"),
        check_date=tags.get("check_date"),
        wikidata=tags.get("wikidata") or tags.get("brand:wikidata"),
        osm_tags_raw=tags,
    )

# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------
def filter_by_digital_score(places: list[Place], max_score: int) -> list[Place]:
    """Keep only places with digital presence at or below max_score."""
    filtered = [p for p in places if p.digital.score <= max_score]
    log.info(
        "Filtered: %d/%d places with digital score ≤ %d",
        len(filtered), len(places), max_score,
    )
    return filtered

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find local businesses with weak/no digital presence via OSM."
    )
    parser.add_argument("--city",    "-c", help="City name (prompted if omitted)")
    parser.add_argument("--type",    "-t", help="Place type key from presets or 'key=value'")
    parser.add_argument("--radius",  "-r", type=int, default=10_000, help="Search radius in metres (default: 10000)")
    parser.add_argument("--max-score", "-s", type=int, default=0,
                        help="Max digital presence score to include (0=no presence, 1=one platform, …)")
    parser.add_argument("--output",  "-o", default=".", help="Output directory (default: current dir)")
    parser.add_argument("--list-types", action="store_true", help="Print available place types and exit")
    return parser.parse_args()


def interactive_pick_type() -> tuple[str, list[tuple[str, str]]]:
    presets = list(PLACE_PRESETS.keys())
    print("\nAvailable place types:")
    for i, name in enumerate(presets, 1):
        print(f"  {i:2}. {name}")
    print(f"  {len(presets)+1:2}. Custom (key=value)")
    choice = input("\nChoose a number: ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(presets):
        name = presets[int(choice) - 1]
        return name, PLACE_PRESETS[name]
    raw = input("Enter OSM tag (e.g. amenity=bar): ").strip()
    key, value = raw.split("=", 1)
    return raw, [(key.strip(), value.strip())]

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def save_results(places: list[Place], out_dir: Path, stem: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    # JSON — full detail
    json_path = out_dir / f"{stem}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump([p.to_dict() for p in places], f, indent=2, ensure_ascii=False)
    log.info("Saved JSON → %s", json_path)

    # CSV — flat, easy to open in Excel / Sheets
    import csv
    csv_path = out_dir / f"{stem}.csv"
    fieldnames = [
        "osm_id", "osm_type", "name", "digital_score", "digital_platforms",
        "website", "facebook", "instagram", "twitter", "youtube", "tiktok",
        "phone", "email",
        "address_str", "opening_hours", "operator", "brand", "cuisine",
        "lat", "lon", "check_date", "wikidata",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for p in places:
            row = p.to_dict()
            # flatten digital sub-dict for CSV
            for k, v in asdict(p.digital).items():
                row[k] = v
            row["digital_platforms"] = ", ".join(row["digital_platforms"])
            writer.writerow(row)
    log.info("Saved CSV  → %s", csv_path)

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    args = parse_args()

    if args.list_types:
        for k, v in PLACE_PRESETS.items():
            print(f"  {k:<20} → {v}")
        return

    city = args.city or input("Enter city name: ").strip()
    lat, lon = geocode_city(city)

    if args.type:
        if args.type in PLACE_PRESETS:
            place_name, tag_pairs = args.type, PLACE_PRESETS[args.type]
        elif "=" in args.type:
            key, value = args.type.split("=", 1)
            place_name, tag_pairs = args.type, [(key.strip(), value.strip())]
        else:
            raise ValueError(f"Unknown type {args.type!r}. Use --list-types to see options.")
    else:
        place_name, tag_pairs = interactive_pick_type()

    query = build_overpass_query(lat, lon, tag_pairs, args.radius)
    elements = fetch_overpass(query)
    log.info("Parsing %d elements…", len(elements))

    places = [parse_element(el) for el in elements]
    places = filter_by_digital_score(places, args.max_score)
    places.sort(key=lambda p: p.check_date or "", reverse=True)

    stem = f"{city.lower().replace(' ', '_')}_{place_name.replace(' ', '_')}_score{args.max_score}"
    save_results(places, Path(args.output), stem)

    # Summary print
    print(f"\n{'─'*60}")
    print(f"  {len(places)} places  |  city: {city}  |  type: {place_name}")
    print(f"  digital score ≤ {args.max_score}  |  radius: {args.radius}m")
    print(f"{'─'*60}")
    for p in places:
        coord = f"({p.lat:.5f}, {p.lon:.5f})" if p.lat else "no coords"
        print(f"  [{p.digital.score}] {p.name:<35} {coord}")
        if p.address.street:
            print(f"       📍 {p.address}")
        if p.phone:
            print(f"       📞 {p.phone}")


if __name__ == "__main__":
    main()