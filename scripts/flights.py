"""Shared helpers: SerpApi Google Flights searches and the European hub split-ticket finder."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "trip.json").read_text())
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
API = "https://serpapi.com/search.json"
TRACKED = set(CONFIG["airlines"])
SEARCHES_USED = 0
_LOCK = threading.Lock()

# Partner carriers whose flights AA/UA/DL sell as codeshares (alliance / joint-venture partners).
PARTNERS = {
    "UA": {"LX", "LH", "OS", "SN", "AC", "TP", "LO", "A3", "NH", "EW", "EN"},
    "DL": {"AF", "KL", "VS", "SK", "KE", "AM", "WS"},
    "AA": {"BA", "IB", "AY", "QR", "JL", "AS", "EI"},
}
PARTNER_OF = {c: a for a, cs in PARTNERS.items() for c in cs}
MIN_SELF_TRANSFER_MIN = 180  # minimum gap between separate tickets


def api_key():
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        raise SystemExit("SERPAPI_KEY is not set")
    return key


def call(params):
    global SEARCHES_USED
    with _LOCK:
        SEARCHES_USED += 1
    url = API + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=90) as r:
        return json.loads(r.read().decode())


def account_status():
    """SerpApi's account endpoint is free (doesn't use a search)."""
    try:
        url = "https://serpapi.com/account.json?" + urllib.parse.urlencode({"api_key": api_key()})
        with urllib.request.urlopen(url, timeout=30) as r:
            a = json.loads(r.read().decode())
        return {k: a.get(k) for k in ("plan_name", "searches_per_month", "total_searches_left",
                                      "this_month_usage", "plan_renewal_date")}
    except Exception as e:
        return {"error": str(e)}


def build_params(s):
    p = {"engine": "google_flights", "api_key": api_key(), "type": s["type"], "adults": 1,
         "currency": CONFIG.get("currency", "USD"), "hl": "en", "gl": "us"}
    if s["type"] == 3:
        p["multi_city_json"] = json.dumps(s["legs"])
    else:
        p.update(departure_id=s["departure_id"], arrival_id=s["arrival_id"], outbound_date=s["outbound_date"])
        if s["type"] == 1:
            p["return_date"] = s["return_date"]
    if s.get("filter_airlines"):
        p["include_airlines"] = ",".join(CONFIG["airlines"])
    return p


def carrier_code(seg):
    fn = (seg.get("flight_number") or "").strip()
    return fn[:2].upper() if len(fn) >= 2 else ""


def simplify(it, map_partners=True):
    segs = []
    for f in it.get("flights", []):
        segs.append({
            "airline": f.get("airline"), "code": carrier_code(f), "flight_number": f.get("flight_number"),
            "from": f.get("departure_airport", {}).get("id"), "to": f.get("arrival_airport", {}).get("id"),
            "dep": f.get("departure_airport", {}).get("time"), "arr": f.get("arrival_airport", {}).get("time"),
            "duration": f.get("duration"), "airplane": f.get("airplane"), "overnight": bool(f.get("overnight")),
        })
    codes = [s["code"] for s in segs if s["code"]]
    tracked = [c for c in codes if c in TRACKED]
    partner = [PARTNER_OF[c] for c in codes if PARTNER_OF.get(c) in TRACKED] if map_partners else []
    return {
        "price": it.get("price"), "total_duration": it.get("total_duration"),
        "stops": max(len(segs) - 1, 0),
        "layovers": [{"id": l.get("id"), "name": l.get("name"), "duration": l.get("duration"),
                      "overnight": bool(l.get("overnight"))} for l in it.get("layovers", [])],
        "segments": segs, "carriers": sorted(set(codes)),
        "primary": tracked[0] if tracked else (partner[0] if partner else (codes[0] if codes else "")),
        "via_partner": not tracked and bool(partner),
    }


def run_search(s, limit=25):
    raw = call(build_params(s))
    if raw.get("error"):
        # Google returning no flights comes back as an "error"; treat it as an empty result
        if "hasn't returned any results" in raw["error"]:
            raw = {}
        else:
            raise RuntimeError(raw["error"])
    its = [simplify(i, s.get("filter_airlines", False))
           for i in raw.get("best_flights", []) + raw.get("other_flights", [])]
    its = [i for i in its if isinstance(i["price"], (int, float))]
    its.sort(key=lambda i: i["price"])
    pi = raw.get("price_insights") or {}
    by_airline = {}
    for i in its:
        c = i["primary"]
        if c and (c not in by_airline or i["price"] < by_airline[c]):
            by_airline[c] = i["price"]
    return {
        "options": its[:limit], "min": its[0]["price"] if its else None, "by_airline": by_airline,
        "insights": {"lowest_price": pi.get("lowest_price"), "price_level": pi.get("price_level"),
                     "typical_price_range": pi.get("typical_price_range")},
        "google_flights_url": raw.get("search_metadata", {}).get("google_flights_url"),
    }


def _t(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def _shift(d, days):
    return (date.fromisoformat(d) + timedelta(days=days)).isoformat()


def hub_scan(origin, dest, out_date, ret_date, hubs, return_from=None):
    """Split tickets: round trip origin<->hub on any airline, plus separate one-way
    flights hub->dest (day after departure) and return_from->hub (the day before
    the flight home, so you get a free night in the hub city). 3 searches per hub."""
    return_from = return_from or dest
    hubs = [h for h in hubs if h not in (dest, return_from, origin)]

    def one_hub(hub):
        row = {"hub": hub}
        try:
            with ThreadPoolExecutor(3) as ex:  # the 3 searches for a hub run at the same time
                f_rt = ex.submit(run_search, {"type": 1, "departure_id": origin, "arrival_id": hub,
                                             "outbound_date": out_date, "return_date": ret_date}, 12)
                f_to = ex.submit(run_search, {"type": 2, "departure_id": hub, "arrival_id": dest,
                                             "outbound_date": _shift(out_date, 1)}, 15)
                f_back = ex.submit(run_search, {"type": 2, "departure_id": return_from, "arrival_id": hub,
                                               "outbound_date": _shift(ret_date, -1)}, 5)
                rt, to_dest, back = f_rt.result(), f_to.result(), f_back.result()
            best = None
            for a in rt["options"]:
                arr = _t(a["segments"][-1]["arr"])
                for b in to_dest["options"]:
                    if (_t(b["segments"][0]["dep"]) - arr).total_seconds() / 60 < MIN_SELF_TRANSFER_MIN:
                        continue
                    if best is None or a["price"] + b["price"] < best[0]["price"] + best[1]["price"]:
                        best = (a, b)
            if best and back["options"]:
                c = back["options"][0]
                gap = int((_t(best[1]["segments"][0]["dep"]) - _t(best[0]["segments"][-1]["arr"])).total_seconds() // 60)
                row.update(total=best[0]["price"] + best[1]["price"] + c["price"], transatlantic=best[0],
                           onward=best[1], back=c, transfer_minutes=gap,
                           google_flights_url=rt.get("google_flights_url"))
            else:
                row["note"] = "No workable combination (no onward flight with a 3h+ gap, or no return flight)."
        except Exception as e:
            row["error"] = str(e)
        print(f"hub {hub}: {row.get('total', row.get('note') or row.get('error'))}")
        return row

    with ThreadPoolExecutor(len(hubs) or 1) as ex:  # all hubs at once
        results = list(ex.map(one_hub, hubs))
    results.sort(key=lambda r: r.get("total") or 1e9)
    return results
