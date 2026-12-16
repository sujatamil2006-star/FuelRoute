# FuelRoute — Optimization & Fuel Intelligence Algorithm

## 1. Problem Formulation

Given a driving route of total length $D$ miles and $n$ valid corridor fuel stations ordered by route milepost:

$$0 \le d_0 \le d_1 \le \dots \le d_{n-1} \le D$$

with retail fuel prices $p_0, \dots, p_{n-1} > 0$ (\$/gal) and vehicle configuration:
- Fuel efficiency $\text{MPG} > 0$
- Tank capacity $C > 0$ (default 50 gal → 500-mile max range at 10 MPG)
- Initial fuel $F_0 \in [0, C]$ (default 50 gal; never assumes an unrequested fill-up at origin)
- Safety reserve $R \in [0, C)$ (default 0 gal; usable range per full tank is $(C - R) \times \text{MPG}$)

Let segment fuel consumptions be:
- $c_0 = \frac{d_0}{\text{MPG}}$
- $c_k = \frac{d_k - d_{k-1}}{\text{MPG}}$ for $k = 1, \dots, n-1$
- $c_{\text{total}} = \frac{D}{\text{MPG}}$

### Decision Variables
- $x_i \in [0, C - R]$: continuous gallons purchased at station $i$
- $y_i \in \{0, 1\}$: binary indicator equal to $1$ if station $i$ is visited ($x_i > 0$)

### Objective Function
$$\min \sum_{i=0}^{n-1} \left(p_i + 10^{-6} \cdot \text{offset}_i\right) x_i + 10^{-4} \sum_{i=0}^{n-1} y_i$$

- The dominant term $\sum p_i x_i$ strictly minimizes actual USD fuel expenditure.
- $10^{-6} \cdot \text{offset}_i$ breaks exact price ties in favor of stations closer to the route centerline.
- $10^{-4} \sum y_i$ is a negligible per-stop tie-breaker (0.01 cents per stop) that eliminates unnecessary split or micro-purchases when consecutive stations have identical prices.

### Constraints
1. **Arrival Fuel Reserve:** For every station $k = 1, \dots, n-1$:
   $$f_k = F_0 - \sum_{j=0}^{k} c_j + \sum_{j=0}^{k-1} x_j \ge R$$
   (Station $0$ reachability $F_0 - c_0 \ge R$ is verified upfront in `feasibility.py`.)
2. **Tank Capacity:** Departure fuel at every station $k = 0, \dots, n-1$ cannot exceed $C$:
   $$f_k + x_k = F_0 - \sum_{j=0}^{k} c_j + \sum_{j=0}^{k} x_j \le C$$
3. **Destination Reachability:**
   $$f_{\text{dest}} = F_0 - \frac{D}{\text{MPG}} + \sum_{j=0}^{n-1} x_j \ge R$$
4. **Stop Linking (Big-M):**
   $$x_i - (C - R) y_i \le 0$$

### Why `scipy.optimize.milp` (HiGHS) Instead of Plain Continuous `linprog`?
While pure cost minimization without fixed stop fees is a Linear Program (LP), continuous LP can split purchases across consecutive equal-price stations or emit negligible numerical dust. Using `scipy.optimize.milp` (backed by the HiGHS solver shipped with SciPy) solves the exact continuous purchase quantities **and** binary stop-selection variables jointly in milliseconds, while preserving global fuel-cost optimality.

## 2. Independent Verification & Feasibility Diagnostics

1. **Pre-Optimization (`feasibility.py`):** Detects insufficient initial fuel, empty corridors, unreachable first stations, inter-station gaps exceeding $(C - R)\cdot \text{MPG}$, and final-leg gaps before calling the solver, returning structured diagnostic codes (`NO_STATIONS_IN_CORRIDOR`, `FIRST_STATION_UNREACHABLE`, `UNREACHABLE_ROUTE_GAP`, `DESTINATION_UNREACHABLE_FROM_LAST_STATION`).
2. **Post-Optimization (`verify_stop_sequence`):** Independently simulates every recommended stop leg-by-leg to assert non-negative fuel, tank capacity bounds, safety reserve compliance, route ordering, and destination reachability.

## 3. Baseline Comparison Strategy

To measure savings fairly, `compute_baseline_plan` runs a deterministic **"Fill-When-Needed"** policy under identical starting fuel, vehicle config, route distance, and candidate stations:
- Skip station $i$ if the vehicle can reach station $i+1$ (or destination) while keeping at least $R$ gallons.
- Otherwise stop at $i$ and purchase up to full tank capacity $C$ (or the exact fuel needed to reach the destination if less than a full tank is required).
- Savings are reported only when both the baseline and optimized plans are feasible under identical assumptions.

## 4. Corridor vs. Road Detour Estimates

- `distance_along_route_miles` is the projected milepost along the OSRM driving polyline, scaled to match OSRM's road distance.
- `distance_from_route_miles` is perpendicular great-circle (Haversine) distance from the route centerline, **not** an actual road detour distance.
- `estimated_detour_miles` (`2 * distance_from_route_miles`) is explicitly labeled as an estimate so external routing calls remain at 1 call per uncached route.
