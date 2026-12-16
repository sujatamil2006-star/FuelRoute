# FuelRoute – Intelligent Fuel Stop Optimization API

A Django REST Framework backend that plans US road trips and computes cost-optimal fuel stops along the actual driving route using OSRM routing, spatial corridor matching, and Mixed-Integer Linear Programming (`scipy.optimize.milp`).

---

## 1. Problem Statement & Overview

Drivers planning long US road trips need more than a list of the cheapest fuel stations—they need a **feasible** refueling plan that respects their vehicle's tank capacity, fuel efficiency (MPG), initial fuel level, safety reserve, and station positions along the actual driving route.

**FuelRoute** computes the driving route between any two US locations, filters candidate fuel stations within a configurable route corridor, and solves for the minimum-cost refueling plan across multiple stops when needed.

### Main Features

- **Route-Aware Fuel Intelligence Engine:** Minimizes total USD fuel purchase cost via HiGHS MILP (`scipy.optimize.milp`) subject to arrival reserve, tank capacity, route order, and destination reachability constraints.
- **Fuel Savings Analysis:** Compares the optimized plan against a deterministic **Fill-When-Needed** baseline under identical vehicle, fuel, and route assumptions.
- **Fuel Stop Intelligence & Transparency:** Explains why each recommended station was selected, along with arrival fuel, purchase gallons, cost, departure fuel, and distance to next stop.
- **Feasibility Diagnostics:** Detects impossible journeys (empty corridor, unreachable first station, mid-route gaps exceeding usable range) and returns structured `422` diagnostics instead of misleading partial plans.
- **Leaflet-Ready GeoJSON Output:** Returns route `LineString` geometry plus a `FeatureCollection` of origin, destination, and stop markers.
- **Data Quality & Resumable Geocoding:** Quarantines non-US/duplicate CSV rows into an audit table and runs a resumable 3-tier US geocoding pipeline (`Census Batch` → `US Census Places Gazetteer` → `Nominatim`).

---

## 2. Technology Stack

- **Backend:** Python 3.12, Django 5.1, Django REST Framework 3.15
- **Database:** SQLite (local development, PostgreSQL-compatible ORM & settings)
- **Routing:** OpenStreetMap OSRM (`router.project-osrm.org`, isolated via `BaseRoutingProvider`)
- **Geocoding:** US Census Geocoder (`geocoding.geo.census.gov`), US Census 2024 National Places Gazetteer, OpenStreetMap Nominatim (isolated via `BaseGeocoder`)
- **Geospatial:** `shapely` (`STRtree` spatial index), `geopy`, Haversine great-circle math
- **Optimization:** `scipy.optimize.milp` (HiGHS solver), `numpy`
- **API Docs:** `drf-spectacular` (OpenAPI 3.0 + Swagger UI)
- **Testing:** `pytest`, `pytest-django`, DRF `APIClient`

---

## 3. Architecture & Folder Structure

See [docs/architecture.md](docs/architecture.md) and [docs/algorithm.md](docs/algorithm.md) for full technical details.

```text
FuelRoute/
├── manage.py
├── requirements.txt
├── pytest.ini
├── .env.example
├── .gitignore
├── README.md
├── config/
│   ├── settings.py
│   ├── urls.py
│   ├── asgi.py
│   └── wsgi.py
├── routing/
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   ├── urls.py
│   ├── exceptions.py
│   ├── permissions.py
│   ├── admin.py
│   ├── services/
│   │   ├── cache_service.py
│   │   ├── feasibility.py
│   │   ├── fuel_calculator.py
│   │   ├── fuel_optimizer.py
│   │   ├── geocoding.py
│   │   ├── map_service.py
│   │   ├── route_service.py
│   │   ├── station_importer.py
│   │   ├── station_matching.py
│   │   └── us_constants.py
│   ├── management/commands/
│   │   ├── import_fuel_stations.py
│   │   └── geocode_stations.py
│   └── tests/
│       ├── test_api.py
│       ├── test_edge_cases.py
│       ├── test_fuel_calculator.py
│       ├── test_geocoding.py
│       ├── test_optimizer.py
│       ├── test_routing.py
│       └── test_station_matching.py
├── data/
│   ├── fuel-prices-for-be-assessment.csv
│   └── processed/
├── docs/
│   ├── architecture.md
│   ├── algorithm.md
│   ├── api_examples.md
│   └── postman/FuelRoute.postman_collection.json
└── scripts/
    └── data_quality_report.py
```

---

## 4. Windows Setup Instructions

### 4.1 Virtual Environment & Dependencies

```powershell
cd C:\Users\sujac\OneDrive\Desktop\FuelRoute
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 4.2 Environment Variables

```powershell
Copy-Item .env.example .env
```

Review `.env` (defaults work out-of-the-box for local SQLite + public OSRM/Census/Nominatim endpoints).

### 4.3 Database Migrations

```powershell
python manage.py migrate
```

### 4.4 CSV Import & Data Quality Report

```powershell
python manage.py import_fuel_stations data/fuel-prices-for-be-assessment.csv
python scripts/data_quality_report.py
```

- Excludes non-US rows (e.g., 620 Canadian rows) into `FuelImportQuarantine` rather than silently deleting them.
- Deduplicates multiple price/name rows sharing an `OPIS Truckstop ID` (retaining the lowest valid retail price per physical station and logging consolidated rows).
- Writes `data/processed/data_quality_report.json`.

### 4.5 Resumable Station Geocoding Preparation

```powershell
python manage.py geocode_stations
```

Optional flags:
- `--skip-nominatim`: Run only Tier-1 (US Census Batch) + Tier-2 (US Census Places Gazetteer).
- `--nominatim-limit 100`: Cap live Nominatim lookups per batch for resumable runs.
- `--retry-unmatched`: Retry previously unmatched stations.

Writes `data/processed/geocoding_report.json`. Only `matched` stations with verified US coordinates participate in route matching.

### 4.6 Run the Development Server

```powershell
python manage.py runserver
```

- **OpenStreetMap Leaflet UI:** `http://127.0.0.1:8000/`
- **Swagger UI:** `http://127.0.0.1:8000/api/docs/`

---

## 5. API Endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/` | Interactive OpenStreetMap + Leaflet route & fuel-stop visualizer |
| `POST` | `/api/v1/routes/optimize/` | Calculate route and optimal fuel stops |
| `GET` | `/api/v1/stations/` | Paginated, filterable US fuel stations |
| `GET` | `/api/v1/stations/{id}/` | Retrieve single fuel station details |
| `GET` | `/api/v1/health/` | Health check and geocoded station counts |
| `GET` | `/api/schema/` | OpenAPI 3.0 YAML/JSON schema |
| `GET` | `/api/docs/` | Interactive Swagger UI |

See [docs/api_examples.md](docs/api_examples.md) and import [docs/postman/FuelRoute.postman_collection.json](docs/postman/FuelRoute.postman_collection.json) into Postman.

### Example Request (`POST /api/v1/routes/optimize/`)

```json
{
  "start_location": "Dallas, TX",
  "finish_location": "Chicago, IL",
  "vehicle": {
    "mpg": 10,
    "tank_capacity_gallons": 50,
    "initial_fuel_gallons": 50,
    "safety_reserve_gallons": 2
  },
  "route_corridor_miles": 10
}
```

---

## 6. Fuel Formulas & Optimization Summary

- **Fuel Consumed:** $\text{Distance (mi)} / \text{MPG}$
- **Purchase Cost:** $\text{Gallons Purchased} \times \text{Price per Gallon}$
- **Remaining Fuel:** $\text{Previous Fuel} - \text{Fuel Consumed} + \text{Fuel Purchased}$
- **Maximum Theoretical Range:** $\text{Tank Capacity} \times \text{MPG}$ (default $50 \times 10 = 500$ miles)

The optimizer solves a Mixed-Integer Linear Program (`scipy.optimize.milp`, HiGHS) minimizing total fuel expenditure $\sum p_i x_i$ (with negligible tie-breakers to avoid split stops and prefer closer-to-route stations), then verifies every physical constraint via `verify_stop_sequence`. See [docs/algorithm.md](docs/algorithm.md).

---

## 7. Running Automated Tests

All automated tests mock external HTTP APIs and run offline without internet access:

```powershell
pytest -v
python manage.py check
```

---

## 8. External Service Limitations & Assumptions

1. **Highway-Exit Dataset Addresses:** Inspection of `fuel-prices-for-be-assessment.csv` showed ~99.9% of rows contain highway exits (`I-44, EXIT 283 & US-69`) or highway intersections rather than numbered street addresses. Because US Census `addressbatch` only matches numbered street addresses, stations without street numbers are resolved to verified **city/town centroids** via the official US Census Places Gazetteer and Nominatim (`geocoding_precision="city_centroid"`), never fabricated coordinates.
2. **Corridor Proximity vs. Road Detour:** `distance_from_route_miles` is perpendicular Haversine proximity to the route polyline (not an OSRM detour route), keeping uncached route queries at ~1 OSRM call and ~2–3 total external calls.
3. **Public Service Fair-Use:** Public `router.project-osrm.org`, `geocoding.geo.census.gov`, and `nominatim.openstreetmap.org` servers have rate limits (Nominatim: 1 req/sec) and no production SLA. Production deployments should use a self-hosted OSRM instance and Redis cache.
4. **USA Scope:** Non-US locations and Canadian stations (`AB`, `BC`, `MB`, `NB`, `NS`, `ON`, `QC`, `SK`, `YT`) are excluded.

---

## 9. Short Demo Outline (Loom / Postman Walkthrough)

1. **Dataset & Preparation:** Show `data_quality_report.json` and `geocoding_report.json` (`6,626` unique US stations, `1,525` quarantined rows, precision breakdown).
2. **Swagger & Health Check:** Open `/api/docs/` and call `GET /api/v1/health/`.
3. **Direct Route (`Dallas, TX` → `Houston, TX`):** Show `0` stops needed within 500-mile range and GeoJSON output.
4. **Multi-Stop Optimization (`Dallas, TX` → `Chicago, IL`):** Show ordered stops, partial vs. full fills, per-stop selection reasons, and baseline cost savings.
5. **Validation & Infeasibility Handling:** Send `Toronto, ON` (`400 INVALID_LOCATION`), `initial_fuel > tank_capacity` (`400`), and narrow corridor / small tank (`422`).
