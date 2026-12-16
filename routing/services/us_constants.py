"""US geographic constants and state validation helpers."""

US_STATE_NAMES: dict[str, str] = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}

US_STATE_CODES: frozenset[str] = frozenset(US_STATE_NAMES.keys())
US_STATE_NAME_TO_CODE: dict[str, str] = {
    name.upper(): code for code, name in US_STATE_NAMES.items()
}

CANADIAN_PROVINCE_CODES: frozenset[str] = frozenset(
    {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
)

# Bounding boxes for US geographic verification (CONUS + AK + HI)
CONUS_BOUNDS = (-125.0, 24.3, -66.8, 49.5)  # min_lon, min_lat, max_lon, max_lat
ALASKA_BOUNDS = (-179.9, 51.0, -129.9, 71.6)
HAWAII_BOUNDS = (-160.5, 18.8, -154.7, 22.4)


def is_within_us_bounds(latitude: float, longitude: float) -> bool:
    """Return True if coordinates fall inside US geographic bounds."""
    for min_lon, min_lat, max_lon, max_lat in (CONUS_BOUNDS, ALASKA_BOUNDS, HAWAII_BOUNDS):
        if min_lon <= longitude <= max_lon and min_lat <= latitude <= max_lat:
            return True
    return False


def normalize_state_code(raw_state: str | None) -> str:
    """Normalize a US state abbreviation or full name to a 2-letter code if possible."""
    if not raw_state:
        return ""
    cleaned = " ".join(raw_state.strip().upper().split())
    if cleaned in US_STATE_CODES:
        return cleaned
    return US_STATE_NAME_TO_CODE.get(cleaned, cleaned)
