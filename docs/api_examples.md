# FuelRoute — API Examples

Base URL (local development): `http://127.0.0.1:8000`

Interactive OpenAPI/Swagger Docs:
- Schema: `GET /api/schema/`
- Swagger UI: `GET /api/docs/`

---

## 1. Health Check

```http
GET /api/v1/health/
```

Response (`200 OK`):

```json
{
  "status": "ok",
  "database": "connected",
  "stations": {
    "active": 6626,
    "geocoded_matched": 6624
  },
  "services": {
    "routing_provider": "osrm",
    "geocoding_providers": ["us_census", "nominatim"]
  }
}
```

---

## 2. List & Filter Stations

```http
GET /api/v1/stations/?state=TX&ordering=retail_price&page_size=5
```

Retrieve single station:

```http
GET /api/v1/stations/1/
```

---

## 3. Optimize Fuel Stops (Multi-Stop US Route)

```http
POST /api/v1/routes/optimize/
Content-Type: application/json
```

```json
{
  "start_location": "Dallas, TX",
  "finish_location": "Denver, CO",
  "vehicle": {
    "mpg": 10,
    "tank_capacity_gallons": 50,
    "initial_fuel_gallons": 50,
    "safety_reserve_gallons": 3
  },
  "route_corridor_miles": 10
}
```

Example Error Response (`422 Unprocessable Entity`):

```json
{
  "status": "error",
  "code": "NO_FEASIBLE_FUEL_PLAN",
  "message": "Gap of 540.0 miles between Station A (mile 120.0) and Station B (mile 660.0) exceeds usable range of 500.0 miles.",
  "details": {
    "gap_start_mile": 120.0,
    "gap_end_mile": 660.0,
    "gap_miles": 540.0,
    "usable_range_miles": 500.0
  }
}
```
