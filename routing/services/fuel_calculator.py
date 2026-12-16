"""Deterministic fuel calculations and plan validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from routing.exceptions import ValidationError


@dataclass(frozen=True)
class VehicleConfig:
    """Validated vehicle fuel parameters."""

    mpg: float = 10.0
    tank_capacity_gallons: float = 50.0
    initial_fuel_gallons: float = 50.0
    safety_reserve_gallons: float = 0.0

    def __post_init__(self) -> None:
        if self.mpg <= 0:
            raise ValidationError("Vehicle MPG must be greater than zero.", details={"mpg": self.mpg})
        if self.tank_capacity_gallons <= 0:
            raise ValidationError(
                "Tank capacity must be greater than zero.",
                details={"tank_capacity_gallons": self.tank_capacity_gallons},
            )
        if self.initial_fuel_gallons < 0:
            raise ValidationError(
                "Initial fuel cannot be negative.",
                details={"initial_fuel_gallons": self.initial_fuel_gallons},
            )
        if self.initial_fuel_gallons > self.tank_capacity_gallons:
            raise ValidationError(
                "Initial fuel cannot exceed tank capacity.",
                details={
                    "initial_fuel_gallons": self.initial_fuel_gallons,
                    "tank_capacity_gallons": self.tank_capacity_gallons,
                },
            )
        if self.safety_reserve_gallons < 0:
            raise ValidationError(
                "Safety reserve cannot be negative.",
                details={"safety_reserve_gallons": self.safety_reserve_gallons},
            )
        if self.safety_reserve_gallons >= self.tank_capacity_gallons:
            raise ValidationError(
                "Safety reserve must be less than tank capacity.",
                details={
                    "safety_reserve_gallons": self.safety_reserve_gallons,
                    "tank_capacity_gallons": self.tank_capacity_gallons,
                },
            )

    @property
    def max_range_miles(self) -> float:
        return round(self.tank_capacity_gallons * self.mpg, 3)

    @property
    def usable_capacity_gallons(self) -> float:
        return self.tank_capacity_gallons - self.safety_reserve_gallons

    @property
    def usable_range_miles(self) -> float:
        return round(self.usable_capacity_gallons * self.mpg, 3)

    def to_dict(self) -> dict:
        return {
            **asdict(self),
            "maximum_range_miles": self.max_range_miles,
        }


def fuel_consumed_gallons(distance_miles: float, mpg: float) -> float:
    """Calculate fuel consumed over a positive or zero distance."""
    if distance_miles < 0:
        raise ValueError("distance_miles cannot be negative.")
    if mpg <= 0:
        raise ValueError("mpg must be positive.")
    return distance_miles / mpg


def purchase_cost_usd(gallons_purchased: float, price_per_gallon: float) -> float:
    """Calculate purchase cost in USD."""
    if gallons_purchased < 0:
        raise ValueError("gallons_purchased cannot be negative.")
    if price_per_gallon <= 0:
        raise ValueError("price_per_gallon must be positive.")
    return gallons_purchased * price_per_gallon


def remaining_fuel_gallons(
    previous_fuel_gallons: float,
    distance_miles: float,
    mpg: float,
    purchased_gallons: float = 0.0,
) -> float:
    """Calculate remaining fuel after driving distance_miles and refueling."""
    consumed = fuel_consumed_gallons(distance_miles, mpg)
    return previous_fuel_gallons - consumed + purchased_gallons


def can_reach_distance(
    available_fuel_gallons: float,
    distance_miles: float,
    mpg: float,
    safety_reserve_gallons: float = 0.0,
) -> bool:
    """Return True if available fuel covers distance_miles while keeping safety_reserve."""
    needed = fuel_consumed_gallons(distance_miles, mpg)
    return (available_fuel_gallons - needed) >= (safety_reserve_gallons - 1e-9)


def verify_stop_sequence(
    route_distance_miles: float,
    vehicle: VehicleConfig,
    stops: Sequence[tuple[float, float, float]],
    *,
    tolerance: float = 1e-4,
) -> dict[str, float]:
    """Independently simulate and verify fuel/tank/reserve constraints across stops.

    ``stops`` is a sequence of (distance_along_route_miles, purchase_gallons, price_per_gallon).
    Returns summary totals if valid; raises ValueError if any physical constraint is violated.
    """
    current_mile = 0.0
    current_fuel = vehicle.initial_fuel_gallons
    total_gallons = 0.0
    total_cost = 0.0

    for idx, (milepost, purchase_gal, price) in enumerate(stops, start=1):
        if milepost < current_mile - tolerance:
            raise ValueError(f"Stop {idx} is out of route order ({milepost} < {current_mile}).")
        if milepost > route_distance_miles + tolerance:
            raise ValueError(f"Stop {idx} exceeds route distance ({milepost} > {route_distance_miles}).")
        if purchase_gal < -tolerance:
            raise ValueError(f"Stop {idx} has negative purchase ({purchase_gal}).")

        seg_dist = max(0.0, milepost - current_mile)
        arrival_fuel = current_fuel - fuel_consumed_gallons(seg_dist, vehicle.mpg)
        if arrival_fuel < -tolerance:
            raise ValueError(f"Negative fuel on arrival at stop {idx}: {arrival_fuel:.4f} gal.")
        if arrival_fuel < vehicle.safety_reserve_gallons - tolerance:
            raise ValueError(
                f"Arrival fuel at stop {idx} ({arrival_fuel:.4f} gal) violates safety reserve "
                f"({vehicle.safety_reserve_gallons:.4f} gal)."
            )

        departure_fuel = arrival_fuel + max(0.0, purchase_gal)
        if departure_fuel > vehicle.tank_capacity_gallons + tolerance:
            raise ValueError(
                f"Departure fuel at stop {idx} ({departure_fuel:.4f} gal) exceeds tank capacity "
                f"({vehicle.tank_capacity_gallons:.4f} gal)."
            )

        total_gallons += max(0.0, purchase_gal)
        total_cost += purchase_cost_usd(max(0.0, purchase_gal), price)
        current_mile = milepost
        current_fuel = departure_fuel

    final_dist = max(0.0, route_distance_miles - current_mile)
    final_fuel = current_fuel - fuel_consumed_gallons(final_dist, vehicle.mpg)
    if final_fuel < -tolerance:
        raise ValueError(f"Destination unreachable: final fuel {final_fuel:.4f} gal.")
    if final_fuel < vehicle.safety_reserve_gallons - tolerance:
        raise ValueError(
            f"Final fuel ({final_fuel:.4f} gal) violates safety reserve "
            f"({vehicle.safety_reserve_gallons:.4f} gal)."
        )

    return {
        "total_fuel_purchased_gallons": round(total_gallons, 4),
        "total_fuel_cost": round(total_cost, 2),
        "destination_arrival_fuel_gallons": round(final_fuel, 4),
    }
