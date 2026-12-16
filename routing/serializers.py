"""DRF serializers for request validation and structured API responses."""

from __future__ import annotations

from django.conf import settings
from rest_framework import serializers

from routing.models import FuelStation


class VehicleConfigSerializer(serializers.Serializer):
    """Validates vehicle fuel efficiency, tank capacity, initial fuel, and reserve."""

    mpg = serializers.FloatField(
        required=False,
        default=lambda: float(settings.DEFAULT_VEHICLE_MPG),
        min_value=0.1,
        max_value=200.0,
    )
    tank_capacity_gallons = serializers.FloatField(
        required=False,
        default=lambda: float(settings.DEFAULT_TANK_CAPACITY_GALLONS),
        min_value=1.0,
        max_value=500.0,
    )
    initial_fuel_gallons = serializers.FloatField(
        required=False,
        allow_null=True,
        default=None,
        min_value=0.0,
        max_value=500.0,
    )
    safety_reserve_gallons = serializers.FloatField(
        required=False,
        default=lambda: float(settings.DEFAULT_SAFETY_RESERVE_GALLONS),
        min_value=0.0,
        max_value=250.0,
    )

    def validate(self, attrs: dict) -> dict:
        tank = attrs["tank_capacity_gallons"]
        initial = attrs.get("initial_fuel_gallons")
        if initial is None:
            initial = tank
            attrs["initial_fuel_gallons"] = initial
        reserve = attrs["safety_reserve_gallons"]

        if initial > tank:
            raise serializers.ValidationError(
                {"initial_fuel_gallons": "Initial fuel cannot exceed tank_capacity_gallons."}
            )
        if reserve >= tank:
            raise serializers.ValidationError(
                {"safety_reserve_gallons": "Safety reserve must be less than tank_capacity_gallons."}
            )
        return attrs


class RouteOptimizeRequestSerializer(serializers.Serializer):
    """Validates POST /api/v1/routes/optimize/ payloads."""

    start_location = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        help_text="US starting city/state or street address (e.g. 'Dallas, TX').",
    )
    finish_location = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        help_text="US destination city/state or street address (e.g. 'Houston, TX').",
    )
    vehicle = VehicleConfigSerializer(required=False)
    route_corridor_miles = serializers.FloatField(
        required=False,
        default=lambda: float(settings.DEFAULT_CORRIDOR_MILES),
        min_value=0.5,
        max_value=100.0,
        help_text="Half-width search corridor around the route in miles (default 10).",
    )

    def validate(self, attrs: dict) -> dict:
        if "vehicle" not in attrs or attrs["vehicle"] is None:
            v_ser = VehicleConfigSerializer(data={})
            v_ser.is_valid(raise_exception=True)
            attrs["vehicle"] = v_ser.validated_data

        start = " ".join(attrs["start_location"].split())
        finish = " ".join(attrs["finish_location"].split())
        if not start:
            raise serializers.ValidationError({"start_location": "Start location cannot be empty."})
        if not finish:
            raise serializers.ValidationError({"finish_location": "Finish location cannot be empty."})
        if start.lower() == finish.lower():
            raise serializers.ValidationError(
                {"finish_location": "Start and finish locations must be different."}
            )
        attrs["start_location"] = start
        attrs["finish_location"] = finish
        return attrs


class FuelStationSerializer(serializers.ModelSerializer):
    """Serializer for fuel station listing and detail views."""

    retail_price = serializers.FloatField()

    class Meta:
        model = FuelStation
        fields = [
            "id",
            "opis_id",
            "name",
            "address",
            "city",
            "state",
            "rack_id",
            "retail_price",
            "latitude",
            "longitude",
            "geocoding_status",
            "geocoding_source",
            "geocoding_precision",
            "is_active",
            "updated_at",
        ]


class FuelStopResponseSerializer(serializers.Serializer):
    stop_number = serializers.IntegerField()
    station_id = serializers.IntegerField()
    opis_id = serializers.CharField()
    station_name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    price_per_gallon = serializers.FloatField()
    distance_along_route_miles = serializers.FloatField()
    distance_from_route_miles = serializers.FloatField()
    estimated_detour_miles = serializers.FloatField()
    arrival_fuel_gallons = serializers.FloatField()
    purchase_gallons = serializers.FloatField()
    purchase_cost = serializers.FloatField()
    departure_fuel_gallons = serializers.FloatField()
    distance_to_next_stop_miles = serializers.FloatField()
    estimated_fuel_consumed_to_next_gallons = serializers.FloatField()
    geocoding_precision = serializers.CharField()
    reason_selected = serializers.CharField()


class RouteOptimizeResponseSerializer(serializers.Serializer):
    """OpenAPI schema representation of a successful route optimization response."""

    status = serializers.CharField()
    route = serializers.DictField()
    vehicle = serializers.DictField()
    optimization = serializers.DictField()
    fuel_stops = FuelStopResponseSerializer(many=True)
    cost_summary = serializers.DictField()
    map = serializers.DictField()
