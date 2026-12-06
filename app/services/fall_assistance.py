import re
from datetime import datetime, timezone

from app.repositories import fall_assistance_history

_TRIGGER_TYPES = frozenset(("sensor", "manual"))
_CONFIRMATION_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class FallAssistanceValidationError(ValueError):
    pass


class FallAssistanceConflictError(ValueError):
    pass


def record_confirmation(user_id, confirmation_key, trigger_type):
    if not isinstance(trigger_type, str) or trigger_type not in _TRIGGER_TYPES:
        raise FallAssistanceValidationError("Unsupported confirmation trigger.")
    if (
        not isinstance(confirmation_key, str)
        or not _CONFIRMATION_KEY_PATTERN.fullmatch(confirmation_key)
    ):
        raise FallAssistanceValidationError("Invalid confirmation identifier.")

    record, created = fall_assistance_history.create_or_get_confirmation(
        user_id, confirmation_key, trigger_type
    )
    if record["trigger_type"] != trigger_type:
        raise FallAssistanceConflictError(
            "The confirmation identifier was already used for another trigger."
        )
    return _serialize_record(record), created


def list_user_history(user_id):
    return [
        _serialize_record(record)
        for record in fall_assistance_history.list_for_user(user_id)
    ]


def _serialize_record(record):
    timestamp = datetime.fromisoformat(record["created_at"]).replace(
        tzinfo=timezone.utc
    )
    return {
        "id": record["id"],
        "created_at": record["created_at"],
        "created_at_iso": timestamp.isoformat().replace("+00:00", "Z"),
        "trigger_type": record["trigger_type"],
        "confirmation_status": record["confirmation_status"],
        "delivery_status": record["delivery_status"],
    }
