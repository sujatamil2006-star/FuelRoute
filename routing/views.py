"""API views for FuelRoute."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.views.generic import TemplateView
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import status, viewsets
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.models import FuelStation, FuelStopRecommendation, RouteSearch
from routing.permissions import PublicAPIPermission
from routing.serializers import (
    FuelStationSerializer,
    RouteOptimizeRequestSerializer,
    RouteOptimizeResponseSerializer,
)
from routing.services.cache_service import build_cache_key, normalize_location_query
from routing.services.fuel_calculator import VehicleConfig
from routing.services.fuel_optimizer import optimize_fuel_stops
from routing.services.map_service import build_map_payload
from routing.services.route_service import RouteService
from routing.services.station_matching import match_stations_to_route


class StationPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


class MapPlannerView(TemplateView):
    """Lightweight OpenStreetMap + Leaflet route and fuel-stop visualizer."""

    template_name = "routing/map.html"


class HealthCheckView(APIView):
    """Service health and dataset readiness endpoint."""

    permission_classes = [PublicAPIPermission]

    @extend_schema(summary="Health Check", description="Verify database connectivity and dataset readiness.")
    def get(self, _request) -> Response:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()

        total_stations = FuelStation.objects.filter(is_active=True).count()
        matched_stations = FuelStation.objects.filter(
            is_active=True,
            geocoding_status=FuelStation.GeocodingStatus.MATCHED,
        ).count()
        return Response(
            {
                "status": "ok",
                "database": "connected",
                "stations": {
                    "active": total_stations,
                    "geocoded_matched": matched_stations,
                },
                "services": {
                    "routing_provider": "osrm",
                    "geocoding_providers": ["us_census", "nominatim"],
                },
            }
        )


class FuelStationViewSet(viewsets.ReadOnlyModelViewSet):
    """List and retrieve normalized US fuel stations."""

    serializer_class = FuelStationSerializer
    pagination_class = StationPagination
    permission_classes = [PublicAPIPermission]

    def get_queryset(self):
        qs = FuelStation.objects.filter(is_active=True)
        params = self.request.query_params

        state = params.get("state")
        if state:
            qs = qs.filter(state__iexact=state.strip())

        city = params.get("city")
        if city:
            qs = qs.filter(city__icontains=city.strip())

        geo_status = params.get("geocoding_status")
        if geo_status:
            qs = qs.filter(geocoding_status=geo_status.strip())

        min_price = params.get("min_price")
        if min_price:
            try:
                qs = qs.filter(retail_price__gte=Decimal(min_price))
            except Exception:
                pass

        max_price = params.get("max_price")
        if max_price:
            try:
                qs = qs.filter(retail_price__lte=Decimal(max_price))
            except Exception:
                pass

        search = params.get("search")
        if search:
            q = search.strip()
            qs = qs.filter(
                Q(name__icontains=q)
                | Q(address__icontains=q)
                | Q(city__icontains=q)
                | Q(opis_id__iexact=q)
            )

        ordering = params.get("ordering")
        allowed_orderings = {
            "retail_price",
            "-retail_price",
            "name",
            "-name",
            "state",
            "-state",
            "city",
            "-city",
        }
        if ordering in allowed_orderings:
            qs = qs.order_by(ordering, "id")
        return qs

    @extend_schema(
        summary="List US Fuel Stations",
        parameters=[
            OpenApiParameter("state", str, description="Filter by 2-letter US state code (e.g. TX)"),
            OpenApiParameter("city", str, description="Filter by city name (partial match)"),
            OpenApiParameter("geocoding_status", str, description="Filter by geocoding status"),
            OpenApiParameter("min_price", float, description="Minimum retail price per gallon"),
            OpenApiParameter("max_price", float, description="Maximum retail price per gallon"),
            OpenApiParameter("search", str, description="Search station name, address, city, or OPIS ID"),
            OpenApiParameter(
                "ordering",
                str,
                description="Sort field: retail_price, -retail_price, name, state, city",
            ),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


class RouteOptimizeView(APIView):
    """Calculate a US driving route and optimize fuel stops along the route corridor."""

    permission_classes = [PublicAPIPermission]

    def get_route_service(self) -> RouteService:
        return RouteService()

    @extend_schema(
        summary="Optimize Fuel Stops for a US Route",
        request=RouteOptimizeRequestSerializer,
        responses={200: RouteOptimizeResponseSerializer},
        examples=[
            OpenApiExample(
                "Dallas to Houston",
                value={
                    "start_location": "Dallas, TX",
                    "finish_location": "Houston, TX",
                    "vehicle": {
                        "mpg": 10,
                        "tank_capacity_gallons": 50,
                        "initial_fuel_gallons": 50,
                        "safety_reserve_gallons": 3,
                    },
                    "route_corridor_miles": 10,
                },
                request_only=True,
            )
        ],
    )
    def post(self, request) -> Response:
        req_ser = RouteOptimizeRequestSerializer(data=request.data)
        req_ser.is_valid(raise_exception=True)
        validated = req_ser.validated_data

        v_data = validated["vehicle"]
        vehicle = VehicleConfig(
            mpg=v_data["mpg"],
            tank_capacity_gallons=v_data["tank_capacity_gallons"],
            initial_fuel_gallons=v_data["initial_fuel_gallons"],
            safety_reserve_gallons=v_data["safety_reserve_gallons"],
        )
        corridor_miles = validated["route_corridor_miles"]

        route_service = self.get_route_service()
        route = route_service.get_route(
            validated["start_location"],
            validated["finish_location"],
        )

        candidates = match_stations_to_route(
            route.geometry,
            route.distance_miles,
            corridor_miles=corridor_miles,
        )

        optimization = optimize_fuel_stops(
            route.distance_miles,
            vehicle,
            candidates,
        )

        cache_key = build_cache_key(
            "route_search",
            {
                "origin": normalize_location_query(route.origin_input),
                "destination": normalize_location_query(route.destination_input),
                "vehicle": vehicle.to_dict(),
                "corridor_miles": corridor_miles,
            },
        )

        with transaction.atomic():
            search_record = RouteSearch.objects.create(
                origin_input=route.origin_input,
                destination_input=route.destination_input,
                origin_resolved=route.origin_resolved,
                destination_resolved=route.destination_resolved,
                route_distance_miles=route.distance_miles,
                route_duration_minutes=route.duration_minutes,
                route_geometry=route.geometry,
                cache_key=cache_key,
                vehicle_config=vehicle.to_dict(),
                optimization_status=optimization.status,
                total_estimated_cost=Decimal(str(optimization.total_fuel_cost)),
                baseline_estimated_cost=(
                    Decimal(str(optimization.baseline_cost))
                    if optimization.baseline_cost is not None
                    else None
                ),
                estimated_savings=(
                    Decimal(str(optimization.estimated_savings))
                    if optimization.estimated_savings is not None
                    else None
                ),
                stations_evaluated=optimization.stations_evaluated,
            )

            if optimization.fuel_stops:
                stop_rows = [
                    FuelStopRecommendation(
                        route_search=search_record,
                        station_id=stop.station_id,
                        stop_order=stop.stop_number,
                        distance_along_route_miles=stop.distance_along_route_miles,
                        distance_from_route_miles=stop.distance_from_route_miles,
                        arrival_fuel_gallons=stop.arrival_fuel_gallons,
                        purchase_gallons=stop.purchase_gallons,
                        price_per_gallon=Decimal(str(stop.price_per_gallon)),
                        estimated_purchase_cost=Decimal(str(stop.purchase_cost)),
                        departure_fuel_gallons=stop.departure_fuel_gallons,
                        reason_selected=stop.reason_selected,
                    )
                    for stop in optimization.fuel_stops
                ]
                FuelStopRecommendation.objects.bulk_create(stop_rows)

        map_payload = build_map_payload(route, optimization.fuel_stops)

        return Response(
            {
                "status": "success",
                "search_id": search_record.id,
                "route": {
                    "origin": route.origin_input,
                    "origin_resolved": route.origin_resolved,
                    "destination": route.destination_input,
                    "destination_resolved": route.destination_resolved,
                    "distance_miles": route.distance_miles,
                    "duration_minutes": route.duration_minutes,
                    "corridor_miles": corridor_miles,
                    "cached": route.cached,
                    "external_calls_made": route.external_calls_made,
                    "geometry": route.geometry,
                },
                "vehicle": vehicle.to_dict(),
                "optimization": {
                    "status": optimization.status,
                    "algorithm": optimization.algorithm,
                    "objective": optimization.objective,
                    "stations_evaluated": optimization.stations_evaluated,
                    "stations_selected": optimization.stations_selected,
                    "destination_arrival_fuel_gallons": optimization.destination_arrival_fuel_gallons,
                    "explanation": optimization.explanation,
                },
                "fuel_stops": [stop.to_dict() for stop in optimization.fuel_stops],
                "cost_summary": {
                    "total_fuel_purchased_gallons": optimization.total_fuel_purchased_gallons,
                    "total_fuel_cost": optimization.total_fuel_cost,
                    "baseline_strategy": optimization.baseline_strategy,
                    "baseline_feasible": optimization.baseline_feasible,
                    "baseline_cost": optimization.baseline_cost,
                    "estimated_savings": optimization.estimated_savings,
                },
                "map": map_payload,
            },
            status=status.HTTP_200_OK,
        )
