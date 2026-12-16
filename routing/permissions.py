"""API permission classes for FuelRoute."""

from rest_framework.permissions import AllowAny

# Public read/optimize access for the assessment API; isolated here for easy auth integration.
PublicAPIPermission = AllowAny
