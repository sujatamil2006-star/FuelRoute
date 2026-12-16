"""Route fuel feasibility analysis and failure diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from routing.services.fuel_calculator import VehicleConfig, fuel_consumed_gallons
from routing.services.station_matching import CandidateStation


@dataclass
class FeasibilityReport:
    """Result of route feasibility check."""

    feasible: bool
    direct_no_stop_possible: bool
    reason_code: str = ""
    reason_message: str = ""
    details: dict | None = None


def check_route_feasibility(
    route_distance_miles: float,
    vehicle: VehicleConfig,
    candidates: Sequence[CandidateStation],
) -> FeasibilityReport:
    """Verify whether the vehicle can complete the route with the given candidates."""
    if vehicle.initial_fuel_gallons < vehicle.safety_reserve_gallons - 1e-6:
        return FeasibilityReport(
            feasible=False,
            direct_no_stop_possible=False,
            reason_code="INITIAL_FUEL_BELOW_RESERVE",
            reason_message=(
                "Initial fuel is below the configured safety reserve before departure."
            ),
            details={
                "initial_fuel_gallons": vehicle.initial_fuel_gallons,
                "safety_reserve_gallons": vehicle.safety_reserve_gallons,
            },
        )

    fuel_needed_total = fuel_consumed_gallons(route_distance_miles, vehicle.mpg)
    if vehicle.initial_fuel_gallons - fuel_needed_total >= vehicle.safety_reserve_gallons - 1e-6:
        return FeasibilityReport(
            feasible=True,
            direct_no_stop_possible=True,
            details={
                "route_distance_miles": route_distance_miles,
                "initial_range_with_reserve_miles": round(
                    (vehicle.initial_fuel_gallons - vehicle.safety_reserve_gallons) * vehicle.mpg, 2
                ),
            },
        )

    if not candidates:
        return FeasibilityReport(
            feasible=False,
            direct_no_stop_possible=False,
            reason_code="NO_STATIONS_IN_CORRIDOR",
            reason_message=(
                "No geocoded fuel stations were found within the route corridor, and "
                "the vehicle cannot complete the trip on initial fuel alone."
            ),
            details={
                "route_distance_miles": route_distance_miles,
                "initial_usable_range_miles": round(
                    (vehicle.initial_fuel_gallons - vehicle.safety_reserve_gallons) * vehicle.mpg, 2
                ),
            },
        )

    # Check if first station is reachable from origin with initial fuel
    first_station = candidates[0]
    initial_usable_range = (
        vehicle.initial_fuel_gallons - vehicle.safety_reserve_gallons
    ) * vehicle.mpg
    if first_station.distance_along_route_miles > initial_usable_range + 1e-4:
        return FeasibilityReport(
            feasible=False,
            direct_no_stop_possible=False,
            reason_code="FIRST_STATION_UNREACHABLE",
            reason_message=(
                f"The first station along the route is {first_station.distance_along_route_miles:.1f} miles "
                f"away, which exceeds the vehicle's initial usable range of {initial_usable_range:.1f} miles."
            ),
            details={
                "first_station_miles": first_station.distance_along_route_miles,
                "initial_usable_range_miles": round(initial_usable_range, 2),
                "safety_reserve_gallons": vehicle.safety_reserve_gallons,
            },
        )

    usable_range = vehicle.usable_range_miles
    prev_mile = 0.0
    prev_label = "Origin"
    for idx, st in enumerate(candidates):
        gap = st.distance_along_route_miles - prev_mile
        max_leg = initial_usable_range if idx == 0 else usable_range
        if gap > max_leg + 1e-4:
            return FeasibilityReport(
                feasible=False,
                direct_no_stop_possible=False,
                reason_code="UNREACHABLE_ROUTE_GAP",
                reason_message=(
                    f"Gap of {gap:.1f} miles between {prev_label} (mile {prev_mile:.1f}) and "
                    f"{st.name} (mile {st.distance_along_route_miles:.1f}) exceeds usable range "
                    f"of {max_leg:.1f} miles."
                ),
                details={
                    "gap_start_mile": round(prev_mile, 2),
                    "gap_end_mile": round(st.distance_along_route_miles, 2),
                    "gap_miles": round(gap, 2),
                    "usable_range_miles": round(max_leg, 2),
                },
            )
        prev_mile = st.distance_along_route_miles
        prev_label = st.name

    final_gap = route_distance_miles - candidates[-1].distance_along_route_miles
    if final_gap > usable_range + 1e-4:
        return FeasibilityReport(
            feasible=False,
            direct_no_stop_possible=False,
            reason_code="DESTINATION_UNREACHABLE_FROM_LAST_STATION",
            reason_message=(
                f"Distance from the last station ({candidates[-1].name} at mile "
                f"{candidates[-1].distance_along_route_miles:.1f}) to destination "
                f"({final_gap:.1f} miles) exceeds usable range of {usable_range:.1f} miles."
            ),
            details={
                "last_station_mile": candidates[-1].distance_along_route_miles,
                "remaining_miles_to_destination": round(final_gap, 2),
                "usable_range_miles": round(usable_range, 2),
            },
        )

    return FeasibilityReport(feasible=True, direct_no_stop_possible=False)
