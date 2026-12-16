"""Independent unit tests for the Route-Aware Fuel Intelligence Optimizer."""

import pytest

from routing.exceptions import NoCandidateStationsError, NoFeasibleFuelPlanError
from routing.services.fuel_calculator import VehicleConfig
from routing.services.fuel_optimizer import optimize_fuel_stops
from routing.services.station_matching import CandidateStation


def _station(
    idx: int,
    mile: float,
    price: float,
    offset: float = 1.0,
    name: str | None = None,
) -> CandidateStation:
    return CandidateStation(
        station_id=idx,
        opis_id=str(1000 + idx),
        name=name or f"Station {idx}",
        address=f"I-10 EXIT {idx}",
        city="TestCity",
        state="TX",
        latitude=31.0,
        longitude=-97.0,
        price_per_gallon=price,
        distance_along_route_miles=mile,
        distance_from_route_miles=offset,
        geocoding_precision="city_centroid",
        geocoding_source="test",
    )


def test_direct_route_within_full_tank_requires_zero_stops():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    candidates = [_station(1, 200.0, 2.50)]
    result = optimize_fuel_stops(450.0, vehicle, candidates)

    assert result.stations_selected == 0
    assert result.fuel_stops == []
    assert result.total_fuel_cost == 0.0
    assert result.total_fuel_purchased_gallons == 0.0
    assert result.destination_arrival_fuel_gallons == pytest.approx(5.0)


def test_single_stop_required_chooses_cheapest_reachable():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    # 700 miles needs 70 gal total -> must buy 20 gal
    candidates = [
        _station(1, 250.0, 3.50),
        _station(2, 350.0, 2.80),
        _station(3, 450.0, 3.10),
    ]
    result = optimize_fuel_stops(700.0, vehicle, candidates)

    assert result.stations_selected == 1
    assert result.fuel_stops[0].station_id == 2
    assert result.fuel_stops[0].purchase_gallons == pytest.approx(20.0)
    assert result.total_fuel_cost == pytest.approx(56.0)
    assert result.baseline_feasible is True
    assert result.baseline_cost is not None
    assert result.estimated_savings == pytest.approx(result.baseline_cost - result.total_fuel_cost)


def test_multiple_stops_and_bridge_station_partial_fill():
    """Expensive early station is required as bridge, but should only buy minimal bridge fuel."""
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=20.0)
    # Initial range = 200 mi. Route = 800 mi (needs 80 gal total, so buy 60 gal total).
    # Station 1 at mile 150 ($4.00/gal) - required to bridge to Station 2 at mile 300 ($2.50/gal).
    # To reach mile 300 with 0 gal left from mile 150 (arriving with 5 gal), need 10 gal at S1!
    # At S2 (mile 300, $2.50/gal), buy full 50 gal -> reaches mile 800 (500 miles left)!
    candidates = [
        _station(1, 150.0, 4.00),
        _station(2, 300.0, 2.50),
        _station(3, 600.0, 3.60),
    ]
    result = optimize_fuel_stops(800.0, vehicle, candidates)

    assert result.stations_selected == 2
    stop1, stop2 = result.fuel_stops
    assert stop1.station_id == 1
    assert stop1.purchase_gallons == pytest.approx(10.0)
    assert stop2.station_id == 2
    assert stop2.purchase_gallons == pytest.approx(50.0)
    assert result.total_fuel_cost == pytest.approx(10.0 * 4.00 + 50.0 * 2.50)


def test_cheapest_station_unreachable_does_not_get_selected():
    """Cheapest station at mile 550 cannot be reached on 50-gal initial tank; must stop earlier."""
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    candidates = [
        _station(1, 400.0, 3.40),
        _station(2, 550.0, 2.10),  # Unreachable without stopping at 1
    ]
    result = optimize_fuel_stops(800.0, vehicle, candidates)

    assert result.stations_selected == 2
    assert result.fuel_stops[0].station_id == 1
    assert result.fuel_stops[0].purchase_gallons == pytest.approx(5.0)
    assert result.fuel_stops[1].station_id == 2
    assert result.fuel_stops[1].purchase_gallons == pytest.approx(25.0)
    assert result.total_fuel_cost == pytest.approx(5.0 * 3.40 + 25.0 * 2.10)


def test_safety_reserve_constraint_enforced():
    vehicle = VehicleConfig(
        mpg=10.0,
        tank_capacity_gallons=50.0,
        initial_fuel_gallons=50.0,
        safety_reserve_gallons=5.0,  # Usable range = 450 miles
    )
    # 470 miles CANNOT be done without stopping because 50 - 47 = 3 < 5 reserve!
    candidates = [_station(1, 250.0, 3.00)]
    result = optimize_fuel_stops(470.0, vehicle, candidates)

    assert result.stations_selected == 1
    assert result.fuel_stops[0].purchase_gallons == pytest.approx(2.0)
    assert result.destination_arrival_fuel_gallons == pytest.approx(5.0)


def test_no_unnecessary_purchases_on_initial_partial_tank():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=30.0)
    candidates = [_station(1, 200.0, 3.00)]
    # 450 mi needs 45 gal -> buy exact 15 gal
    result = optimize_fuel_stops(450.0, vehicle, candidates)

    assert result.stations_selected == 1
    assert result.fuel_stops[0].purchase_gallons == pytest.approx(15.0)
    assert result.total_fuel_cost == pytest.approx(45.0)


def test_infeasible_empty_corridor_raises_error():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    with pytest.raises(NoCandidateStationsError):
        optimize_fuel_stops(700.0, vehicle, [])


def test_infeasible_gap_exceeding_range_raises_error():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    candidates = [
        _station(1, 100.0, 3.00),
        _station(2, 650.0, 3.00),  # 550-mile gap > 500-mile max range
    ]
    with pytest.raises(NoFeasibleFuelPlanError) as exc_info:
        optimize_fuel_stops(800.0, vehicle, candidates)
    assert exc_info.value.error_code == "UNREACHABLE_ROUTE_GAP"


def test_infeasible_final_leg_raises_error():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    candidates = [_station(1, 200.0, 3.00)]
    with pytest.raises(NoFeasibleFuelPlanError) as exc_info:
        optimize_fuel_stops(800.0, vehicle, candidates)  # 600 mi after station > 500 mi range
    assert exc_info.value.error_code == "DESTINATION_UNREACHABLE_FROM_LAST_STATION"
