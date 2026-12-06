import sqlite3
import os
import tempfile
import unittest

from app import create_app
from app.db import (
    _migrate_notification_delivery_states,
    _migrate_unique_provider_message_ids,
    get_db,
)


class DatabaseMigrationTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "migration.db"),
                "SECRET_KEY": "migration-test-secret",
            }
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_sos_location_columns_are_added_without_changing_existing_events(self):
        database_path = os.path.join(self.temp_dir.name, "legacy-location.db")
        connection = sqlite3.connect(database_path)
        connection.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE emergency_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                event_type TEXT NOT NULL
                    CHECK (event_type = 'test_mode_emergency'),
                trigger_reason TEXT NOT NULL
                    CHECK (trigger_reason IN ('confirmation', 'timeout', 'manual')),
                test_mode INTEGER NOT NULL DEFAULT 1 CHECK (test_mode = 1),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                idempotency_key TEXT NOT NULL UNIQUE
                    CHECK (length(idempotency_key) BETWEEN 1 AND 128),
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            INSERT INTO users (id, full_name, email, password_hash)
            VALUES (7, 'Existing Owner', 'existing-location@example.com', 'hash');
            INSERT INTO emergency_events
                (id, user_id, event_type, trigger_reason, created_at,
                 idempotency_key)
            VALUES
                (9, 7, 'test_mode_emergency', 'manual',
                 '2026-11-30 12:00:00', 'existing-location-event');
            """
        )
        connection.commit()
        connection.close()

        migrated_app = create_app(
            {
                "TESTING": True,
                "DATABASE": database_path,
                "SECRET_KEY": "migration-test-secret",
            }
        )
        with migrated_app.app_context():
            db = get_db()
            event = db.execute(
                """
                SELECT id, user_id, created_at, idempotency_key,
                       location_latitude, location_longitude,
                       location_timestamp, location_source
                FROM emergency_events WHERE id = 9
                """
            ).fetchone()
            location_columns = {
                row["name"]
                for row in db.execute(
                    "PRAGMA table_info(emergency_events)"
                ).fetchall()
            }
            foreign_key_errors = db.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()

        self.assertEqual(event["id"], 9)
        self.assertEqual(event["user_id"], 7)
        self.assertEqual(event["created_at"], "2026-11-30 12:00:00")
        self.assertEqual(event["idempotency_key"], "existing-location-event")
        self.assertIsNone(event["location_latitude"])
        self.assertIsNone(event["location_longitude"])
        self.assertIsNone(event["location_timestamp"])
        self.assertEqual(event["location_source"], "unavailable")
        self.assertTrue(
            {
                "location_latitude",
                "location_longitude",
                "location_timestamp",
                "location_source",
            }.issubset(location_columns)
        )
        self.assertEqual(foreign_key_errors, [])

    def test_duplicate_provider_sids_are_quarantined_without_deleting_rows(self):
        with self.app.app_context():
            db = get_db()
            db.execute("DROP INDEX idx_sms_provider_message_id")
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES ('Migration Owner', 'migration@example.com', 'hash', '', '')"
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = 'migration@example.com'"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship) "
                "VALUES (?, 'Migration Contact', '+14155550100', 'Friend')",
                (user_id,),
            )
            contact_id = db.execute(
                "SELECT id FROM emergency_contacts WHERE user_id = ?",
                (user_id,),
            ).fetchone()["id"]

            for index, status in enumerate(("submitted", "failed")):
                db.execute(
                    """
                    INSERT INTO emergency_events
                        (user_id, event_type, trigger_reason, test_mode,
                         idempotency_key)
                    VALUES (?, 'test_mode_emergency', 'manual', 1, ?)
                    """,
                    (user_id, f"migration-event-{index}"),
                )
                event_id = db.execute(
                    "SELECT id FROM emergency_events WHERE idempotency_key = ?",
                    (f"migration-event-{index}",),
                ).fetchone()["id"]
                db.execute(
                    """
                    INSERT INTO emergency_notification_deliveries
                        (user_id, emergency_event_id, contact_id,
                         notification_type, delivery_status, provider_name,
                         provider_message_id, error_message)
                    VALUES (?, ?, ?, 'sms', ?, 'twilio', 'SM_DUPLICATE',
                            ?)
                    """,
                    (
                        user_id,
                        event_id,
                        contact_id,
                        status,
                        "legacy failure" if status == "failed" else None,
                    ),
                )
            db.commit()
            original_ids = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM emergency_notification_deliveries ORDER BY id"
                ).fetchall()
            ]

            _migrate_unique_provider_message_ids(db)
            _migrate_unique_provider_message_ids(db)

            deliveries = db.execute(
                """
                SELECT id, delivery_status, provider_message_id, error_message
                FROM emergency_notification_deliveries ORDER BY id
                """
            ).fetchall()
            quarantined = db.execute(
                """
                SELECT delivery_id, provider_name, provider_message_id
                FROM emergency_notification_sid_conflicts ORDER BY delivery_id
                """
            ).fetchall()
            index_names = {
                row["name"] for row in db.execute(
                    "PRAGMA index_list(emergency_notification_deliveries)"
                ).fetchall()
            }
            foreign_key_errors = db.execute("PRAGMA foreign_key_check").fetchall()

        self.assertEqual([row["id"] for row in deliveries], original_ids)
        self.assertEqual(
            [row["delivery_status"] for row in deliveries],
            ["submitted", "failed"],
        )
        self.assertIsNone(deliveries[0]["provider_message_id"])
        self.assertIsNone(deliveries[1]["provider_message_id"])
        self.assertEqual(deliveries[1]["error_message"], "legacy failure")
        self.assertEqual(
            [row["delivery_id"] for row in quarantined],
            original_ids,
        )
        self.assertEqual(
            {row["provider_message_id"] for row in quarantined},
            {"SM_DUPLICATE"},
        )
        self.assertIn("idx_sms_provider_message_id", index_names)
        self.assertEqual(foreign_key_errors, [])

    def test_unknown_delivery_state_migration_preserves_existing_rows(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY);
            CREATE TABLE emergency_contacts (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users (id)
            );
            CREATE TABLE emergency_events (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users (id)
            );
            CREATE TABLE emergency_notification_deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                emergency_event_id INTEGER NOT NULL,
                contact_id INTEGER NOT NULL,
                notification_type TEXT NOT NULL CHECK (notification_type = 'sms'),
                delivery_status TEXT NOT NULL CHECK (
                    delivery_status IN (
                        'pending', 'simulated', 'submitted', 'delivered', 'failed'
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
            );
            CREATE TABLE emergency_notification_sid_conflicts (
                delivery_id INTEGER PRIMARY KEY,
                provider_name TEXT NOT NULL,
                provider_message_id TEXT NOT NULL,
                FOREIGN KEY (delivery_id)
                    REFERENCES emergency_notification_deliveries (id)
                    ON DELETE CASCADE
            );
            INSERT INTO users (id) VALUES (1);
            INSERT INTO emergency_contacts (id, user_id) VALUES (2, 1);
            INSERT INTO emergency_events (id, user_id) VALUES (3, 1);
            INSERT INTO emergency_notification_deliveries
                (id, user_id, emergency_event_id, contact_id,
                 notification_type, delivery_status, provider_name,
                 provider_message_id, recipient_phone, error_message,
                 created_at, updated_at)
            VALUES
                (4, 1, 3, 2, 'sms', 'submitted', 'twilio',
                 'SM_PRESERVE', '+14155550100', NULL,
                 '2026-11-30 12:00:00', '2026-11-30 12:01:00');
            INSERT INTO emergency_events (id, user_id) VALUES (5, 1);
            INSERT INTO emergency_notification_deliveries
                (id, user_id, emergency_event_id, contact_id,
                 notification_type, delivery_status, provider_name,
                 created_at, updated_at)
            VALUES
                (6, 1, 5, 2, 'sms', 'pending', 'twilio',
                 '2026-11-30 12:02:00', '2026-11-30 12:02:00');
            INSERT INTO emergency_notification_sid_conflicts
                (delivery_id, provider_name, provider_message_id)
            VALUES (4, 'twilio', 'SM_QUARANTINED');
            """
        )

        _migrate_notification_delivery_states(db)

        delivery = db.execute(
            """
            SELECT id, delivery_status, provider_name, provider_message_id,
                   recipient_phone, created_at, updated_at
            FROM emergency_notification_deliveries WHERE id = 4
            """
        ).fetchone()
        schema = db.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name = 'emergency_notification_deliveries'"
        ).fetchone()["sql"]
        conflict = db.execute(
            "SELECT delivery_id, provider_name, provider_message_id "
            "FROM emergency_notification_sid_conflicts"
        ).fetchone()
        legacy_pending = db.execute(
            "SELECT delivery_status FROM emergency_notification_deliveries "
            "WHERE id = 6"
        ).fetchone()
        foreign_key_errors = db.execute("PRAGMA foreign_key_check").fetchall()
        db.close()

        self.assertEqual(delivery["delivery_status"], "submitted")
        self.assertEqual(delivery["provider_name"], "twilio")
        self.assertEqual(delivery["provider_message_id"], "SM_PRESERVE")
        self.assertEqual(delivery["recipient_phone"], "+14155550100")
        self.assertEqual(delivery["created_at"], "2026-11-30 12:00:00")
        self.assertEqual(delivery["updated_at"], "2026-11-30 12:01:00")
        self.assertIn("'unknown'", schema)
        self.assertIn("'in_flight'", schema)
        self.assertEqual(legacy_pending["delivery_status"], "unknown")
        self.assertEqual(conflict["delivery_id"], 4)
        self.assertEqual(conflict["provider_name"], "twilio")
        self.assertEqual(conflict["provider_message_id"], "SM_QUARANTINED")
        self.assertEqual(foreign_key_errors, [])


if __name__ == "__main__":
    unittest.main()
