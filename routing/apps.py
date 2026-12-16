"""App configuration for routing."""

from django.apps import AppConfig


class RoutingConfig(AppConfig):
    """Django app configuration for the FuelRoute routing app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "routing"
