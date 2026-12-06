from app.db import get_db


def create_or_get_confirmation(user_id, confirmation_key, trigger_type):
    db = get_db()
    try:
        cursor = db.execute(
            """
            INSERT INTO fall_assistance_history
                (user_id, confirmation_key, trigger_type)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, confirmation_key) DO NOTHING
            """,
            (user_id, confirmation_key, trigger_type),
        )
        record = db.execute(
            """
            SELECT id, user_id, created_at, trigger_type,
                   confirmation_status, delivery_status, confirmation_key
            FROM fall_assistance_history
            WHERE user_id = ? AND confirmation_key = ?
            """,
            (user_id, confirmation_key),
        ).fetchone()
        if record is None:
            raise RuntimeError(
                "Fall Assistance confirmation was unavailable after insert."
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return record, cursor.rowcount == 1


def list_for_user(user_id):
    return get_db().execute(
        """
        SELECT id, created_at, trigger_type, confirmation_status,
               delivery_status
        FROM fall_assistance_history
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (user_id,),
    ).fetchall()
