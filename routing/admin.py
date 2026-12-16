"""Django admin registrations for FuelRoute."""

from django.contrib import admin

from routing.models import (
    FuelImportQuarantine,
    FuelStation,
    FuelStopRecommendation,
    GeocodeCache,
    RouteSearch,
)


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = (
        "opis_id",
        "name",
        "city",
        "state",
        "retail_price",
        "geocoding_status",
        "geocoding_precision",
        "is_active",
    )
    list_filter = ("state", "geocoding_status", "geocoding_precision", "is_active")
    search_fields = ("opis_id", "name", "city", "address")


@admin.register(FuelImportQuarantine)
class FuelImportQuarantineAdmin(admin.ModelAdmin):
    list_display = ("import_batch_id", "row_number", "opis_id", "raw_state", "reason_code")
    list_filter = ("reason_code", "raw_state")
    search_fields = ("opis_id", "station_name", "reason_detail")


@admin.register(GeocodeCache)
class GeocodeCacheAdmin(admin.ModelAdmin):
    list_display = ("query_key", "provider", "status", "precision", "state_code", "country_code")
    list_filter = ("provider", "status", "precision")
    search_fields = ("query_key", "formatted_name")


@admin.register(RouteSearch)
class RouteSearchAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "origin_input",
        "destination_input",
        "route_distance_miles",
        "optimization_status",
        "total_estimated_cost",
        "created_at",
    )
    list_filter = ("optimization_status",)


@admin.register(FuelStopRecommendation)
class FuelStopRecommendationAdmin(admin.ModelAdmin):
    list_display = (
        "route_search",
        "stop_order",
        "station",
        "distance_along_route_miles",
        "purchase_gallons",
        "estimated_purchase_cost",
    )
