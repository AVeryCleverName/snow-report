# Snow Report

Personal snow comparison for Little Cottonwood, Big Cottonwood, and Park City.

- `scripts/fetch_snow.py` pulls SNOTEL data and writes `site/data.json`
- `.github/workflows/update.yml` runs it every 10 minutes Nov–Apr (hourly otherwise) and deploys `site/` to GitHub Pages
- Stations and glitch thresholds live in `scripts/config.py`
- `scripts/roads.py` + `scripts/udot.py` fetch road status from the UDOT Traffic API (key in the `UDOT_API_KEY` secret). Roads refresh every run; weather is reused from the live site until it is ~55 minutes old
- `scripts/future_snow.py` builds the future-snow chart (NWS daily bars + running total, with the
  min–max range of 8 weather models from Open-Meteo) and saves one forecast per day to
  `state/forecasts/YYYY-MM-DD.json`, to compare later with what actually fell

Run locally: `python3 scripts/fetch_snow.py && python3 -m http.server -d site` then open http://localhost:8000
