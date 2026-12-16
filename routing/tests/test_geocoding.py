"""Tests for geocoding validation, caching, and CSV station import."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from routing.exceptions import LocationValidationError
from routing.models import FuelImportQuarantine, FuelStation
from routing.services.geocoding import (
    GeocodeResult,
    LocationGeocodingService,
    looks_like_street_address,
)
from routing.services.station_importer import import_stations_from_csv


@pytest.mark.django_db
def test_location_geocoding_rejects_non_us_and_caches_us_results():
    mock_census = MagicMock()
    mock_nom = MagicMock()
    mock_gaz = MagicMock()
    mock_gaz.gazetteer_path = Path("nonexistent_gaz.txt")

    mock_nom.geocode.return_value = GeocodeResult(
        query="Dallas, TX",
        matched=True,
        latitude=32.7767,
        longitude=-96.7970,
        source="nominatim",
        precision="city_centroid",
        country_code="US",
        state_code="TX",
        formatted_name="Dallas, Texas, United States",
    )

    service = LocationGeocodingService(
        census_geocoder=mock_census,
        nominatim_geocoder=mock_nom,
        gazetteer=mock_gaz,
    )

    # First call hits mocked Nominatim
    res1 = service.geocode_us_location("Dallas, TX")
    assert res1.matched is True
    assert res1.country_code == "US"
    assert mock_nom.geocode.call_count == 1

    # Second call uses cache (no extra external call)
    res2 = service.geocode_us_location("  dallas,   tx ")
    assert res2.latitude == pytest.approx(32.7767)
    assert mock_nom.geocode.call_count == 1

    # Non-US location rejected without calling external APIs
    with pytest.raises(LocationValidationError):
        service.geocode_us_location("Toronto, ON")
    with pytest.raises(LocationValidationError):
        service.geocode_us_location("London, UK")


def test_looks_like_street_address():
    assert looks_like_street_address("1323 E MAIN ST") is True
    assert looks_like_street_address("I-44, EXIT 283 & US-69") is False
    assert looks_like_street_address("1-40 EXIT 77") is False
    assert looks_like_street_address("34 MILE WEST OF EXIT 11") is False


@pytest.mark.django_db
def test_csv_importer_deduplicates_and_quarantines_invalid_and_canadian_rows(tmp_path: Path):
    csv_file = tmp_path / "sample.csv"
    csv_file.write_text(
        "\n".join(
            [
                "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price",
                "10,STATION A,I-10 EXIT 1,Dallas,TX,100,3.499",
                "10,STATION A ALT,I-10 EXIT 1,Dallas,TX,100,3.299",
                "10,STATION A ALT,I-10 EXIT 1,Dallas,TX,100,3.299",
                "20,CANADIAN STOP,HWY 1,Calgary,AB,200,3.999",
                "30,BAD PRICE STOP,I-20 EXIT 5,Austin,TX,300,-1.50",
            ]
        ),
        encoding="utf-8",
    )
    report_path = tmp_path / "report.json"
    summary = import_stations_from_csv(csv_file, report_path=report_path)

    assert summary.total_rows_read == 5
    assert summary.unique_us_stations == 1
    assert FuelStation.objects.count() == 1
    station = FuelStation.objects.get(opis_id="10")
    assert float(station.retail_price) == pytest.approx(3.299)
    assert FuelImportQuarantine.objects.count() == 4
    assert report_path.exists()
