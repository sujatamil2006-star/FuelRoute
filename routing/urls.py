"""URL routing for FuelRoute v1 API."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from routing.views import FuelStationViewSet, HealthCheckView, RouteOptimizeView

router = DefaultRouter()
router.register("stations", FuelStationViewSet, basename="station")

urlpatterns = [
    path("health/", HealthCheckView.as_view(), name="health"),
    path("routes/optimize/", RouteOptimizeView.as_view(), name="route-optimize"),
    path("", include(router.urls)),
]
