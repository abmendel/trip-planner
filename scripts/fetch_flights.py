"""Fetch flight prices from SerpApi's Google Flights engine and write data/*.json.

Runs in GitHub Actions once a day. Needs the SERPAPI_KEY environment variable.
Each search in trip.json costs one SerpApi search (free plan: 250/month).
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "trip.json").read_text())
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
API = "https://serpapi.com/search.json"
TRACKED = set(CONFIG["airlines"])
# Partner carriers whose flights AA/UA/DL sell as codeshares (alliance / joint-venture partners).
PARTNERS = {
    "UA": {"LX", "LH", "OS", "SN", "AC", "TP", "LO", "A3", "NH", "EW", "EN"},
    "DL": {"AF", "KL", "VS", "SK", "KE", "AM", "WS"},
    "AA": {"BA", "IB", "AY", "QR", "JL", "AS", "EI"},
}
PARTNER_OF = {c: a for a, cs in PARTNERS.items() for c in cs}


def build_params(s, key):
    p = {
        "engine": "google_flights",
        "api_key": key,
        "type": s["type"],
        "adults": 1,  # prices are tracked per person
        "currency": CONFIG.get("currency", "USD"),
        "hl": "en",
        "gl": "us",
    }
    if s["type"] == 3:
        p["multi_city_json"] = json.dumps(s["legs"])
    else:
        p.update(
            departure_id=s["departure_id"],
            arrival_id=s["arrival_id"],
            outbound_date=s["outbound_date"],
        )
        if s["type"] == 1:
            p["return_date"] = s["return_date"]
    if s.get("filter_airlines"):
        p["include_airlines"] = ",".join(CONFIG["airlines"])
    return p


def call(params):
    url = API + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=90) as r:
        return json.loads(r.read().decode())


def carrier_code(seg):
    fn = (seg.get("flight_number") or "").strip()
    return fn[:2].upper() if len(fn) >= 2 else ""


def simplify(it, map_partners=True):
    segs = []
    for f in it.get("flights", []):
        segs.append({
            "airline": f.get("airline"),
            "code": carrier_code(f),
            "flight_number": f.get("flight_number"),
            "from": f.get("departure_airport", {}).get("id"),
            "to": f.get("arrival_airport", {}).get("id"),
            "dep": f.get("departure_airport", {}).get("time"),
            "arr": f.get("arrival_airport", {}).get("time"),
            "duration": f.get("duration"),
            "airplane": f.get("airplane"),
            "overnight": bool(f.get("overnight")),
        })
    codes = [s["code"] for s in segs if s["code"]]
    tracked = [c for c in codes if c in TRACKED]
    partner = [PARTNER_OF[c] for c in codes if PARTNER_OF.get(c) in TRACKED] if map_partners else []
    return {
        "price": it.get("price"),
        "total_duration": it.get("total_duration"),
        "stops": max(len(segs) - 1, 0),
        "layovers": [
            {"id": l.get("id"), "name": l.get("name"), "duration": l.get("duration"),
             "overnight": bool(l.get("overnight"))}
            for l in it.get("layovers", [])
        ],
        "segments": segs,
        "carriers": sorted(set(codes)),
        "primary": tracked[0] if tracked else (partner[0] if partner else (codes[0] if codes else "")),
        "via_partner": not tracked and bool(partner),
        "airline_logo": it.get("airline_logo"),
    }


def run_search(s, key):
    raw = call(build_params(s, key))
    if raw.get("error"):
        raise RuntimeError(raw["error"])
    its = [simplify(i, s.get("filter_airlines", False)) for i in raw.get("best_flights", []) + raw.get("other_flights", [])]
    its = [i for i in its if isinstance(i["price"], (int, float))]
    its.sort(key=lambda i: i["price"])
    pi = raw.get("price_insights") or {}
    by_airline = {}
    for i in its:
        c = i["primary"]
        if c and (c not in by_airline or i["price"] < by_airline[c]):
            by_airline[c] = i["price"]
    return {
        "options": its[:25],
        "min": its[0]["price"] if its else None,
        "by_airline": by_airline,
        "insights": {
            "lowest_price": pi.get("lowest_price"),
            "price_level": pi.get("price_level"),
            "typical_price_range": pi.get("typical_price_range"),
        },
        "google_flights_url": raw.get("search_metadata", {}).get("google_flights_url"),
    }


def main():
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        sys.exit("SERPAPI_KEY is not set")
    now = datetime.now(timezone.utc)
    latest = {"fetched_at": now.isoformat(timespec="seconds"), "searches": {}}
    for s in CONFIG["searches"]:
        try:
            latest["searches"][s["id"]] = run_search(s, key)
            print(f"{s['id']}: min {latest['searches'][s['id']]['min']}")
        except Exception as e:  # keep going so one bad search doesn't kill the run
            latest["searches"][s["id"]] = {"error": str(e), "options": [], "min": None, "by_airline": {}}
            print(f"{s['id']}: ERROR {e}")

    (DATA / "latest.json").write_text(json.dumps(latest, indent=1))

    hist_path = DATA / "history.json"
    history = json.loads(hist_path.read_text()) if hist_path.exists() else []
    today = now.date().isoformat()
    history = [h for h in history if h["date"] != today]  # one point per day
    history.append({
        "date": today,
        "prices": {sid: {"min": v.get("min"), **v.get("by_airline", {})}
                   for sid, v in latest["searches"].items()},
    })
    hist_path.write_text(json.dumps(history, indent=1))

    if all(v.get("error") for v in latest["searches"].values()):
        sys.exit("every search failed")


if __name__ == "__main__":
    main()
