"""Unit tests for fuel calculations and physical constraint verification."""

import pytest

from routing.exceptions import ValidationError
from routing.services.fuel_calculator import (
    VehicleConfig,
    can_reach_distance,
    fuel_consumed_gallons,
    purchase_cost_usd,
    remaining_fuel_gallons,
    verify_stop_sequence,
)


def test_fuel_consumption_known_distance():
    assert fuel_consumed_gallons(250.0, 10.0) == pytest.approx(25.0)
    assert fuel_consumed_gallons(0.0, 10.0) == pytest.approx(0.0)


def test_purchase_cost_calculation():
    assert purchase_cost_usd(20.0, 3.25) == pytest.approx(65.0)


def test_remaining_fuel_calculation():
    rem = remaining_fuel_gallons(
        previous_fuel_gallons=40.0,
        distance_miles=150.0,
        mpg=10.0,
        purchased_gallons=10.0,
    )
    assert rem == pytest.approx(35.0)


def test_can_reach_distance_respects_safety_reserve():
    assert can_reach_distance(20.0, 170.0, 10.0, safety_reserve_gallons=3.0) is True
    assert can_reach_distance(20.0, 171.0, 10.0, safety_reserve_gallons=3.0) is False


def test_vehicle_config_validation_rejects_invalid_values():
    with pytest.raises(ValidationError):
        VehicleConfig(mpg=0)
    with pytest.raises(ValidationError):
        VehicleConfig(tank_capacity_gallons=-10)
    with pytest.raises(ValidationError):
        VehicleConfig(tank_capacity_gallons=50, initial_fuel_gallons=55)
    with pytest.raises(ValidationError):
        VehicleConfig(tank_capacity_gallons=50, initial_fuel_gallons=-1)
    with pytest.raises(ValidationError):
        VehicleConfig(tank_capacity_gallons=50, safety_reserve_gallons=50)
    with pytest.raises(ValidationError):
        VehicleConfig(tank_capacity_gallons=50, safety_reserve_gallons=-2)


def test_verify_stop_sequence_enforces_tank_and_reachability():
    vehicle = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, initial_fuel_gallons=50.0)
    summary = verify_stop_sequence(
        route_distance_miles=700.0,
        vehicle=vehicle,
        stops=[(350.0, 20.0, 3.00)],
    )
    assert summary["total_fuel_purchased_gallons"] == pytest.approx(20.0)
    assert summary["total_fuel_cost"] == pytest.approx(60.0)
    assert summary["destination_arrival_fuel_gallons"] == pytest.approx(0.0)

    # Exceeding tank capacity fails
    with pytest.raises(ValueError, match="exceeds tank capacity"):
        verify_stop_sequence(
            route_distance_miles=700.0,
            vehicle=vehicle,
            stops=[(100.0, 20.0, 3.00)],  # 40 remaining + 20 > 50
        )

    # Unreachable destination fails
    with pytest.raises(ValueError, match="Destination unreachable"):
        verify_stop_sequence(
            route_distance_miles=700.0,
            vehicle=vehicle,
            stops=[(350.0, 10.0, 3.00)],  # Only 25 gal after stop -> 250 mi < 350 mi left
        )
