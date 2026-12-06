from flask import Blueprint, current_app, jsonify, request, session

from app.authentication.csrf import validate_csrf_token
from app.db import get_db
from app.repositories.emergency_event_notifications import (
    apply_authenticated_status_callback,
)
from app.services.emergency_events import (
    EmergencyEventConflictError,
    EmergencyEventValidationError,
    record_test_mode_event,
)
from app.services.location import get_saved_location_status
from app.services.profile import get_profile
from app.services.sms import (
    build_twilio_callback_url,
    map_twilio_callback_status,
    validate_twilio_callback_signature,
)

blueprint = Blueprint("api_v1_routes", __name__)


@blueprint.get("/health")
def health():
    return jsonify(status="ok")


@blueprint.get("/location/status")
def saved_location_status():
    user_id = session.get("user_id")
    if user_id is None:
        return jsonify(error="authentication_required"), 401
    if get_profile(user_id) is None:
        session.clear()
        return jsonify(error="authentication_required"), 401
    if not validate_csrf_token(request.headers.get("X-CSRF-Token", "")):
        return jsonify(error="csrf_validation_failed"), 400

    status = get_saved_location_status(user_id)
    response = jsonify(timestamp=status["timestamp"], fresh=status["fresh"])
    response.headers["Cache-Control"] = "no-store"
    return response


@blueprint.post("/emergency-events")
def create_emergency_event():
    user_id = session.get("user_id")
    if user_id is None:
        return jsonify(error="authentication_required"), 401
    if get_profile(user_id) is None:
        session.clear()
        return jsonify(error="authentication_required"), 401
    if not validate_csrf_token(request.headers.get("X-CSRF-Token", "")):
        return jsonify(error="csrf_validation_failed"), 400

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="a JSON object is required"), 400

    try:
        event, created, notifications = record_test_mode_event(
            user_id,
            payload.get("event_type"),
            payload.get("trigger_reason"),
            payload.get("idempotency_key"),
            payload.get("location"),
        )
    except EmergencyEventValidationError as error:
        return jsonify(error=str(error)), 400
    except EmergencyEventConflictError as error:
        return jsonify(error=str(error)), 409

    return jsonify(
        event_id=event["id"],
        event_type=event["event_type"],
        trigger_reason=event["trigger_reason"],
        test_mode=bool(event["test_mode"]),
        created_at=event["created_at"],
        idempotent=not created,
        location={
            "latitude": event["location_latitude"],
            "longitude": event["location_longitude"],
            "timestamp": event["location_timestamp"],
            "source": event["location_source"],
        },
        notifications=notifications,
    ), (201 if created else 200)


@blueprint.post("/sms/twilio/status")
def twilio_sms_status_callback():
    configured_callback_url = str(
        current_app.config.get("SMS_STATUS_CALLBACK_URL", "")
    ).strip()
    auth_token = str(
        current_app.config.get("SMS_TWILIO_AUTH_TOKEN", "")
    ).strip()
    signature = request.headers.get("X-Twilio-Signature", "")

    if not configured_callback_url or not auth_token:
        return jsonify(error="sms_callback_not_configured"), 503

    delivery_ids = request.args.getlist("delivery_id")
    if len(delivery_ids) > 1:
        return jsonify(error="invalid_twilio_callback_payload"), 400
    delivery_id = None
    if delivery_ids:
        if not delivery_ids[0].isdigit() or int(delivery_ids[0]) < 1:
            return jsonify(error="invalid_twilio_callback_payload"), 400
        delivery_id = int(delivery_ids[0])
        callback_url = build_twilio_callback_url(
            configured_callback_url, delivery_id
        )
    else:
        callback_url = configured_callback_url

    if not validate_twilio_callback_signature(
        callback_url,
        auth_token,
        signature,
        request.form,
    ):
        return jsonify(error="invalid_twilio_signature"), 403

    provider_message_id = request.form.get("MessageSid", "").strip()
    message_status = request.form.get("MessageStatus", "").strip()
    if not provider_message_id or not message_status:
        return jsonify(error="invalid_twilio_callback_payload"), 400

    next_status, status_error = map_twilio_callback_status(message_status)
    error_code = request.form.get("ErrorCode", "").strip()
    if status_error and error_code:
        status_error = f"{status_error}:{error_code}"

    db = get_db()
    updated = apply_authenticated_status_callback(
        db,
        "twilio",
        provider_message_id,
        next_status,
        error_message=status_error,
        delivery_id=delivery_id,
    )
    if updated is None:
        return jsonify(error="unknown_provider_message_id"), 404
    return jsonify(updated=bool(updated)), 200
