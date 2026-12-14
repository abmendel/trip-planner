# Trip Planner

Live flight prices for trips from Chicago (ORD), Philadelphia (PHL) and Newark (EWR):
every departure city compared side by side, all airlines (or only American/United/Delta),
and optional cheaper connections through European hubs on separate tickets.

Site: https://abmendel.github.io/trip-planner/

## How it works
- **Planner** (`index.html`): the form sends a request to the `Plan trip` GitHub Action using a
  fine-grained GitHub token kept in the browser (Actions: read & write on this repo only).
- **`scripts/plan_search.py`**: runs the searches in parallel via SerpApi (Google Flights) and saves
  ranked plans to `data/plans.json`; also adds/removes tracked trips.
- **`scripts/daily.py`** (`Daily price check`, every morning): checks each trip in `data/tracked.json`
  (one search per departure city) and adds a point to `data/history.json`.
- **`config.json`**: home airports, hub cities, the AA/UA/DL filter, and the per-plan search cap.

## Search budget (SerpApi free plan: 250/month)
- Plan without connections: 1 search per departure city.
- Each European hub adds (departure cities + 2) searches.
- Each tracked trip uses 1 search per departure city per day.

## Setup
`SERPAPI_KEY` repo secret (Settings → Secrets and variables → Actions); Pages from `main` / root.
