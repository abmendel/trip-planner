"""Daily price check for every tracked trip (GitHub Actions schedule).
Each tracked trip uses one search per departure airport."""
from datetime import datetime, timezone

import flights as F


def check_trip(t):
    out = F.plan_trip(t["query"])
    today = datetime.now(timezone.utc).date().isoformat()
    latest = F.load("tracked_latest.json", {})
    latest[t["id"]] = {"checked_at": F.now_iso(), "by_origin": out["by_origin"],
                       "plans": out["plans"][:6], "errors": out["errors"]}
    F.save("tracked_latest.json", latest)

    hist = F.load("history.json", {})
    rows = [r for r in hist.get(t["id"], []) if r["date"] != today]
    point = {"date": today}
    for o, v in out["by_origin"].items():
        if v["direct"] is not None:
            point[o] = v["direct"]
    rows.append(point)
    hist[t["id"]] = rows[-400:]
    F.save("history.json", hist)
    print(t["id"], {o: v["direct"] for o, v in out["by_origin"].items()})


def main():
    F.api_key()
    for t in F.load("tracked.json", []):
        try:
            check_trip(t)
        except Exception as e:
            print(t["id"], "ERROR", e)
    F.account_status()
    print("searches used:", F.SEARCHES_USED)


if __name__ == "__main__":
    main()
