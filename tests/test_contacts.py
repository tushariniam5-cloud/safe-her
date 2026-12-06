import os
import sqlite3
import tempfile
import unittest

from app import create_app
from app.db import get_db


class EmergencyContactsTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.database_path = os.path.join(self.temp_dir.name, "contacts.db")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.database_path,
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()
        self.register_and_login(self.client, "Owner", "owner@example.com")

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self, client, path="/contacts"):
        client.get(path)
        with client.session_transaction() as session:
            return session["_csrf_token"]

    def register_and_login(self, client, name, email):
        token = self.csrf_token(client, "/register")
        response = client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": name,
                "email": email,
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

        token = self.csrf_token(client, "/login")
        response = client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": email,
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")

    def add_contact(self, client=None, **overrides):
        client = client or self.client
        data = {
            "full_name": "Morgan Trusted",
            "phone_number": "+1 (650) 253-0000",
            "relationship": "Friend",
        }
        data.update(overrides)
        data["csrf_token"] = self.csrf_token(client)
        return client.post("/contacts", data=data)

    def contact_id(self):
        with self.app.app_context():
            return get_db().execute(
                "SELECT id FROM emergency_contacts ORDER BY id LIMIT 1"
            ).fetchone()["id"]

    def test_add_contact_normalizes_phone_and_stores_timestamps(self):
        response = self.add_contact()

        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            contact = get_db().execute(
                "SELECT full_name, phone_number, relationship, created_at, updated_at "
                "FROM emergency_contacts"
            ).fetchone()
        self.assertEqual(contact["full_name"], "Morgan Trusted")
        self.assertEqual(contact["phone_number"], "+16502530000")
        self.assertEqual(contact["relationship"], "Friend")
        self.assertTrue(contact["created_at"])
        self.assertTrue(contact["updated_at"])

    def test_contact_list_displays_saved_contact_and_empty_state(self):
        response = self.client.get("/contacts")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No emergency contacts yet", response.data)
        self.assertIn(b"SMS is simulated by default", response.data)
        self.assertIn(b"An SOS event can submit an SMS request only", response.data)
        self.assertIn(b"does not contact emergency services", response.data)

        self.add_contact()
        response = self.client.get("/contacts")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Morgan Trusted", response.data)
        self.assertIn(b"\xe2\x80\xa2\xe2\x80\xa2\xe2\x80\xa2\xe2\x80\xa2 0000", response.data)
        self.assertNotIn(b"+16502530000", response.data)
        self.assertIn(b"Friend", response.data)
        self.assertIn(b"data-confirm=", response.data)

    def test_edit_page_masks_saved_phone_and_blank_phone_keeps_saved_number(self):
        self.add_contact(sms_consent="on")
        contact_id = self.contact_id()

        response = self.client.get(f"/contacts/{contact_id}/edit")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Saved number ends in 0000", response.data)
        self.assertNotIn(b"+16502530000", response.data)
        self.assertIn(b'name="phone_number" type="tel"', response.data)

        token = self.csrf_token(self.client, f"/contacts/{contact_id}/edit")
        response = self.client.post(
            f"/contacts/{contact_id}/edit",
            data={
                "csrf_token": token,
                "full_name": "Morgan Trusted",
                "phone_number": "",
                "relationship": "Friend",
                "sms_consent": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            contact = get_db().execute(
                "SELECT phone_number, sms_consent "
                "FROM emergency_contacts WHERE id = ?",
                (contact_id,),
            ).fetchone()
        self.assertEqual(contact["phone_number"], "+16502530000")
        self.assertEqual(contact["sms_consent"], 1)

    def test_edit_contact_updates_only_matching_owner_row(self):
        self.add_contact()
        contact_id = self.contact_id()
        with self.app.app_context():
            get_db().execute(
                "UPDATE emergency_contacts SET updated_at = ? WHERE id = ?",
                ("2000-01-01 00:00:00", contact_id),
            )
            get_db().commit()
        token = self.csrf_token(
            self.client, f"/contacts/{contact_id}/edit"
        )

        response = self.client.post(
            f"/contacts/{contact_id}/edit",
            data={
                "csrf_token": token,
                "full_name": "Morgan Updated",
                "phone_number": "+44 20 7031 3000",
                "relationship": "Guardian",
            },
        )

        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            contact = get_db().execute(
                "SELECT full_name, phone_number, relationship, updated_at "
                "FROM emergency_contacts WHERE id = ?",
                (contact_id,),
            ).fetchone()
        self.assertEqual(contact["full_name"], "Morgan Updated")
        self.assertEqual(contact["phone_number"], "+442070313000")
        self.assertEqual(contact["relationship"], "Guardian")
        self.assertNotEqual(contact["updated_at"], "2000-01-01 00:00:00")

    def test_delete_contact_uses_post_and_removes_owned_record(self):
        self.add_contact()
        contact_id = self.contact_id()
        token = self.csrf_token(self.client)

        get_response = self.client.get(f"/contacts/{contact_id}/delete")
        response = self.client.post(
            f"/contacts/{contact_id}/delete",
            data={"csrf_token": token},
        )

        self.assertEqual(get_response.status_code, 405)
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_contacts WHERE id = ?",
                (contact_id,),
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_invalid_phone_and_missing_fields_are_rejected(self):
        invalid_phone = self.add_contact(phone_number="not a valid number")
        missing_name = self.add_contact(full_name=" ")

        self.assertEqual(invalid_phone.status_code, 400)
        self.assertIn(b"valid phone number", invalid_phone.data)
        self.assertEqual(missing_name.status_code, 400)
        self.assertIn(b"Enter a name of 1 to 100 characters.", missing_name.data)
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_contacts"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_unauthenticated_contacts_routes_redirect_to_login(self):
        anonymous_client = self.app.test_client()

        for path in ("/contacts", "/contacts/1/edit"):
            response = anonymous_client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/login")

        response = anonymous_client.post("/contacts/1/delete")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_user_cannot_view_edit_or_delete_another_users_contact(self):
        self.add_contact()
        contact_id = self.contact_id()
        other_client = self.app.test_client()
        self.register_and_login(other_client, "Another User", "another@example.com")

        list_response = other_client.get("/contacts")
        edit_response = other_client.get(f"/contacts/{contact_id}/edit")
        edit_token = self.csrf_token(other_client, f"/contacts/{contact_id}/edit")
        update_response = other_client.post(
            f"/contacts/{contact_id}/edit",
            data={
                "csrf_token": edit_token,
                "full_name": "Taken Over",
                "phone_number": "+1 650 253 0000",
                "relationship": "Other",
            },
        )
        delete_token = self.csrf_token(other_client)
        delete_response = other_client.post(
            f"/contacts/{contact_id}/delete",
            data={"csrf_token": delete_token},
        )

        self.assertNotIn(b"Morgan Trusted", list_response.data)
        self.assertEqual(edit_response.status_code, 404)
        self.assertEqual(update_response.status_code, 404)
        self.assertEqual(delete_response.status_code, 404)
        with self.app.app_context():
            contact = get_db().execute(
                "SELECT full_name FROM emergency_contacts WHERE id = ?",
                (contact_id,),
            ).fetchone()
        self.assertEqual(contact["full_name"], "Morgan Trusted")

    def test_database_migration_adds_contacts_without_changing_user_profile(self):
        migration_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(os.path.dirname(os.path.dirname(__file__)), "instance")
        )
        self.addCleanup(migration_dir.cleanup)
        database_path = os.path.join(migration_dir.name, "existing.db")
        db = sqlite3.connect(database_path)
        try:
            db.execute(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL,
                    phone_number TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '',
                    profile_picture TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            db.execute(
                """
                INSERT INTO users
                    (full_name, email, password_hash, phone_number, city)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    "Existing Owner",
                    "existing@example.com",
                    "existing-hash",
                    "+16502530000",
                    "Mountain View",
                ),
            )
            db.commit()
        finally:
            db.close()

        migrated_app = create_app(
            {
                "TESTING": True,
                "DATABASE": database_path,
                "SECRET_KEY": "test-secret",
            }
        )
        with migrated_app.app_context():
            db = get_db()
            user = db.execute(
                "SELECT full_name, phone_number, city FROM users WHERE id = 1"
            ).fetchone()
            contacts_table = db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name = 'emergency_contacts'"
            ).fetchone()
            foreign_keys_enabled = db.execute(
                "PRAGMA foreign_keys"
            ).fetchone()[0]
            foreign_key = db.execute(
                "PRAGMA foreign_key_list(emergency_contacts)"
            ).fetchone()

        self.assertEqual(user["full_name"], "Existing Owner")
        self.assertEqual(user["phone_number"], "+16502530000")
        self.assertEqual(user["city"], "Mountain View")
        self.assertIsNotNone(contacts_table)
        self.assertEqual(foreign_keys_enabled, 1)
        self.assertEqual(foreign_key["table"], "users")
        self.assertEqual(foreign_key["on_delete"], "CASCADE")


if __name__ == "__main__":
    unittest.main()
