import sqlite3

from app.db import get_db


def create_user(full_name, email, password_hash):
    db = get_db()
    try:
        cursor = db.execute(
            """
            INSERT INTO users (full_name, email, password_hash)
            VALUES (?, ?, ?)
            """,
            (full_name, email, password_hash),
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return None
    return cursor.lastrowid


def get_user_by_email(email):
    return get_db().execute(
        """
        SELECT id, full_name, email, password_hash
        FROM users
        WHERE email = ?
        """,
        (email,),
    ).fetchone()


def get_auth_user_by_id(user_id):
    return get_db().execute(
        "SELECT id, password_hash FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()


def get_user_by_id(user_id):
    return get_db().execute(
        """
        SELECT id, full_name, email, phone_number, city, profile_picture
        FROM users
        WHERE id = ?
        """,
        (user_id,),
    ).fetchone()


def update_profile(user_id, full_name, phone_number, city, profile_picture=None):
    db = get_db()
    cursor = db.execute(
        """
        UPDATE users
        SET full_name = ?,
            phone_number = ?,
            city = ?,
            profile_picture = COALESCE(?, profile_picture)
        WHERE id = ?
        """,
        (full_name, phone_number, city, profile_picture, user_id),
    )
    db.commit()
    return cursor.rowcount == 1


def update_password_hash(user_id, password_hash):
    db = get_db()
    cursor = db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (password_hash, user_id),
    )
    db.commit()
    return cursor.rowcount == 1
