"""Route-Aware Fuel Intelligence Engine: MILP cost optimizer & baseline comparison."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from routing.exceptions import NoCandidateStationsError, NoFeasibleFuelPlanError
from routing.services.feasibility import check_route_feasibility
from routing.services.fuel_calculator import (
    VehicleConfig,
    fuel_consumed_gallons,
    verify_stop_sequence,
)
from routing.services.station_matching import CandidateStation


@dataclass
class OptimizedFuelStop:
    """Recommended fuel stop with full fuel-state and explanation metadata."""

    stop_number: int
    station_id: int
    opis_id: str
    station_name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    price_per_gallon: float
    distance_along_route_miles: float
    distance_from_route_miles: float
    estimated_detour_miles: float
    arrival_fuel_gallons: float
    purchase_gallons: float
    purchase_cost: float
    departure_fuel_gallons: float
    distance_to_next_stop_miles: float
    estimated_fuel_consumed_to_next_gallons: float
    geocoding_precision: str
    reason_selected: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class OptimizationResult:
    """Complete optimization and baseline comparison output."""

    status: str
    algorithm: str
    objective: str
    stations_evaluated: int
    stations_selected: int
    fuel_stops: list[OptimizedFuelStop]
    total_fuel_purchased_gallons: float
    total_fuel_cost: float
    baseline_strategy: str
    baseline_feasible: bool
    baseline_cost: float | None
    estimated_savings: float | None
    destination_arrival_fuel_gallons: float
    explanation: str


def _solve_milp_plan(
    route_distance_miles: float,
    vehicle: VehicleConfig,
    candidates: Sequence[CandidateStation],
) -> tuple[list[tuple[int, float]], float]:
    """Solve fuel stop selection and purchase quantities using HiGHS MILP.

    Variables:
      x[0..n-1] in [0, C - R]: gallons purchased at station i
      y[0..n-1] in {0, 1}    : 1 if stop i is visited, 0 otherwise

    Objective:
      min sum_i (p_i + 1e-6 * off_route_i) * x_i + 1e-4 * sum_i y_i
      Tiny stop tie-breaker prevents split/micro-purchases at equal-price stops
      without distorting true fuel expenditure.
    """
    n = len(candidates)
    if n == 0:
        return [], 0.0

    # Segment fuel consumptions c_0, ..., c_{n-1} and final c_dest
    mileposts = [c.distance_along_route_miles for c in candidates]
    seg_fuel = [fuel_consumed_gallons(mileposts[0], vehicle.mpg)]
    for i in range(1, n):
        seg_fuel.append(fuel_consumed_gallons(mileposts[i] - mileposts[i - 1], vehicle.mpg))
    total_trip_fuel = fuel_consumed_gallons(route_distance_miles, vehicle.mpg)

    prefix_consumed = np.cumsum(seg_fuel)
    max_buy = vehicle.tank_capacity_gallons - vehicle.safety_reserve_gallons

    # Objective coefficients for [x_0..x_{n-1}, y_0..y_{n-1}]
    c_x = np.array(
        [c.price_per_gallon + 1e-6 * c.distance_from_route_miles for c in candidates],
        dtype=float,
    )
    c_y = np.full(n, 1e-4, dtype=float)
    c_obj = np.concatenate([c_x, c_y])

    integrality = np.concatenate([np.zeros(n, dtype=int), np.ones(n, dtype=int)])
    lb = np.zeros(2 * n, dtype=float)
    ub = np.concatenate([np.full(n, max_buy, dtype=float), np.ones(n, dtype=float)])
    bounds = Bounds(lb=lb, ub=ub)

    rows_A: list[np.ndarray] = []
    lb_list: list[float] = []
    ub_list: list[float] = []

    # 1. Arrival fuel >= R at station k (for k = 1..n-1; k=0 already checked in feasibility)
    #    sum_{j=0}^{k-1} x_j >= R - F_0 + prefix_consumed[k]
    for k in range(1, n):
        row = np.zeros(2 * n, dtype=float)
        row[:k] = 1.0
        rows_A.append(row)
        lb_list.append(vehicle.safety_reserve_gallons - vehicle.initial_fuel_gallons + prefix_consumed[k])
        ub_list.append(np.inf)

    # 2. Tank capacity on departure from station k: f_k + x_k <= C
    #    sum_{j=0}^{k} x_j <= C - F_0 + prefix_consumed[k]
    for k in range(n):
        row = np.zeros(2 * n, dtype=float)
        row[: k + 1] = 1.0
        rows_A.append(row)
        lb_list.append(-np.inf)
        ub_list.append(vehicle.tank_capacity_gallons - vehicle.initial_fuel_gallons + prefix_consumed[k])

    # 3. Destination arrival fuel >= R:
    #    sum_{j=0}^{n-1} x_j >= R - F_0 + total_trip_fuel
    dest_row = np.zeros(2 * n, dtype=float)
    dest_row[:n] = 1.0
    rows_A.append(dest_row)
    lb_list.append(vehicle.safety_reserve_gallons - vehicle.initial_fuel_gallons + total_trip_fuel)
    ub_list.append(np.inf)

    # 4. Big-M linking: x_i - max_buy * y_i <= 0
    for i in range(n):
        row = np.zeros(2 * n, dtype=float)
        row[i] = 1.0
        row[n + i] = -max_buy
        rows_A.append(row)
        lb_list.append(-np.inf)
        ub_list.append(0.0)

    A = np.vstack(rows_A)
    constraints = LinearConstraint(A, lb=np.array(lb_list), ub=np.array(ub_list))

    res = milp(c=c_obj, integrality=integrality, bounds=bounds, constraints=constraints)
    if not res.success or res.x is None:
        raise NoFeasibleFuelPlanError(
            "Optimization solver could not find a feasible fuel-stop plan.",
            details={"solver_status": int(res.status), "solver_message": res.message},
        )

    purchases: list[tuple[int, float]] = []
    exact_cost = 0.0
    for i in range(n):
        qty = float(res.x[i])
        if qty > 1e-4:
            purchases.append((i, qty))
            exact_cost += qty * candidates[i].price_per_gallon

    return purchases, exact_cost


def compute_baseline_plan(
    route_distance_miles: float,
    vehicle: VehicleConfig,
    candidates: Sequence[CandidateStation],
) -> tuple[bool, float | None]:
    """Simulate a straightforward 'Fill-When-Needed' feasible baseline under identical rules.

    Rule: Drive until the vehicle cannot reach the next station (or destination) while
    maintaining safety_reserve. Stop at the last reachable station before running low:
    - If a full tank is not needed to finish the trip, buy exact fuel needed for destination.
    - Otherwise fill the tank to capacity.
    """
    needed_total = fuel_consumed_gallons(route_distance_miles, vehicle.mpg)
    if vehicle.initial_fuel_gallons - needed_total >= vehicle.safety_reserve_gallons - 1e-6:
        return True, 0.0
    if not candidates:
        return False, None

    current_mile = 0.0
    current_fuel = vehicle.initial_fuel_gallons
    total_cost = 0.0
    n = len(candidates)

    for i, st in enumerate(candidates):
        dist_to_i = st.distance_along_route_miles - current_mile
        arrival_fuel = current_fuel - fuel_consumed_gallons(dist_to_i, vehicle.mpg)
        if arrival_fuel < vehicle.safety_reserve_gallons - 1e-4:
            return False, None

        next_target_mile = (
            candidates[i + 1].distance_along_route_miles if i + 1 < n else route_distance_miles
        )
        fuel_to_next_target = fuel_consumed_gallons(
            next_target_mile - st.distance_along_route_miles, vehicle.mpg
        )

        # Skip station if we can safely reach the next station / destination without refueling
        if arrival_fuel - fuel_to_next_target >= vehicle.safety_reserve_gallons - 1e-6:
            current_fuel = arrival_fuel
            current_mile = st.distance_along_route_miles
            continue

        # Must refuel at station i
        fuel_to_dest = fuel_consumed_gallons(
            route_distance_miles - st.distance_along_route_miles, vehicle.mpg
        )
        needed_to_dest = max(0.0, fuel_to_dest + vehicle.safety_reserve_gallons - arrival_fuel)
        max_buy = max(0.0, vehicle.tank_capacity_gallons - arrival_fuel)
        buy = min(max_buy, needed_to_dest)

        total_cost += buy * st.price_per_gallon
        current_fuel = arrival_fuel + buy
        current_mile = st.distance_along_route_miles

    final_arrival = current_fuel - fuel_consumed_gallons(
        route_distance_miles - current_mile, vehicle.mpg
    )
    if final_arrival < vehicle.safety_reserve_gallons - 1e-4:
        return False, None

    return True, round(total_cost, 2)


def _explain_stop_selection(
    station: CandidateStation,
    arrival_fuel: float,
    purchase_gallons: float,
    departure_fuel: float,
    tank_capacity: float,
    safety_reserve: float,
    all_candidates: Sequence[CandidateStation],
    candidate_index: int,
    usable_range_miles: float,
) -> str:
    """Generate a transparent explanation grounded in the actual optimization state."""
    # Check prices of reachable stations ahead from this station
    ahead_prices = [
        c.price_per_gallon
        for c in all_candidates[candidate_index + 1 :]
        if c.distance_along_route_miles - station.distance_along_route_miles <= usable_range_miles
    ]
    is_full_tank = abs(departure_fuel - tank_capacity) <= 0.1
    if not ahead_prices:
        return (
            f"Final refueling stop (${station.price_per_gallon:.3f}/gal) at mile "
            f"{station.distance_along_route_miles:.1f}; arrived with {arrival_fuel:.2f} gal "
            f"and purchased {purchase_gallons:.2f} gal to reach destination with "
            f"{safety_reserve:.1f} gal reserve."
        )
    min_ahead = min(ahead_prices)
    if station.price_per_gallon <= min_ahead + 1e-4 and is_full_tank:
        return (
            f"Cheapest reachable fuel (${station.price_per_gallon:.3f}/gal) in the upcoming "
            f"{usable_range_miles:.0f}-mile window (next lowest ahead is ${min_ahead:.3f}/gal); "
            f"filled tank to {departure_fuel:.2f} gal (+{purchase_gallons:.2f} gal) to minimize "
            f"purchases at pricier stations ahead."
        )
    if station.price_per_gallon > min_ahead:
        return (
            f"Reachability bridge / partial-fill stop (${station.price_per_gallon:.3f}/gal): "
            f"arrived with {arrival_fuel:.2f} gal and bought {purchase_gallons:.2f} gal "
            f"(instead of filling up) to reach cheaper fuel ahead (${min_ahead:.3f}/gal)."
        )
    return (
        f"Cost-optimal stop (${station.price_per_gallon:.3f}/gal) at mile "
        f"{station.distance_along_route_miles:.1f}; purchased {purchase_gallons:.2f} gal "
        f"(arrival {arrival_fuel:.2f} gal -> departure {departure_fuel:.2f} gal)."
    )


def optimize_fuel_stops(
    route_distance_miles: float,
    vehicle: VehicleConfig,
    candidates: Sequence[CandidateStation],
) -> OptimizationResult:
    """Run the Route-Aware Fuel Intelligence Engine on route candidates."""
    feasibility = check_route_feasibility(route_distance_miles, vehicle, candidates)
    if not feasibility.feasible:
        if feasibility.reason_code == "NO_STATIONS_IN_CORRIDOR":
            raise NoCandidateStationsError(
                feasibility.reason_message,
                code=feasibility.reason_code,
                details=feasibility.details,
            )
        raise NoFeasibleFuelPlanError(
            feasibility.reason_message,
            code=feasibility.reason_code,
            details=feasibility.details,
        )

    if feasibility.direct_no_stop_possible:
        dest_fuel = round(
            vehicle.initial_fuel_gallons - fuel_consumed_gallons(route_distance_miles, vehicle.mpg),
            4,
        )
        return OptimizationResult(
            status="optimal",
            algorithm="HiGHS MILP (direct route — no refueling required)",
            objective="Minimize total fuel purchase cost subject to tank, reserve, and reachability constraints",
            stations_evaluated=len(candidates),
            stations_selected=0,
            fuel_stops=[],
            total_fuel_purchased_gallons=0.0,
            total_fuel_cost=0.0,
            baseline_strategy="Fill-When-Needed",
            baseline_feasible=True,
            baseline_cost=0.0,
            estimated_savings=0.0,
            destination_arrival_fuel_gallons=dest_fuel,
            explanation=(
                f"Initial fuel ({vehicle.initial_fuel_gallons:.1f} gal) covers the "
                f"{route_distance_miles:.1f}-mile route while maintaining the "
                f"{vehicle.safety_reserve_gallons:.1f}-gal safety reserve; 0 fuel stops needed."
            ),
        )

    selected_pairs, _ = _solve_milp_plan(route_distance_miles, vehicle, candidates)

    # Simulate exact stop-by-stop state and verify constraints independently
    verify_inputs = [
        (
            candidates[idx].distance_along_route_miles,
            round(qty, 4),
            candidates[idx].price_per_gallon,
        )
        for idx, qty in selected_pairs
    ]
    verified = verify_stop_sequence(route_distance_miles, vehicle, verify_inputs)

    fuel_stops: list[OptimizedFuelStop] = []
    curr_mile = 0.0
    curr_fuel = vehicle.initial_fuel_gallons
    for stop_num, (cand_idx, raw_qty) in enumerate(selected_pairs, start=1):
        st = candidates[cand_idx]
        dist_from_prev = st.distance_along_route_miles - curr_mile
        arrival_fuel = curr_fuel - fuel_consumed_gallons(dist_from_prev, vehicle.mpg)
        purchase_gal = round(raw_qty, 4)
        departure_fuel = arrival_fuel + purchase_gal
        purchase_cost = round(purchase_gal * st.price_per_gallon, 2)

        next_mile = (
            candidates[selected_pairs[stop_num][0]].distance_along_route_miles
            if stop_num < len(selected_pairs)
            else route_distance_miles
        )
        dist_to_next = max(0.0, next_mile - st.distance_along_route_miles)
        fuel_to_next = fuel_consumed_gallons(dist_to_next, vehicle.mpg)

        reason = _explain_stop_selection(
            station=st,
            arrival_fuel=arrival_fuel,
            purchase_gallons=purchase_gal,
            departure_fuel=departure_fuel,
            tank_capacity=vehicle.tank_capacity_gallons,
            safety_reserve=vehicle.safety_reserve_gallons,
            all_candidates=candidates,
            candidate_index=cand_idx,
            usable_range_miles=vehicle.usable_range_miles,
        )

        fuel_stops.append(
            OptimizedFuelStop(
                stop_number=stop_num,
                station_id=st.station_id,
                opis_id=st.opis_id,
                station_name=st.name,
                address=st.address,
                city=st.city,
                state=st.state,
                latitude=st.latitude,
                longitude=st.longitude,
                price_per_gallon=round(st.price_per_gallon, 4),
                distance_along_route_miles=st.distance_along_route_miles,
                distance_from_route_miles=st.distance_from_route_miles,
                estimated_detour_miles=round(2.0 * st.distance_from_route_miles, 3),
                arrival_fuel_gallons=round(arrival_fuel, 4),
                purchase_gallons=purchase_gal,
                purchase_cost=purchase_cost,
                departure_fuel_gallons=round(departure_fuel, 4),
                distance_to_next_stop_miles=round(dist_to_next, 3),
                estimated_fuel_consumed_to_next_gallons=round(fuel_to_next, 4),
                geocoding_precision=st.geocoding_precision,
                reason_selected=reason,
            )
        )
        curr_mile = st.distance_along_route_miles
        curr_fuel = departure_fuel

    baseline_feasible, baseline_cost = compute_baseline_plan(
        route_distance_miles, vehicle, candidates
    )
    opt_cost = verified["total_fuel_cost"]
    savings: float | None = None
    if baseline_feasible and baseline_cost is not None:
        # Guard against tiny rounding artifacts
        savings = round(max(0.0, baseline_cost - opt_cost), 2)
        if baseline_cost < opt_cost:
            baseline_cost = opt_cost
            savings = 0.0

    return OptimizationResult(
        status="optimal",
        algorithm="HiGHS MILP (scipy.optimize.milp)",
        objective="Minimize total fuel purchase cost subject to tank, reserve, and reachability constraints",
        stations_evaluated=len(candidates),
        stations_selected=len(fuel_stops),
        fuel_stops=fuel_stops,
        total_fuel_purchased_gallons=verified["total_fuel_purchased_gallons"],
        total_fuel_cost=opt_cost,
        baseline_strategy="Fill-When-Needed",
        baseline_feasible=baseline_feasible,
        baseline_cost=baseline_cost,
        estimated_savings=savings,
        destination_arrival_fuel_gallons=verified["destination_arrival_fuel_gallons"],
        explanation=(
            f"Evaluated {len(candidates)} corridor stations and selected {len(fuel_stops)} "
            f"cost-optimal fuel stop(s) totaling {verified['total_fuel_purchased_gallons']:.2f} gal "
            f"(${opt_cost:.2f})."
        ),
    )
