from app.db import get_db
from app.repositories import emergency_event_notifications


def create_or_get_event(
    user_id, event_type, trigger_reason, idempotency_key, location
):
    db = get_db()
    try:
        cursor = db.execute(
            """
            INSERT INTO emergency_events
                (user_id, event_type, trigger_reason, test_mode, idempotency_key,
                 location_latitude, location_longitude, location_timestamp,
                 location_source)
            VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
            ON CONFLICT(idempotency_key) DO NOTHING
            """,
            (
                user_id,
                event_type,
                trigger_reason,
                idempotency_key,
                location["latitude"],
                location["longitude"],
                location["timestamp"],
                location["source"],
            ),
        )
        event = db.execute(
            """
            SELECT id, user_id, event_type, trigger_reason, test_mode,
                   created_at, idempotency_key, location_latitude,
                   location_longitude, location_timestamp, location_source
            FROM emergency_events
            WHERE idempotency_key = ?
            """,
            (idempotency_key,),
        ).fetchone()
        if event is None:
            raise RuntimeError("Emergency event was not available after insert.")

        created = cursor.rowcount == 1
        if event["user_id"] == user_id:
            deliveries = emergency_event_notifications.list_for_event(
                db, user_id, event["id"]
            )
        else:
            deliveries = ()

        db.commit()
    except Exception:
        db.rollback()
        raise

    return event, created, deliveries


def get_event(db, user_id, event_id):
    return db.execute(
        """
        SELECT id, user_id, event_type, trigger_reason, test_mode, created_at,
               idempotency_key, location_latitude, location_longitude,
               location_timestamp, location_source
        FROM emergency_events
        WHERE user_id = ? AND id = ?
        """,
        (user_id, event_id),
    ).fetchone()


def list_for_user(db, user_id):
    rows = db.execute(
        """
        SELECT e.id, e.user_id, e.event_type, e.trigger_reason, e.test_mode,
               e.created_at, e.location_source, e.location_timestamp,
               d.id AS notification_id, d.notification_type,
               d.delivery_status, d.provider_name, d.recipient_phone
        FROM emergency_events AS e
        LEFT JOIN emergency_notification_deliveries AS d
          ON d.emergency_event_id = e.id AND d.user_id = e.user_id
        WHERE e.user_id = ?
        ORDER BY e.created_at DESC, e.id DESC, d.id
        """,
        (user_id,),
    ).fetchall()

    events = []
    events_by_id = {}
    for row in rows:
        event = events_by_id.get(row["id"])
        if event is None:
            event = {
                "id": row["id"],
                "event_type": row["event_type"],
                "trigger_reason": row["trigger_reason"],
                "test_mode": row["test_mode"],
                "created_at": row["created_at"],
                "location_source": row["location_source"],
                "location_timestamp": row["location_timestamp"],
                "notifications": [],
            }
            events.append(event)
            events_by_id[event["id"]] = event

        if row["notification_id"] is not None:
            event["notifications"].append(
                {
                    "notification_type": row["notification_type"],
                    "delivery_status": row["delivery_status"],
                    "provider_name": row["provider_name"],
                    "recipient_phone": row["recipient_phone"],
                }
            )

    return events
