"""On-demand search, started by a GitHub issue titled "Flight search: ..." whose body
contains a JSON block from the website's search form. Results go to data/custom.json."""
import json
import os
import re
import sys
from datetime import datetime, timezone

import flights as F

CODE = re.compile(r"^[A-Z]{3}$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse(body):
    m = re.search(r"\{.*\}", body or "", re.S)
    if not m:
        raise ValueError("No search details found in the issue.")
    q = json.loads(m.group(0))
    q["from"] = q.get("from", "").strip().upper()
    q["to"] = q.get("to", "").strip().upper()
    q["return_from"] = (q.get("return_from") or q["to"]).strip().upper()
    for k in ("from", "to", "return_from"):
        if not CODE.match(q[k]):
            raise ValueError(f"'{q[k]}' isn't a 3-letter airport code.")
    if not DAY.match(q.get("depart", "")) or (q.get("return") and not DAY.match(q["return"])):
        raise ValueError("Dates must look like 2027-05-17.")
    q["airlines"] = "tracked" if q.get("airlines") == "tracked" else "any"
    q["hubs"] = bool(q.get("hubs")) and bool(q.get("return"))
    q["req"] = re.sub(r"[^A-Za-z0-9-]", "", str(q.get("req", "")))[:40]
    return q


def run(q):
    filt = q["airlines"] == "tracked"
    if not q.get("return"):
        s = {"type": 2, "departure_id": q["from"], "arrival_id": q["to"], "outbound_date": q["depart"]}
    elif q["return_from"] != q["to"]:
        s = {"type": 3, "legs": [
            {"departure_id": q["from"], "arrival_id": q["to"], "date": q["depart"]},
            {"departure_id": q["return_from"], "arrival_id": q["from"], "date": q["return"]}]}
    else:
        s = {"type": 1, "departure_id": q["from"], "arrival_id": q["to"],
             "outbound_date": q["depart"], "return_date": q["return"]}
    s["filter_airlines"] = filt
    out = {"direct": F.run_search(s)}
    if q["hubs"]:
        out["hubs"] = F.hub_scan(q["from"], q["to"], q["depart"], q["return"],
                                 F.CONFIG["hub_scan"]["hubs"], q["return_from"])
    return out


def main():
    F.api_key()
    # Started either from the website (QUERY = JSON) or from a GitHub issue (ISSUE_BODY)
    raw = os.environ.get("QUERY") or os.environ.get("ISSUE_BODY", "")
    num = os.environ.get("ISSUE_NUMBER") or os.environ.get("GITHUB_RUN_ID") or "0"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    entry = {"id": str(num), "searched_at": now}
    try:
        q = parse(raw)
        entry["id"] = str(q.get("req") or num)
        entry["query"] = q
        entry.update(run(q))
    except Exception as e:
        entry["error"] = str(e)
    entry["searches_used"] = F.SEARCHES_USED

    path = F.DATA / "custom.json"
    log = json.loads(path.read_text()) if path.exists() else []
    log = [e for e in log if str(e["id"]) != entry["id"]]
    log.insert(0, entry)
    path.write_text(json.dumps(log[:15], indent=1))  # keep the 15 most recent searches

    acct = F.account_status()
    acct["checked_at"] = now
    (F.DATA / "account.json").write_text(json.dumps(acct, indent=1))

    # Short summary for the issue comment
    lines = []
    if entry.get("error"):
        lines.append(f"Search failed: {entry['error']}")
    else:
        d = entry["direct"]
        lines.append(f"**Cheapest direct ticket:** ${d['min']:,} per person" if d["min"] else "No direct-ticket fares found.")
        for h in entry.get("hubs", [])[:3]:
            if h.get("total"):
                lines.append(f"- Via {h['hub']} (separate tickets): ${h['total']:,} per person")
    lines.append(f"\nUsed {F.SEARCHES_USED} SerpApi searches. Full results are on the website in a minute or two.")
    Path_summary = F.ROOT / "summary.md"
    Path_summary.write_text("\n".join(lines))
    if entry.get("error"):
        sys.exit(0)


if __name__ == "__main__":
    main()
