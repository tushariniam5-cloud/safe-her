def claim_delivery_for_processing(
    db, user_id, event_id, contact, provider_name
):
    db.execute(
        """
        INSERT INTO emergency_notification_deliveries
            (user_id, emergency_event_id, contact_id,
             notification_type, delivery_status, provider_name,
             recipient_phone)
        VALUES (?, ?, ?, 'sms', 'pending', 'none', ?)
        ON CONFLICT(emergency_event_id, contact_id) DO NOTHING
        """,
        (user_id, event_id, contact["id"], contact["phone_number"]),
    )
    row = db.execute(
        """
        SELECT id
        FROM emergency_notification_deliveries
        WHERE user_id = ? AND emergency_event_id = ? AND contact_id = ?
        """,
        (user_id, event_id, contact["id"]),
    ).fetchone()
    if row is None:
        raise RuntimeError("Emergency notification delivery was unavailable.")

    cursor = db.execute(
        """
        UPDATE emergency_notification_deliveries
        SET delivery_status = 'in_flight',
            provider_name = ?,
            provider_message_id = NULL,
            recipient_phone = ?,
            error_message = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ? AND emergency_event_id = ? AND contact_id = ?
                    AND (
                            delivery_status = 'pending'
                            OR (delivery_status = 'failed' AND provider_message_id IS NULL)
                    )
        """,
        (
            provider_name,
            contact["phone_number"],
            user_id,
            event_id,
            contact["id"],
        ),
    )
    db.commit()
    return row["id"], cursor.rowcount == 1


def update_delivery(
    db,
    user_id,
    event_id,
    contact_id,
    status,
    provider_name,
    provider_message_id=None,
    recipient_phone=None,
    error_message=None,
    expected_status="in_flight",
):
    statement = """
        UPDATE emergency_notification_deliveries
        SET delivery_status = ?,
            provider_name = ?,
            provider_message_id = ?,
            recipient_phone = ?,
            error_message = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ? AND emergency_event_id = ? AND contact_id = ?
    """
    params = (
        status,
        provider_name,
        provider_message_id,
        recipient_phone,
        error_message,
        user_id,
        event_id,
        contact_id,
    )
    if expected_status is not None:
        statement += " AND delivery_status = ?"
        params += (expected_status,)
    db.execute(statement, params)
    db.commit()


def get_by_provider_message_id(db, provider_name, provider_message_id):
    return db.execute(
        """
        SELECT id, delivery_status, provider_name, provider_message_id,
               error_message
        FROM emergency_notification_deliveries
        WHERE provider_name = ? AND provider_message_id = ?
        """,
        (provider_name, provider_message_id),
    ).fetchone()


def apply_authenticated_status_callback(
    db,
    provider_name,
    provider_message_id,
    status,
    error_message=None,
    delivery_id=None,
):
    if delivery_id is None:
        row = get_by_provider_message_id(
            db, provider_name, provider_message_id
        )
    else:
        row = db.execute(
            """
            SELECT id, delivery_status, provider_name, provider_message_id,
                   error_message
            FROM emergency_notification_deliveries
            WHERE id = ?
            """,
            (delivery_id,),
        ).fetchone()
    if row is None:
        return None

    if row["provider_message_id"] not in (None, provider_message_id):
        return False

    if delivery_id is not None:
        existing_sid = get_by_provider_message_id(
            db, provider_name, provider_message_id
        )
        if existing_sid is not None and existing_sid["id"] != row["id"]:
            return False

    current_status = row["delivery_status"]
    if current_status in {"delivered", "failed"}:
        return False

    if status == "failed":
        next_status = "failed"
    elif status == "delivered":
        next_status = "delivered"
    else:
        next_status = "submitted"

    if current_status == next_status and (
        delivery_id is None
        or row["provider_message_id"] == provider_message_id
    ) and (
        status != "failed"
        or row["error_message"] == error_message
    ):
        return False

    if delivery_id is None:
        cursor = db.execute(
            """
            UPDATE emergency_notification_deliveries
            SET delivery_status = ?,
                error_message = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND delivery_status = ?
            """,
            (next_status, error_message, row["id"], current_status),
        )
    else:
        cursor = db.execute(
            """
            UPDATE emergency_notification_deliveries
            SET delivery_status = ?,
                provider_name = ?,
                provider_message_id = COALESCE(provider_message_id, ?),
                error_message = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND delivery_status = ?
              AND (provider_message_id IS NULL OR provider_message_id = ?)
            """,
            (
                next_status,
                provider_name,
                provider_message_id,
                error_message,
                row["id"],
                current_status,
                provider_message_id,
            ),
        )
    db.commit()
    if cursor.rowcount != 1:
        return False
    return True


def list_for_event(db, user_id, event_id):
    return db.execute(
        """
        SELECT d.id, d.emergency_event_id, d.contact_id,
               d.notification_type, d.delivery_status, d.created_at,
               d.provider_name, d.provider_message_id,
               d.recipient_phone, d.error_message,
               c.full_name, c.phone_number
        FROM emergency_notification_deliveries AS d
        JOIN emergency_events AS e
          ON e.id = d.emergency_event_id AND e.user_id = d.user_id
        JOIN emergency_contacts AS c
          ON c.id = d.contact_id AND c.user_id = d.user_id
        WHERE d.user_id = ? AND e.user_id = ? AND c.user_id = ?
          AND d.emergency_event_id = ?
        ORDER BY c.full_name COLLATE NOCASE, c.id
        """,
        (user_id, user_id, user_id, event_id),
    ).fetchall()
