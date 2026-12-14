"""Daily price check (GitHub Actions). Tracks the searches in trip.json every day and
runs the European hub split-ticket scan once a week. Needs SERPAPI_KEY."""
import json
import sys
from datetime import datetime, timezone

import flights as F


def main():
    F.api_key()
    now = datetime.now(timezone.utc)
    latest = {"fetched_at": now.isoformat(timespec="seconds"), "searches": {}}
    for s in F.CONFIG["searches"]:
        try:
            latest["searches"][s["id"]] = F.run_search(s)
            print(f"{s['id']}: min {latest['searches'][s['id']]['min']}")
        except Exception as e:  # keep going so one bad search doesn't kill the run
            latest["searches"][s["id"]] = {"error": str(e), "options": [], "min": None, "by_airline": {}}
            print(f"{s['id']}: ERROR {e}")
    (F.DATA / "latest.json").write_text(json.dumps(latest, indent=1))

    hist_path = F.DATA / "history.json"
    history = json.loads(hist_path.read_text()) if hist_path.exists() else []
    today = now.date().isoformat()
    prev = next((h for h in history if h["date"] == today), {"prices": {}})
    history = [h for h in history if h["date"] != today]  # one point per day
    prices = dict(prev["prices"])
    prices.update({sid: {"min": v.get("min"), **v.get("by_airline", {})} for sid, v in latest["searches"].items()})

    # Weekly European hub scan
    hc = F.CONFIG.get("hub_scan")
    hubs_path = F.DATA / "hubs.json"
    old = json.loads(hubs_path.read_text()) if hubs_path.exists() else None
    if hc:
        stale = not old or (now - datetime.fromisoformat(old["fetched_at"])).days >= hc.get("every_days", 7)
        if stale or "--hubs" in sys.argv:
            rows = F.hub_scan(hc["origin"], hc["destination"], hc["outbound_date"], hc["return_date"],
                              hc["hubs"], hc.get("return_from"))
            hubs_path.write_text(json.dumps({"fetched_at": now.isoformat(timespec="seconds"), **hc,
                                             "results": rows}, indent=1))
            best = next((r["total"] for r in rows if r.get("total")), None)
            prices["hub_best"] = {"min": best}

    history.append({"date": today, "prices": prices})
    hist_path.write_text(json.dumps(history, indent=1))

    acct = F.account_status()
    acct["checked_at"] = now.isoformat(timespec="seconds")
    (F.DATA / "account.json").write_text(json.dumps(acct, indent=1))
    print(f"searches used this run: {F.SEARCHES_USED}")

    if all(v.get("error") for v in latest["searches"].values()):
        sys.exit("every search failed")


if __name__ == "__main__":
    main()
