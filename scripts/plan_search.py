"""Runs a request sent from the website (GitHub Actions, workflow_dispatch).

REQUEST is JSON with an "action":
  search   – plan a trip: every departure airport, optional European hub connections
  track    – add a trip to the daily price check (and check it right away)
  untrack  – remove a tracked trip
"""
import json
import os
import re

import flights as F
from daily import check_trip


def slug(q):
    base = f"{'-'.join(q['origins'])}-{q['to']}-{q['return_from']}-{q['depart']}-{q['return'] or 'ow'}-{q['airlines']}"
    return re.sub(r"[^A-Za-z0-9-]", "", base)


def main():
    F.api_key()
    req = json.loads(os.environ.get("REQUEST") or "{}")
    action = req.get("action", "search")
    status = {"req": re.sub(r"[^A-Za-z0-9-]", "", str(req.get("req", "")))[:40], "action": action,
              "done_at": None, "error": None}
    try:
        if action == "untrack":
            tid = str(req.get("id", ""))
            F.save("tracked.json", [t for t in F.load("tracked.json", []) if t["id"] != tid])
            latest = F.load("tracked_latest.json", {})
            latest.pop(tid, None)
            F.save("tracked_latest.json", latest)
        else:
            q = F.normalize(req.get("query", {}))
            if action == "track":
                q["hubs"] = []  # daily checks cover direct tickets only, to save searches
                tid = slug(q)
                tracked = [t for t in F.load("tracked.json", []) if t["id"] != tid]
                tracked.append({"id": tid, "name": q["name"] or f"{q['to']} trip", "query": q, "added": F.now_iso()})
                F.save("tracked.json", tracked)
                check_trip(tracked[-1])
                status["id"] = tid
            else:
                out = F.plan_trip(q)
                entry = {"id": q["req"] or F.now_iso(), "searched_at": F.now_iso(), "query": q, **out,
                         "searches_used": F.SEARCHES_USED}
                log = [e for e in F.load("plans.json", []) if e["id"] != entry["id"]]
                F.save("plans.json", [entry] + log[:9])  # keep the 10 most recent plans
    except Exception as e:
        status["error"] = str(e)
    status["done_at"] = F.now_iso()
    status["searches_used"] = F.SEARCHES_USED
    F.account_status()
    # Small file the website watches to know a request has finished
    done = [status] + [s for s in F.load("requests.json", []) if s.get("req") != status["req"]][:19]
    F.save("requests.json", done)
    print(json.dumps(status))


if __name__ == "__main__":
    main()
