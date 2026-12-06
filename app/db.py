import logging
import os
import sqlite3

from flask import current_app, g

_log = logging.getLogger(__name__)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def init_db():
    schema_path = os.path.join(
        os.path.dirname(current_app.root_path), "database", "schema.sql"
    )
    with open(schema_path, encoding="utf-8") as schema_file:
        db = get_db()
        db.executescript(schema_file.read())

    _migrate_manual_sos_trigger(db)
    _migrate_emergency_event_location(db)

    columns = {
        row["name"] for row in db.execute("PRAGMA table_info(users)").fetchall()
    }
    migrations = {
        "phone_number": "TEXT NOT NULL DEFAULT ''",
        "city": "TEXT NOT NULL DEFAULT ''",
        "profile_picture": "TEXT",
    }
    for column, definition in migrations.items():
        if column not in columns:
            db.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
    _migrate_emergency_contact_consent(db)
    _migrate_notification_delivery_states(db)
    _migrate_unique_provider_message_ids(db)
    _migrate_fall_assistance_history(db)
    db.commit()


def _migrate_fall_assistance_history(db):
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS fall_assistance_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            trigger_type TEXT NOT NULL CHECK (
                trigger_type IN ('sensor', 'manual')
            ),
            confirmation_status TEXT NOT NULL DEFAULT 'confirmed' CHECK (
                confirmation_status = 'confirmed'
            ),
            delivery_status TEXT NOT NULL DEFAULT 'local_only' CHECK (
                delivery_status = 'local_only'
            ),
            confirmation_key TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
            UNIQUE (user_id, confirmation_key)
        )
        """
    )
    db.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_fall_assistance_history_user_created
        ON fall_assistance_history (user_id, created_at DESC, id DESC)
        """
    )


def _migrate_unique_provider_message_ids(db):
    duplicate_rows = db.execute(
        """
        SELECT id, provider_name, provider_message_id
        FROM emergency_notification_deliveries
        WHERE provider_message_id IN (
            SELECT provider_message_id
            FROM emergency_notification_deliveries
            WHERE provider_message_id IS NOT NULL
            GROUP BY provider_message_id
            HAVING COUNT(*) > 1
        )
        ORDER BY provider_message_id, id
        """
    ).fetchall()
    if not duplicate_rows:
        db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_sms_provider_message_id
            ON emergency_notification_deliveries (provider_message_id)
            WHERE provider_message_id IS NOT NULL
            """
        )
        return

    db.commit()
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS
            emergency_notification_sid_conflicts (
                delivery_id INTEGER PRIMARY KEY,
                provider_name TEXT NOT NULL,
                provider_message_id TEXT NOT NULL,
                detected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (delivery_id)
                    REFERENCES emergency_notification_deliveries (id)
                    ON DELETE CASCADE
            )
            """
        )
        db.executemany(
            """
            INSERT OR IGNORE INTO emergency_notification_sid_conflicts
                (delivery_id, provider_name, provider_message_id)
            VALUES (?, ?, ?)
            """,
            [
                (row["id"], row["provider_name"], row["provider_message_id"])
                for row in duplicate_rows
            ],
        )
        db.executemany(
            """
            UPDATE emergency_notification_deliveries
            SET provider_message_id = NULL
            WHERE id = ?
            """,
            [(row["id"],) for row in duplicate_rows],
        )
        db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_sms_provider_message_id
            ON emergency_notification_deliveries (provider_message_id)
            WHERE provider_message_id IS NOT NULL
            """
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    _log.warning(
        "Quarantined %d emergency notification rows with duplicate provider "
        "message SIDs; notification records were retained and ambiguous SIDs "
        "were removed from active callback matching.",
        len(duplicate_rows),
    )


def _migrate_manual_sos_trigger(db):
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' "
        "AND name = 'emergency_events'"
    ).fetchone()
    if row is None:
        return

    normalized_schema = " ".join((row["sql"] or "").lower().split())
    if "trigger_reason in ('confirmation', 'timeout', 'manual')" in normalized_schema:
        return

    existing_columns = {
        column["name"]
        for column in db.execute(
            "PRAGMA table_info(emergency_events)"
        ).fetchall()
    }
    location_values = (
        "location_latitude" if "location_latitude" in existing_columns else "NULL",
        "location_longitude" if "location_longitude" in existing_columns else "NULL",
        "location_timestamp" if "location_timestamp" in existing_columns else "NULL",
        (
            "location_source"
            if "location_source" in existing_columns
            else "'unavailable'"
        ),
    )
    db.commit()
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """
            CREATE TABLE emergency_events_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                event_type TEXT NOT NULL CHECK (
                    event_type = 'test_mode_emergency'
                ),
                trigger_reason TEXT NOT NULL CHECK (
                    trigger_reason IN ('confirmation', 'timeout', 'manual')
                ),
                test_mode INTEGER NOT NULL DEFAULT 1 CHECK (test_mode = 1),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                idempotency_key TEXT NOT NULL UNIQUE CHECK (
                    length(idempotency_key) BETWEEN 1 AND 128
                ),
                location_latitude REAL CHECK (
                    location_latitude IS NULL
                    OR location_latitude BETWEEN -90 AND 90
                ),
                location_longitude REAL CHECK (
                    location_longitude IS NULL
                    OR location_longitude BETWEEN -180 AND 180
                ),
                location_timestamp TEXT,
                location_source TEXT NOT NULL DEFAULT 'unavailable' CHECK (
                    location_source IN ('fresh', 'saved', 'unavailable')
                ),
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )
            """
        )
        db.execute(
            """
            INSERT INTO emergency_events_new (
                id, user_id, event_type, trigger_reason, test_mode,
                created_at, idempotency_key, location_latitude,
                location_longitude, location_timestamp, location_source
            )
            SELECT
                id, user_id, event_type, trigger_reason, test_mode,
                created_at, idempotency_key, {location_values[0]},
                {location_values[1]}, {location_values[2]}, {location_values[3]}
            FROM emergency_events
            """.format(location_values=location_values)
        )
        db.execute("DROP TABLE emergency_events")
        db.execute(
            "ALTER TABLE emergency_events_new RENAME TO emergency_events"
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_emergency_events_user_id
            ON emergency_events (user_id)
            """
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def _migrate_emergency_event_location(db):
    columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(emergency_events)"
        ).fetchall()
    }
    migrations = {
        "location_latitude": (
            "REAL CHECK (location_latitude IS NULL OR "
            "location_latitude BETWEEN -90 AND 90)"
        ),
        "location_longitude": (
            "REAL CHECK (location_longitude IS NULL OR "
            "location_longitude BETWEEN -180 AND 180)"
        ),
        "location_timestamp": "TEXT",
        "location_source": (
            "TEXT NOT NULL DEFAULT 'unavailable' CHECK "
            "(location_source IN ('fresh', 'saved', 'unavailable'))"
        ),
    }
    for column, definition in migrations.items():
        if column not in columns:
            db.execute(
                f"ALTER TABLE emergency_events ADD COLUMN {column} {definition}"
            )


def _migrate_emergency_contact_consent(db):
    columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(emergency_contacts)").fetchall()
    }
    migrations = {
        "sms_consent": (
            "INTEGER NOT NULL DEFAULT 0 CHECK (sms_consent IN (0, 1))"
        ),
        "sms_consent_at": "TEXT",
    }
    for column, definition in migrations.items():
        if column not in columns:
            db.execute(
                f"ALTER TABLE emergency_contacts ADD COLUMN {column} {definition}"
            )


def _migrate_notification_delivery_states(db):
    columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(emergency_notification_deliveries)"
        ).fetchall()
    }
    if not columns:
        return

    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' "
        "AND name = 'emergency_notification_deliveries'"
    ).fetchone()
    normalized_schema = " ".join((row["sql"] or "").lower().split())
    has_all_states = all(
        state in normalized_schema
        for state in (
            "pending",
            "simulated",
            "submitted",
            "delivered",
            "failed",
            "unknown",
            "in_flight",
        )
    )
    has_provider_fields = {
        "provider_name",
        "provider_message_id",
        "recipient_phone",
        "error_message",
        "updated_at",
    }.issubset(columns)
    if has_all_states and has_provider_fields:
        return

    legacy_pending_mapping = (
        "WHEN delivery_status = 'pending' THEN 'unknown'"
        if "in_flight" not in normalized_schema
        else ""
    )

    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """
            CREATE TABLE emergency_notification_deliveries_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                emergency_event_id INTEGER NOT NULL,
                contact_id INTEGER NOT NULL,
                notification_type TEXT NOT NULL CHECK (
                    notification_type = 'sms'
                ),
                delivery_status TEXT NOT NULL CHECK (
                    delivery_status IN (
                        'pending', 'simulated', 'submitted',
                        'delivered', 'failed', 'unknown', 'in_flight'
                    )
                ),
                provider_name TEXT NOT NULL DEFAULT 'none',
                provider_message_id TEXT,
                recipient_phone TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (emergency_event_id)
                    REFERENCES emergency_events (id) ON DELETE CASCADE,
                FOREIGN KEY (contact_id)
                    REFERENCES emergency_contacts (id) ON DELETE CASCADE,
                UNIQUE (emergency_event_id, contact_id)
            )
            """
        )
        provider_name = (
            "provider_name" if "provider_name" in columns else "'none'"
        )
        provider_message_id = (
            "provider_message_id"
            if "provider_message_id" in columns
            else "NULL"
        )
        recipient_phone = (
            "recipient_phone" if "recipient_phone" in columns else "NULL"
        )
        error_message = (
            "error_message" if "error_message" in columns else "NULL"
        )
        updated_at = "updated_at" if "updated_at" in columns else "created_at"
        db.execute(
            """
            INSERT INTO emergency_notification_deliveries_new (
                id, user_id, emergency_event_id, contact_id,
                notification_type, delivery_status, provider_name,
                provider_message_id, recipient_phone, error_message,
                created_at, updated_at
            )
            SELECT
                id, user_id, emergency_event_id, contact_id,
                notification_type,
                CASE
                    {legacy_pending_mapping}
                    WHEN delivery_status IN (
                        'pending', 'simulated', 'submitted', 'delivered',
                        'failed', 'unknown', 'in_flight'
                    ) THEN delivery_status
                    ELSE 'failed'
                END,
                {provider_name}, {provider_message_id}, {recipient_phone},
                {error_message}, created_at, {updated_at}
            FROM emergency_notification_deliveries
            """.format(
                provider_name=provider_name,
                provider_message_id=provider_message_id,
                recipient_phone=recipient_phone,
                error_message=error_message,
                updated_at=updated_at,
                legacy_pending_mapping=legacy_pending_mapping,
            )
        )
        db.execute("DROP TABLE emergency_notification_deliveries")
        db.execute(
            """
            ALTER TABLE emergency_notification_deliveries_new
            RENAME TO emergency_notification_deliveries
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_emergency_notification_deliveries_user_event
            ON emergency_notification_deliveries (user_id, emergency_event_id)
            """
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()
