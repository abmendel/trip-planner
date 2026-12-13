# Geneva Trip · Flight Tracker

A live dashboard that tracks American, United and Delta fares from Chicago O'Hare to Geneva for May 17–24, 2027. It also tracks open-jaw options that return from Milan, plus an all-airline benchmark.

## How it works
- `trip.json` holds the dates, travelers, airlines and the five tracked searches. Edit it to change the trip.
- `.github/workflows/fetch.yml` runs `scripts/fetch_flights.py` every morning, or on demand from the **Actions** tab.
- The script queries Google Flights through SerpApi. It writes `data/latest.json` and adds one point per day to `data/history.json`.
- `index.html` is served by GitHub Pages and reads those files.

## Setup
1. Get a free SerpApi key: https://serpapi.com/users/sign_up (250 searches a month; this uses about 5 a day).
2. Go to Repo → Settings → Secrets and variables → Actions → New secret. Name it `SERPAPI_KEY`.
3. Go to Repo → Settings → Pages and set the source to the `main` branch, `/ (root)`.
4. Go to Actions → Fetch flight prices → Run workflow.
