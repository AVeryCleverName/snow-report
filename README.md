# Snow Report

Personal snow comparison for Little Cottonwood, Big Cottonwood, and Park City.

- `scripts/fetch_snow.py` pulls SNOTEL data and writes `site/data.json`
- `.github/workflows/update.yml` runs it hourly and deploys `site/` to GitHub Pages
- Stations and glitch thresholds live in `scripts/config.py`

Run locally: `python3 scripts/fetch_snow.py && python3 -m http.server -d site` then open http://localhost:8000
