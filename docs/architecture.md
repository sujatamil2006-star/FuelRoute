# FuelRoute — System Architecture

## 1. Overview

FuelRoute is a Django REST Framework backend that computes cost-optimal fuel stop plans for US road trips. It separates offline dataset preparation from low-latency online route optimization.

```text
[CSV Dataset] --> import_fuel_stations --> FuelStation + FuelImportQuarantine (DB)
                                                  |
[Census Batch + Places Gazetteer + Nominatim] --> geocode_stations --> Matched Coordinates + Precision Tags

[API Request: POST /api/v1/routes/optimize/]
    |
    +--> RouteOptimizeRequestSerializer (input & vehicle validation)
    +--> RouteService (cache -> LocationGeocodingService -> single OSRM call)
    +--> match_stations_to_route (SQL bbox -> Shapely STRtree -> Haversine corridor & milepost projection)
    +--> optimize_fuel_stops (feasibility check -> HiGHS MILP -> verifier -> baseline comparison)
    +--> RouteSearch + FuelStopRecommendation persistence
    +--> build_map_payload (Leaflet-compatible GeoJSON LineString + FeatureCollection)
```

## 2. Module Responsibilities

| Module | Responsibility |
| --- | --- |
| `routing/models.py` | `FuelStation`, `FuelImportQuarantine`, `GeocodeCache`, `RouteSearch`, `FuelStopRecommendation`. |
| `routing/services/station_importer.py` | CSV parsing, whitespace/state normalization, US-only filtering, OPIS ID deduplication, quarantine logging, and JSON data-quality reporting. |
| `routing/services/geocoding.py` | Provider abstraction (`CensusGeocoder`, `CensusGazetteerLookup`, `NominatimGeocoder`), resumable station batch geocoding, and US-scoped route endpoint geocoding. |
| `routing/services/route_service.py` | Provider abstraction (`OSRMRoutingProvider`), unit conversions (meters → miles, seconds → minutes), caching, and error/timeout handling. |
| `routing/services/station_matching.py` | Bounding-box DB filtering, `shapely.STRtree` spatial index over route segments, great-circle perpendicular distance, and scaled along-route milepost projection. |
| `routing/services/fuel_calculator.py` | `VehicleConfig` validation, consumption/cost/remaining-fuel formulas, and independent post-optimization physical verification (`verify_stop_sequence`). |
| `routing/services/feasibility.py` | Pre-optimization diagnostics for empty corridors, insufficient initial fuel, and inter-station gaps exceeding usable vehicle range. |
| `routing/services/fuel_optimizer.py` | Route-Aware Fuel Intelligence Engine (HiGHS MILP cost minimization, comparable Fill-When-Needed baseline, and human-readable selection rationales). |
| `routing/services/map_service.py` | Leaflet-compatible GeoJSON `LineString` and `FeatureCollection` builder. |
| `routing/services/cache_service.py` | Normalized cache keys and Django cache wrapper. |

## 3. Database Design & Portability

- **Local Development:** SQLite (`db.sqlite3`).
- **PostgreSQL Ready:** Standard Django ORM fields, composite indexes (`idx_station_geo_active`, `idx_station_state_city`), and `JSONField` without SQLite-specific SQL. Switching `DB_ENGINE=django.db.backends.postgresql` in `.env` enables PostgreSQL.
- **Model Relationships:**
  - `RouteSearch` (1) → (N) `FuelStopRecommendation`: Each route optimization query stores a single `RouteSearch` snapshot and ordered stop rows (`stop_order` unique per search).
  - `FuelStation` (1) → (N) `FuelStopRecommendation`: Protected FK prevents deleting stations referenced by historical recommendations.
  - Station names are **not** unique (`OPIS Truckstop ID` is the unique physical identifier).

## 4. Implemented vs. Future Improvements

- **Implemented:** Offline bulk CSV import & quarantine, resumable 3-tier US geocoding with precision tags, cached OSRM routing (1 call per uncached route), `STRtree` spatial corridor matching, HiGHS MILP fuel cost optimization, comparable baseline savings, Swagger/OpenAPI docs, and Postman collection.
- **Future Improvements:**
  - Self-hosted OSRM instance and road-network detour routing for top-$K$ candidate stations.
  - Redis cache backend for multi-worker production deployments.
  - PostGIS `Geography` spatial queries for multi-million-row station catalogs.
  - Live OPIS/fleet price feed scheduling.
