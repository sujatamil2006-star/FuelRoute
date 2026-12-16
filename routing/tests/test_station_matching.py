"""Unit tests for spatial route-corridor station matching."""

from decimal import Decimal
from types import SimpleNamespace

from routing.services.station_matching import match_stations_to_route


def _mock_station(
    station_id: int,
    lat: float | None,
    lon: float | None,
    price: str = "3.25",
    is_active: bool = True,
):
    return SimpleNamespace(
        id=station_id,
        opis_id=str(100 + station_id),
        name=f"Station {station_id}",
        address="I-35 EXIT 10",
        city="Austin",
        state="TX",
        latitude=lat,
        longitude=lon,
        retail_price=Decimal(price),
        is_active=is_active,
        geocoding_precision="city_centroid",
        geocoding_source="test",
    )


def test_matches_near_route_excludes_outside_corridor_and_sorts_by_milepost():
    # Roughly north-south route in central Texas: (lon=-97.74, lat=30.26) -> (lon=-97.74, lat=32.77) (~173 miles)
    route_geom = {
        "type": "LineString",
        "coordinates": [
            [-97.74, 30.26],
            [-97.74, 31.50],
            [-97.74, 32.77],
        ],
    }
    route_distance = 175.0

    stations = [
        _mock_station(1, 32.10, -97.75, "3.10"),  # near route, ~127 mi along
        _mock_station(2, 30.80, -97.72, "3.20"),  # near route, ~37 mi along
        _mock_station(3, 31.50, -98.50, "2.50"),  # ~45 miles west -> outside 10-mile corridor
        _mock_station(4, None, -97.74, "2.99"),   # invalid coords
        _mock_station(5, 31.20, -97.74, "0.00"),  # invalid price
        _mock_station(6, 31.30, -97.74, "3.00", is_active=False),  # inactive
    ]

    matched = match_stations_to_route(
        route_geom,
        route_distance,
        corridor_miles=10.0,
        stations=stations,
    )

    assert [m.station_id for m in matched] == [2, 1]
    assert matched[0].distance_along_route_miles < matched[1].distance_along_route_miles
    assert matched[0].distance_from_route_miles <= 10.0
    assert matched[1].distance_from_route_miles <= 10.0


def test_long_two_vertex_segment_still_matches_midpoint_station():
    route_geom = {
        "type": "LineString",
        "coordinates": [
            [-97.74, 30.26],
            [-97.74, 34.26],  # ~276-mile single segment
        ],
    }
    stations = [_mock_station(10, 32.26, -97.74, "2.99")]
    matched = match_stations_to_route(
        route_geom,
        276.0,
        corridor_miles=5.0,
        stations=stations,
    )
    assert len(matched) == 1
    assert matched[0].distance_along_route_miles == pytest.approx(138.0, abs=2.0)


import pytest
