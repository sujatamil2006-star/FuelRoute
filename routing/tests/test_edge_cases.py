"""Edge-case tests across optimization, matching, and serialization."""

import pytest

from routing.services.fuel_calculator import VehicleConfig
from routing.services.fuel_optimizer import optimize_fuel_stops
from routing.services.station_matching import CandidateStation


def _cand(idx: int, mile: float, price: float, offset: float = 0.5) -> CandidateStation:
    return CandidateStation(
        station_id=idx,
        opis_id=str(5000 + idx),
        name=f"EdgeStop {idx}",
        address=f"I-80 EXIT {idx}",
        city="Omaha",
        state="NE",
        latitude=41.25,
        longitude=-95.93,
        price_per_gallon=price,
        distance_along_route_miles=mile,
        distance_from_route_miles=offset,
        geocoding_precision="city_centroid",
        geocoding_source="test",
    )


def test_equal_price_stations_do_not_produce_micro_splits():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    # 700-mile trip (needs 20 gal), two identical-price stations close together
    cands = [
        _cand(1, 300.0, 3.00, offset=2.0),
        _cand(2, 310.0, 3.00, offset=0.2),
    ]
    res = optimize_fuel_stops(700.0, vehicle, cands)
    assert res.stations_selected == 1
    assert res.fuel_stops[0].station_id == 2  # tie-breaker prefers smaller off-route distance
    assert res.fuel_stops[0].purchase_gallons == pytest.approx(20.0)


def test_route_with_partial_tank_needing_immediate_early_stop():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=5.0)
    cands = [_cand(1, 45.0, 3.20), _cand(2, 400.0, 2.90)]
    res = optimize_fuel_stops(600.0, vehicle, cands)

    assert res.stations_selected == 2
    assert res.fuel_stops[0].arrival_fuel_gallons == pytest.approx(0.5)
    # Minimal fill at expensive station 1 to reach cheaper station 2 at mile 400
    assert res.fuel_stops[0].purchase_gallons == pytest.approx(35.0)
    assert res.fuel_stops[1].purchase_gallons == pytest.approx(20.0)
