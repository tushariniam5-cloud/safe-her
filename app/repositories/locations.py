from datetime import datetime, timezone

from app.db import get_db


def normalize_captured_at(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("The location timestamp is invalid.")
    try:
        parsed_timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("The location timestamp is invalid.") from error

    if parsed_timestamp.tzinfo is None:
        raise ValueError("The location timestamp must include a timezone.")
    try:
        normalized_timestamp = parsed_timestamp.astimezone(timezone.utc)
    except (OverflowError, ValueError) as error:
        raise ValueError("The location timestamp is invalid.") from error

    if normalized_timestamp > datetime.now(timezone.utc):
        raise ValueError("The location timestamp cannot be in the future.")

    return normalized_timestamp.isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def get_location(user_id):
    return get_db().execute(
        """
        SELECT user_id, latitude, longitude, accuracy_m, captured_at, landmark,
               created_at, updated_at
        FROM user_locations
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()


def save_location(user_id, latitude, longitude, accuracy_m, captured_at):
    captured_at = normalize_captured_at(captured_at)
    db = get_db()
    db.execute(
        """
        INSERT INTO user_locations
            (user_id, latitude, longitude, accuracy_m, captured_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            latitude = excluded.latitude,
            longitude = excluded.longitude,
            accuracy_m = excluded.accuracy_m,
            captured_at = excluded.captured_at,
            updated_at = CURRENT_TIMESTAMP
        """,
        (user_id, latitude, longitude, accuracy_m, captured_at),
    )
    db.commit()
    return get_location(user_id)


def clear_location(user_id):
    db = get_db()
    cursor = db.execute(
        """
        UPDATE user_locations
        SET latitude = NULL,
            longitude = NULL,
            accuracy_m = NULL,
            captured_at = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ? AND latitude IS NOT NULL
        """,
        (user_id,),
    )
    db.execute(
        """
        DELETE FROM user_locations
        WHERE user_id = ? AND latitude IS NULL AND landmark = ''
        """,
        (user_id,),
    )
    db.commit()
    return cursor.rowcount == 1


def save_landmark(user_id, landmark):
    db = get_db()
    db.execute(
        """
        INSERT INTO user_locations (user_id, landmark)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            landmark = excluded.landmark,
            updated_at = CURRENT_TIMESTAMP
        """,
        (user_id, landmark),
    )
    db.execute(
        """
        DELETE FROM user_locations
        WHERE user_id = ? AND landmark = '' AND latitude IS NULL
        """,
        (user_id,),
    )
    db.commit()
    return get_location(user_id)
