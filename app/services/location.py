from datetime import datetime, timedelta, timezone
import math

from app.repositories import locations

MAX_LANDMARK_LENGTH = 200
MAX_ACCURACY_METRES = 20_100_000
SOS_FRESH_LOCATION_MAX_AGE = timedelta(minutes=5)


class LocationValidationError(ValueError):
    pass


def get_saved_location(user_id):
    return locations.get_location(user_id)


def get_saved_location_status(user_id):
    saved_location = get_saved_location(user_id)
    if (
        saved_location is None
        or saved_location["latitude"] is None
        or saved_location["longitude"] is None
        or not saved_location["captured_at"]
    ):
        return {"timestamp": None, "fresh": False}

    try:
        timestamp = normalize_location_timestamp(saved_location["captured_at"])
    except LocationValidationError:
        return {"timestamp": None, "fresh": False}

    captured_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return {
        "timestamp": timestamp,
        "fresh": _is_sos_timestamp_fresh(captured_at),
    }


def resolve_sos_location(user_id, fresh_location=None):
    normalized_fresh_location = _normalize_sos_fresh_location(fresh_location)
    if normalized_fresh_location is not None:
        return normalized_fresh_location

    saved_location = get_saved_location(user_id)
    if (
        saved_location is not None
        and saved_location["latitude"] is not None
        and saved_location["longitude"] is not None
        and saved_location["captured_at"]
    ):
        try:
            timestamp = normalize_location_timestamp(
                saved_location["captured_at"]
            )
        except LocationValidationError:
            pass
        else:
            return {
                "latitude": saved_location["latitude"],
                "longitude": saved_location["longitude"],
                "timestamp": timestamp,
                "source": "saved",
            }

    return {
        "latitude": None,
        "longitude": None,
        "timestamp": None,
        "source": "unavailable",
    }


def save_last_known_location(user_id, latitude, longitude, accuracy_m, captured_at):
    latitude = _parse_number(latitude, "latitude")
    longitude = _parse_number(longitude, "longitude")
    accuracy_m = _parse_number(accuracy_m, "accuracy")

    if not -90 <= latitude <= 90:
        raise LocationValidationError("Latitude must be between -90 and 90.")
    if not -180 <= longitude <= 180:
        raise LocationValidationError("Longitude must be between -180 and 180.")
    if not 0 <= accuracy_m <= MAX_ACCURACY_METRES:
        raise LocationValidationError("Enter a valid location accuracy.")

    normalized_timestamp = normalize_location_timestamp(captured_at)
    return locations.save_location(
        user_id, latitude, longitude, accuracy_m, normalized_timestamp
    )


def clear_last_known_location(user_id):
    return locations.clear_location(user_id)


def save_user_landmark(user_id, landmark):
    if not isinstance(landmark, str):
        raise LocationValidationError("Enter a valid landmark.")
    landmark = landmark.strip()
    if len(landmark) > MAX_LANDMARK_LENGTH:
        raise LocationValidationError(
            f"Landmark must be {MAX_LANDMARK_LENGTH} characters or fewer."
        )
    return locations.save_landmark(user_id, landmark)


def _parse_number(value, field_name):
    try:
        parsed_value = float(value)
    except (TypeError, ValueError) as error:
        raise LocationValidationError(f"Enter a valid {field_name}.") from error
    if not math.isfinite(parsed_value):
        raise LocationValidationError(f"Enter a valid {field_name}.")
    return parsed_value


def _is_sos_timestamp_fresh(captured_at):
    now = datetime.now(timezone.utc)
    return (
        captured_at >= now - SOS_FRESH_LOCATION_MAX_AGE
        and captured_at <= now
    )


def _normalize_sos_fresh_location(location):
    if not isinstance(location, dict):
        return None

    try:
        latitude = _parse_number(location.get("latitude"), "latitude")
        longitude = _parse_number(location.get("longitude"), "longitude")
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            return None

        timestamp = normalize_location_timestamp(location.get("captured_at"))
        captured_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except LocationValidationError:
        return None

    if not _is_sos_timestamp_fresh(captured_at):
        return None

    return {
        "latitude": latitude,
        "longitude": longitude,
        "timestamp": timestamp,
        "source": "fresh",
    }


def normalize_location_timestamp(value):
    try:
        return locations.normalize_captured_at(value)
    except ValueError as error:
        raise LocationValidationError(str(error)) from error
