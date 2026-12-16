"""API integration tests for FuelRoute REST endpoints."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from routing.exceptions import LocationValidationError, RoutingServiceError
from routing.models import FuelStation, FuelStopRecommendation, RouteSearch
from routing.services.route_service import NormalizedRoute


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def corridor_stations(db):
    """Create 3 stations along a straight ~700-mile Texas->Colorado line."""
    s1 = FuelStation.objects.create(
        opis_id="9001",
        name="ABILENE TRUCK STOP",
        address="I-20 EXIT 286",
        city="Abilene",
        state="TX",
        retail_price=Decimal("3.45"),
        latitude=32.45,
        longitude=-99.73,
        geocoding_status=FuelStation.GeocodingStatus.MATCHED,
        geocoding_precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
        geocoding_source="test",
    )
    s2 = FuelStation.objects.create(
        opis_id="9002",
        name="AMARILLO CHEAP FUEL",
        address="I-40 EXIT 70",
        city="Amarillo",
        state="TX",
        retail_price=Decimal("2.75"),
        latitude=35.22,
        longitude=-101.83,
        geocoding_status=FuelStation.GeocodingStatus.MATCHED,
        geocoding_precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
        geocoding_source="test",
    )
    s3 = FuelStation.objects.create(
        opis_id="9003",
        name="TRINIDAD TRAVEL CENTER",
        address="I-25 EXIT 14",
        city="Trinidad",
        state="CO",
        retail_price=Decimal("3.30"),
        latitude=37.17,
        longitude=-104.50,
        geocoding_status=FuelStation.GeocodingStatus.MATCHED,
        geocoding_precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
        geocoding_source="test",
    )
    return [s1, s2, s3]


def _mock_700mi_route() -> NormalizedRoute:
    return NormalizedRoute(
        origin_input="Dallas, TX",
        destination_input="Denver, CO",
        origin_resolved="Dallas, Texas, United States",
        destination_resolved="Denver, Colorado, United States",
        origin_lat=32.78,
        origin_lon=-96.80,
        destination_lat=39.74,
        destination_lon=-104.99,
        distance_miles=700.0,
        duration_minutes=630.0,
        geometry={
            "type": "LineString",
            "coordinates": [
                [-96.80, 32.78],
                [-99.73, 32.45],
                [-101.83, 35.22],
                [-104.50, 37.17],
                [-104.99, 39.74],
            ],
        },
        provider="osrm",
        cached=False,
        external_calls_made=3,
    )


@pytest.mark.django_db
def test_health_and_swagger_endpoints(api_client: APIClient, corridor_stations):
    map_resp = api_client.get(reverse("map-ui"))
    assert map_resp.status_code == 200
    assert b"L.geoJSON" in map_resp.content

    resp = api_client.get(reverse("health"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["stations"]["active"] == 3
    assert data["stations"]["geocoded_matched"] == 3

    schema_resp = api_client.get(reverse("schema"))
    assert schema_resp.status_code == 200


@pytest.mark.django_db
def test_station_list_pagination_and_filtering(api_client: APIClient, corridor_stations):
    resp = api_client.get(reverse("station-list"), {"state": "TX", "page_size": 1})
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 2
    assert len(body["results"]) == 1

    detail = api_client.get(reverse("station-detail", args=[corridor_stations[0].id]))
    assert detail.status_code == 200
    assert detail.json()["opis_id"] == "9001"


@pytest.mark.django_db
def test_optimize_route_success_persists_and_returns_valid_schema(
    api_client: APIClient, corridor_stations
):
    with patch("routing.views.RouteService.get_route", return_value=_mock_700mi_route()):
        resp = api_client.post(
            reverse("route-optimize"),
            data={
                "start_location": "Dallas, TX",
                "finish_location": "Denver, CO",
                "vehicle": {
                    "mpg": 10,
                    "tank_capacity_gallons": 50,
                    "initial_fuel_gallons": 50,
                    "safety_reserve_gallons": 2,
                },
                "route_corridor_miles": 10,
            },
            format="json",
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "success"
    assert body["route"]["distance_miles"] == 700.0
    assert body["optimization"]["status"] == "optimal"
    assert body["optimization"]["stations_evaluated"] == 3
    assert body["optimization"]["stations_selected"] >= 1
    assert len(body["fuel_stops"]) == body["optimization"]["stations_selected"]
    assert body["cost_summary"]["total_fuel_purchased_gallons"] == pytest.approx(22.0, abs=0.1)
    assert body["map"]["format"] == "GeoJSON"
    assert body["map"]["route_available"] is True

    # Persisted DB records
    assert RouteSearch.objects.count() == 1
    assert FuelStopRecommendation.objects.count() == len(body["fuel_stops"])


@pytest.mark.django_db
def test_optimize_route_validation_errors(api_client: APIClient):
    # Empty / same origin-dest / invalid vehicle
    resp1 = api_client.post(
        reverse("route-optimize"),
        data={"start_location": "", "finish_location": "Houston, TX"},
        format="json",
    )
    assert resp1.status_code == 400
    assert resp1.json()["status"] == "error"

    resp2 = api_client.post(
        reverse("route-optimize"),
        data={
            "start_location": "Dallas, TX",
            "finish_location": "Houston, TX",
            "vehicle": {"mpg": 10, "tank_capacity_gallons": 40, "initial_fuel_gallons": 50},
        },
        format="json",
    )
    assert resp2.status_code == 400

    with patch(
        "routing.views.RouteService.get_route",
        side_effect=LocationValidationError("Location is outside the United States."),
    ):
        resp3 = api_client.post(
            reverse("route-optimize"),
            data={"start_location": "Toronto, ON", "finish_location": "Houston, TX"},
            format="json",
        )
    assert resp3.status_code == 400
    assert resp3.json()["code"] == "INVALID_LOCATION"


@pytest.mark.django_db
def test_optimize_route_no_stations_and_service_failure(api_client: APIClient):
    # No stations in DB -> 422 NO_STATIONS_IN_CORRIDOR for 700-mile route
    with patch("routing.views.RouteService.get_route", return_value=_mock_700mi_route()):
        resp = api_client.post(
            reverse("route-optimize"),
            data={"start_location": "Dallas, TX", "finish_location": "Denver, CO"},
            format="json",
        )
    assert resp.status_code == 422
    assert resp.json()["code"] == "NO_STATIONS_IN_CORRIDOR"

    # Routing service unavailable -> 503
    with patch(
        "routing.views.RouteService.get_route",
        side_effect=RoutingServiceError("Routing service timed out.", code="ROUTING_SERVICE_TIMEOUT"),
    ):
        resp_timeout = api_client.post(
            reverse("route-optimize"),
            data={"start_location": "Dallas, TX", "finish_location": "Denver, CO"},
            format="json",
        )
    assert resp_timeout.status_code == 503
    assert resp_timeout.json()["code"] == "ROUTING_SERVICE_TIMEOUT"
