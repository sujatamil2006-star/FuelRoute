"""Custom domain exceptions and DRF exception handler for FuelRoute."""

from typing import Any

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


class FuelRouteError(Exception):
    """Base domain exception with structured API error metadata."""

    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "FUELROUTE_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.error_code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details or {}


class ValidationError(FuelRouteError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "VALIDATION_ERROR"


class LocationValidationError(FuelRouteError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "INVALID_LOCATION"


class GeocodingServiceError(FuelRouteError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "GEOCODING_SERVICE_ERROR"


class RoutingServiceError(FuelRouteError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "ROUTING_SERVICE_ERROR"


class NoCandidateStationsError(FuelRouteError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "NO_STATIONS_IN_CORRIDOR"


class NoFeasibleFuelPlanError(FuelRouteError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "NO_FEASIBLE_FUEL_PLAN"


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Return consistent JSON error envelopes without leaking internals."""
    if isinstance(exc, FuelRouteError):
        return Response(
            {
                "status": "error",
                "code": exc.error_code,
                "message": exc.message,
                "details": exc.details,
            },
            status=exc.status_code,
        )

    response = exception_handler(exc, context)
    if response is not None:
        detail = response.data
        message = "Request validation failed."
        if isinstance(detail, dict) and "detail" in detail:
            message = str(detail["detail"])
        return Response(
            {
                "status": "error",
                "code": "INVALID_REQUEST" if response.status_code == 400 else "API_ERROR",
                "message": message,
                "details": detail if isinstance(detail, dict) else {"errors": detail},
            },
            status=response.status_code,
        )
    return None
