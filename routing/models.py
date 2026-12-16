"""Database models for FuelRoute."""

from django.db import models


class FuelStation(models.Model):
    """Normalized US fuel station imported from the OPIS dataset."""

    class GeocodingStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        MATCHED = "matched", "Matched"
        UNMATCHED = "unmatched", "Unmatched"
        LOW_CONFIDENCE = "low_confidence", "Low Confidence"

    class GeocodingPrecision(models.TextChoices):
        EXACT_ADDRESS = "exact_address", "Exact Street Address"
        CITY_CENTROID = "city_centroid", "City/Town Centroid"
        HIGHWAY_EXIT = "highway_exit", "Highway Exit / POI"
        UNMATCHED = "unmatched", "Unmatched"

    opis_id = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        help_text="Original OPIS Truckstop ID from the source CSV.",
    )
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=120, db_index=True)
    state = models.CharField(max_length=10, db_index=True)
    rack_id = models.CharField(max_length=32, blank=True, default="")
    retail_price = models.DecimalField(
        max_digits=12,
        decimal_places=8,
        db_index=True,
        help_text="Retail fuel price per gallon in USD.",
    )
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocoding_status = models.CharField(
        max_length=20,
        choices=GeocodingStatus.choices,
        default=GeocodingStatus.PENDING,
        db_index=True,
    )
    geocoding_source = models.CharField(max_length=64, blank=True, default="")
    geocoding_precision = models.CharField(
        max_length=32,
        choices=GeocodingPrecision.choices,
        default=GeocodingPrecision.UNMATCHED,
    )
    geocoding_query = models.CharField(max_length=255, blank=True, default="")
    geocoding_notes = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["state", "city", "name", "opis_id"]
        indexes = [
            models.Index(
                fields=["is_active", "geocoding_status", "latitude", "longitude"],
                name="idx_station_geo_active",
            ),
            models.Index(fields=["state", "city"], name="idx_station_state_city"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) - ${self.retail_price}"

    @property
    def has_valid_coordinates(self) -> bool:
        """Return True if the station is active, matched, and has valid coordinates."""
        return (
            self.is_active
            and self.geocoding_status == self.GeocodingStatus.MATCHED
            and self.latitude is not None
            and self.longitude is not None
        )


class FuelImportQuarantine(models.Model):
    """Audit trail for excluded, invalid, non-US, or consolidated duplicate CSV rows."""

    import_batch_id = models.CharField(max_length=64, db_index=True)
    row_number = models.PositiveIntegerField()
    opis_id = models.CharField(max_length=32, blank=True, default="", db_index=True)
    station_name = models.CharField(max_length=255, blank=True, default="")
    raw_state = models.CharField(max_length=32, blank=True, default="")
    raw_price = models.CharField(max_length=64, blank=True, default="")
    reason_code = models.CharField(max_length=64, db_index=True)
    reason_detail = models.TextField()
    raw_payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "row_number"]
        indexes = [
            models.Index(fields=["import_batch_id", "reason_code"], name="idx_quarantine_batch_reason"),
        ]

    def __str__(self) -> str:
        return f"[{self.reason_code}] Row {self.row_number} (OPIS {self.opis_id})"


class GeocodeCache(models.Model):
    """Persistent geocoding cache for addresses, cities, and route endpoints."""

    query_key = models.CharField(max_length=255, unique=True, db_index=True)
    provider = models.CharField(max_length=64)
    status = models.CharField(max_length=20, db_index=True)
    precision = models.CharField(max_length=32, blank=True, default="")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    country_code = models.CharField(max_length=16, blank=True, default="")
    state_code = models.CharField(max_length=32, blank=True, default="")
    formatted_name = models.CharField(max_length=255, blank=True, default="")
    raw_meta = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.query_key} -> {self.status} ({self.provider})"


class RouteSearch(models.Model):
    """Cached/logged route optimization search request and summary result."""

    origin_input = models.CharField(max_length=255)
    destination_input = models.CharField(max_length=255)
    origin_resolved = models.CharField(max_length=255, blank=True, default="")
    destination_resolved = models.CharField(max_length=255, blank=True, default="")
    route_distance_miles = models.FloatField()
    route_duration_minutes = models.FloatField(null=True, blank=True)
    route_geometry = models.JSONField(default=dict)
    cache_key = models.CharField(max_length=128, db_index=True)
    vehicle_config = models.JSONField(default=dict)
    optimization_status = models.CharField(max_length=32, db_index=True)
    total_estimated_cost = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    baseline_estimated_cost = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    estimated_savings = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    stations_evaluated = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.origin_input} -> {self.destination_input} ({self.optimization_status})"


class FuelStopRecommendation(models.Model):
    """Ordered fuel stop recommendation linked to a RouteSearch and FuelStation."""

    route_search = models.ForeignKey(
        RouteSearch,
        on_delete=models.CASCADE,
        related_name="fuel_stops",
    )
    station = models.ForeignKey(
        FuelStation,
        on_delete=models.PROTECT,
        related_name="recommendations",
    )
    stop_order = models.PositiveIntegerField()
    distance_along_route_miles = models.FloatField()
    distance_from_route_miles = models.FloatField()
    arrival_fuel_gallons = models.FloatField()
    purchase_gallons = models.FloatField()
    price_per_gallon = models.DecimalField(max_digits=12, decimal_places=8)
    estimated_purchase_cost = models.DecimalField(max_digits=12, decimal_places=4)
    departure_fuel_gallons = models.FloatField()
    reason_selected = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["stop_order"]
        unique_together = [("route_search", "stop_order")]

    def __str__(self) -> str:
        return f"Stop #{self.stop_order}: {self.station.name} (${self.estimated_purchase_cost})"
