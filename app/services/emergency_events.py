import re

from app.db import get_db
from app.repositories import emergency_events
from app.repositories.emergency_event_notifications import list_for_event
from app.services.location import (
    LocationValidationError,
    normalize_location_timestamp,
    resolve_sos_location,
)
from app.services.sms import dispatch_emergency_sms

_EVENT_TYPE = "test_mode_emergency"
_TRIGGER_REASONS = frozenset(("confirmation", "timeout", "manual"))
_IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class EmergencyEventValidationError(ValueError):
    pass


class EmergencyEventConflictError(ValueError):
    pass


def record_test_mode_event(
    user_id, event_type, trigger_reason, idempotency_key, location=None
):
    if not isinstance(event_type, str) or event_type != _EVENT_TYPE:
        raise EmergencyEventValidationError("Unsupported emergency event type.")
    if (
        not isinstance(trigger_reason, str)
        or trigger_reason not in _TRIGGER_REASONS
    ):
        raise EmergencyEventValidationError("Unsupported event trigger reason.")
    if (
        not isinstance(idempotency_key, str)
        or not _IDEMPOTENCY_KEY_PATTERN.fullmatch(idempotency_key)
    ):
        raise EmergencyEventValidationError("Invalid idempotency key.")

    resolved_location = resolve_sos_location(user_id, location)
    event, created, deliveries = emergency_events.create_or_get_event(
        user_id,
        _EVENT_TYPE,
        trigger_reason,
        idempotency_key,
        resolved_location,
    )
    if event["user_id"] != user_id:
        raise EmergencyEventConflictError(
            "The idempotency key is already associated with another event."
        )
    if (
        event["event_type"] != _EVENT_TYPE
        or event["trigger_reason"] != trigger_reason
        or event["test_mode"] != 1
    ):
        raise EmergencyEventConflictError(
            "The idempotency key was already used for a different event."
        )
    dispatch_emergency_sms(user_id, event["id"])
    deliveries = list_for_event(get_db(), user_id, event["id"])
    return event, created, [
        {
            "contact_name": delivery["full_name"],
            "masked_phone_number": _mask_phone_number(
                delivery["phone_number"]
            ),
            "notification_type": delivery["notification_type"],
            "delivery_status": delivery["delivery_status"],
            "provider_name": delivery["provider_name"],
            "error_message": delivery["error_message"],
            "created_at": delivery["created_at"],
        }
        for delivery in deliveries
    ]


def list_user_emergency_history(user_id):
    history = emergency_events.list_for_user(get_db(), user_id)
    for event in history:
        if event["location_timestamp"] is not None:
            try:
                event["location_timestamp"] = normalize_location_timestamp(
                    event["location_timestamp"]
                )
            except LocationValidationError:
                event["location_timestamp"] = None
        for notification in event["notifications"]:
            notification["masked_recipient_number"] = _mask_phone_number(
                notification.pop("recipient_phone") or ""
            )
    return history


def _mask_phone_number(phone_number):
    digits = "".join(character for character in phone_number if character.isdigit())
    return f"•••• {digits[-4:]}" if len(digits) >= 4 else "••••"
