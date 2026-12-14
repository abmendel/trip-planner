"""Shared helpers: SerpApi Google Flights searches, trip planning across several home
airports, and the European-hub "cheaper connection" finder (separate tickets)."""
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text())
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
API = "https://serpapi.com/search.json"
TRACKED = set(CONFIG["tracked_airlines"])
MIN_GAP = CONFIG.get("min_self_transfer_minutes", 180)
SEARCHES_USED = 0
_LOCK = threading.Lock()

# Partner carriers whose flights AA/UA/DL sell as codeshares (alliance / joint-venture partners).
PARTNERS = {
    "UA": {"LX", "LH", "OS", "SN", "AC", "TP", "LO", "A3", "NH", "EW", "EN"},
    "DL": {"AF", "KL", "VS", "SK", "KE", "AM", "WS"},
    "AA": {"BA", "IB", "AY", "QR", "JL", "AS", "EI"},
}
PARTNER_OF = {c: a for a, cs in PARTNERS.items() for c in cs}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- SerpApi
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
    """SerpApi's account endpoint is free (it doesn't use a search)."""
    try:
        url = "https://serpapi.com/account.json?" + urllib.parse.urlencode({"api_key": api_key()})
        with urllib.request.urlopen(url, timeout=30) as r:
            a = json.loads(r.read().decode())
        out = {k: a.get(k) for k in ("plan_name", "searches_per_month", "total_searches_left",
                                     "this_month_usage", "plan_renewal_date")}
    except Exception as e:
        out = {"error": str(e)}
    out["checked_at"] = now_iso()
    (DATA / "account.json").write_text(json.dumps(out, indent=1))
    return out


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
        p["include_airlines"] = ",".join(sorted(TRACKED))
    return p


def carrier_code(seg):
    fn = (seg.get("flight_number") or "").strip()
    return fn[:2].upper() if len(fn) >= 2 else ""


def simplify(it):
    segs = []
    for f in it.get("flights", []):
        segs.append({
            "airline": f.get("airline"), "code": carrier_code(f), "flight_number": f.get("flight_number"),
            "from": f.get("departure_airport", {}).get("id"), "to": f.get("arrival_airport", {}).get("id"),
            "dep": f.get("departure_airport", {}).get("time"), "arr": f.get("arrival_airport", {}).get("time"),
            "duration": f.get("duration"), "airplane": f.get("airplane"),
        })
    codes = [s["code"] for s in segs if s["code"]]
    own = [c for c in codes if c in TRACKED]
    partner = [PARTNER_OF[c] for c in codes if PARTNER_OF.get(c) in TRACKED]
    return {
        "price": it.get("price"), "total_duration": it.get("total_duration"),
        "stops": max(len(segs) - 1, 0),
        "layovers": [{"id": l.get("id"), "duration": l.get("duration"), "overnight": bool(l.get("overnight"))}
                     for l in it.get("layovers", [])],
        "segments": segs, "carriers": sorted(set(codes)),
        "carrier": codes[0] if codes else "",
        # Which of AA/UA/DL sells this itinerary (directly or through a partner), if any
        "big3": own[0] if own else (partner[0] if partner else None),
        "via_partner": not own and bool(partner),
    }


def run_search(s, limit=20):
    raw = call(build_params(s))
    if raw.get("error"):
        if "hasn't returned any results" in raw["error"]:  # no flights on that route/date
            raw = {}
        else:
            raise RuntimeError(raw["error"])
    its = [simplify(i) for i in raw.get("best_flights", []) + raw.get("other_flights", [])]
    its = [i for i in its if isinstance(i["price"], (int, float))]
    its.sort(key=lambda i: i["price"])
    by_airline = {}
    for i in its:
        for c in {i["carrier"], i["big3"]} - {None, ""}:
            if c not in by_airline or i["price"] < by_airline[c]:
                by_airline[c] = i["price"]
    pi = raw.get("price_insights") or {}
    return {
        "options": its[:limit], "min": its[0]["price"] if its else None, "by_airline": by_airline,
        "price_level": pi.get("price_level"), "typical_range": pi.get("typical_price_range"),
        "url": raw.get("search_metadata", {}).get("google_flights_url"),
    }


# ---------------------------------------------------------------- trip planning
def _t(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def _shift(d, days):
    return (date.fromisoformat(d) + timedelta(days=days)).isoformat()


def normalize(q):
    """Validate and tidy a trip request coming from the website."""
    code = re.compile(r"^[A-Z]{3}$")
    day = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    origins = [o.strip().upper() for o in q.get("origins", []) if o.strip()]
    dest = q.get("to", "").strip().upper()
    ret_from = (q.get("return_from") or dest).strip().upper()
    hubs = [h.strip().upper() for h in q.get("hubs", []) if h.strip()]
    for c in origins + [dest, ret_from] + hubs:
        if not code.match(c):
            raise ValueError(f"'{c}' isn't a 3-letter airport code.")
    if not origins:
        raise ValueError("Pick at least one departure airport.")
    if not day.match(q.get("depart", "")) or (q.get("return") and not day.match(q["return"])):
        raise ValueError("Dates must look like 2027-05-17.")
    return {
        "origins": origins[:3], "to": dest, "return_from": ret_from,
        "depart": q["depart"], "return": q.get("return") or None,
        "airlines": "big3" if q.get("airlines") == "big3" else "any",
        "hubs": [h for h in hubs if h not in origins + [dest, ret_from]][:6],
        "travelers": max(1, min(9, int(q.get("travelers") or 2))),
        "req": re.sub(r"[^A-Za-z0-9-]", "", str(q.get("req", "")))[:40],
        "name": re.sub(r"[<>]", "", str(q.get("name") or ""))[:60],
    }


def search_count(q):
    n = len(q["origins"])
    if q["hubs"]:
        n += len(q["hubs"]) * (len(q["origins"]) + (2 if q["return"] else 1))
    return n


def plan_trip(q):
    """Run every search for a trip request in parallel and assemble ranked trip plans."""
    if search_count(q) > CONFIG.get("max_searches_per_plan", 40):
        raise ValueError("That plan would use too many searches; pick fewer hubs or departure cities.")
    big3 = q["airlines"] == "big3"
    rt = bool(q["return"])
    jobs = {}
    for o in q["origins"]:
        if not rt:
            s = {"type": 2, "departure_id": o, "arrival_id": q["to"], "outbound_date": q["depart"]}
        elif q["return_from"] != q["to"]:
            s = {"type": 3, "legs": [{"departure_id": o, "arrival_id": q["to"], "date": q["depart"]},
                                     {"departure_id": q["return_from"], "arrival_id": o, "date": q["return"]}]}
        else:
            s = {"type": 1, "departure_id": o, "arrival_id": q["to"],
                 "outbound_date": q["depart"], "return_date": q["return"]}
        s["filter_airlines"] = big3
        jobs[("direct", o)] = (s, 20)
    for h in q["hubs"]:
        # the short European legs search every airline: that's where the savings come from
        jobs[("onward", h)] = ({"type": 2, "departure_id": h, "arrival_id": q["to"],
                                "outbound_date": _shift(q["depart"], 1)}, 15)
        if rt:
            jobs[("back", h)] = ({"type": 2, "departure_id": q["return_from"], "arrival_id": h,
                                  "outbound_date": _shift(q["return"], -1)}, 5)
        for o in q["origins"]:
            s = ({"type": 1, "departure_id": o, "arrival_id": h, "outbound_date": q["depart"],
                  "return_date": q["return"]} if rt else
                 {"type": 2, "departure_id": o, "arrival_id": h, "outbound_date": q["depart"]})
            s["filter_airlines"] = big3
            jobs[("long", o, h)] = (s, 12)

    res, errors = {}, []
    with ThreadPoolExecutor(8) as ex:
        futs = {k: ex.submit(run_search, s, lim) for k, (s, lim) in jobs.items()}
        for k, f in futs.items():
            try:
                res[k] = f.result()
            except Exception as e:
                errors.append(f"{' / '.join(k)}: {e}")

    home = CONFIG["home_airports"]
    plans = []
    for o in q["origins"]:
        d = res.get(("direct", o))
        if d and d["min"] is not None:
            kind = "round trip" if rt and q["return_from"] == q["to"] else "open jaw" if rt else "one way"
            route = f"{o} → {q['to']}" + (f", home from {q['return_from']}" if rt and q["return_from"] != q["to"] else "")
            plans.append({"origin": o, "kind": "direct", "total": d["min"], "tickets": [
                {"label": f"{route} · one ticket, {kind}", "price": d["min"], "flight": d["options"][0],
                 "alternatives": d["options"][1:10], "by_airline": d["by_airline"],
                 "price_level": d["price_level"], "url": d["url"]}]})
        for h in q["hubs"]:
            lg, on, bk = res.get(("long", o, h)), res.get(("onward", h)), res.get(("back", h))
            if not lg or not on or (rt and not bk):
                continue
            best = None
            for a in lg["options"]:
                arr = _t(a["segments"][-1]["arr"])
                for b in on["options"]:
                    if (_t(b["segments"][0]["dep"]) - arr).total_seconds() / 60 < MIN_GAP:
                        continue
                    if best is None or a["price"] + b["price"] < best[0]["price"] + best[1]["price"]:
                        best = (a, b)
            if not best or (rt and not bk["options"]):
                continue
            gap = int((_t(best[1]["segments"][0]["dep"]) - _t(best[0]["segments"][-1]["arr"])).total_seconds() // 60)
            tickets = [
                {"label": f"{o} ⇄ {h} · {'round trip' if rt else 'one way'}", "price": best[0]["price"],
                 "flight": best[0], "url": lg["url"]},
                {"label": f"{h} → {q['to']} · separate ticket, {gap // 60}h {gap % 60}m to transfer",
                 "price": best[1]["price"], "flight": best[1], "url": on["url"]},
            ]
            if rt:
                tickets.append({"label": f"{q['return_from']} → {h} · separate ticket, the day before flying home (a night in {h})",
                                "price": bk["options"][0]["price"], "flight": bk["options"][0], "url": bk["url"]})
            plans.append({"origin": o, "kind": "hub", "hub": h, "total": sum(t["price"] for t in tickets),
                          "transfer_minutes": gap, "tickets": tickets})
    plans.sort(key=lambda p: p["total"])

    by_origin = {}
    for o in q["origins"]:
        dmin = next((p["total"] for p in plans if p["origin"] == o and p["kind"] == "direct"), None)
        hb = next((p for p in plans if p["origin"] == o and p["kind"] == "hub"), None)
        by_origin[o] = {"name": home.get(o, o), "direct": dmin,
                        "hub": hb["total"] if hb else None, "hub_city": hb["hub"] if hb else None}
    return {"plans": plans[:30], "by_origin": by_origin, "errors": errors}


def load(name, default):
    p = DATA / name
    return json.loads(p.read_text()) if p.exists() else default


def save(name, obj):
    (DATA / name).write_text(json.dumps(obj, indent=1))
