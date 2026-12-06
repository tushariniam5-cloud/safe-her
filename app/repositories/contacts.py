from app.db import get_db


def list_contacts(user_id):
    return get_db().execute(
        """
        SELECT id, user_id, full_name, phone_number, sms_consent,
             sms_consent_at, relationship, created_at, updated_at
        FROM emergency_contacts
        WHERE user_id = ?
        ORDER BY full_name COLLATE NOCASE, id
        """,
        (user_id,),
    ).fetchall()


def get_contact(user_id, contact_id):
    return get_db().execute(
        """
        SELECT id, user_id, full_name, phone_number, sms_consent,
             sms_consent_at, relationship, created_at, updated_at
        FROM emergency_contacts
        WHERE user_id = ? AND id = ?
        """,
        (user_id, contact_id),
    ).fetchone()


def create_contact(
    user_id, full_name, phone_number, relationship, sms_consent=False
):
    db = get_db()
    cursor = db.execute(
        """
        INSERT INTO emergency_contacts
            (user_id, full_name, phone_number, sms_consent,
             sms_consent_at, relationship)
        VALUES (?, ?, ?, ?, CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END, ?)
        """,
        (
            user_id,
            full_name,
            phone_number,
            1 if sms_consent else 0,
            1 if sms_consent else 0,
            relationship,
        ),
    )
    db.commit()
    return cursor.lastrowid


def update_contact(
    user_id, contact_id, full_name, phone_number, relationship, sms_consent=False
):
    db = get_db()
    cursor = db.execute(
        """
        UPDATE emergency_contacts
        SET full_name = ?,
            phone_number = ?,
            relationship = ?,
            sms_consent = CASE WHEN phone_number <> ? THEN 0 ELSE ? END,
            sms_consent_at = CASE
                WHEN phone_number <> ? OR ? = 0 THEN NULL
                WHEN sms_consent = 0 THEN CURRENT_TIMESTAMP
                ELSE sms_consent_at
            END,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ? AND id = ?
        """,
        (
            full_name,
            phone_number,
            relationship,
            phone_number,
            1 if sms_consent else 0,
            phone_number,
            1 if sms_consent else 0,
            user_id,
            contact_id,
        ),
    )
    db.commit()
    return cursor.rowcount == 1


def delete_contact(user_id, contact_id):
    db = get_db()
    cursor = db.execute(
        "DELETE FROM emergency_contacts WHERE user_id = ? AND id = ?",
        (user_id, contact_id),
    )
    db.commit()
    return cursor.rowcount == 1
