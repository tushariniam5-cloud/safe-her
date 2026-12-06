CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    phone_number TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    profile_picture TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS emergency_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    full_name TEXT NOT NULL,
    phone_number TEXT NOT NULL,
    sms_consent INTEGER NOT NULL DEFAULT 0 CHECK (sms_consent IN (0, 1)),
    sms_consent_at TEXT,
    relationship TEXT NOT NULL CHECK (
        relationship IN ('Parent', 'Sibling', 'Friend', 'Guardian', 'Other')
    ),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_emergency_contacts_user_id
    ON emergency_contacts (user_id);

CREATE TABLE IF NOT EXISTS emergency_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type = 'test_mode_emergency'),
    trigger_reason TEXT NOT NULL CHECK (
        trigger_reason IN ('confirmation', 'timeout', 'manual')
    ),
    test_mode INTEGER NOT NULL DEFAULT 1 CHECK (test_mode = 1),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    idempotency_key TEXT NOT NULL UNIQUE CHECK (
        length(idempotency_key) BETWEEN 1 AND 128
    ),
    location_latitude REAL CHECK (
        location_latitude IS NULL OR location_latitude BETWEEN -90 AND 90
    ),
    location_longitude REAL CHECK (
        location_longitude IS NULL OR location_longitude BETWEEN -180 AND 180
    ),
    location_timestamp TEXT,
    location_source TEXT NOT NULL DEFAULT 'unavailable' CHECK (
        location_source IN ('fresh', 'saved', 'unavailable')
    ),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_emergency_events_user_id
    ON emergency_events (user_id);

CREATE TABLE IF NOT EXISTS emergency_notification_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    emergency_event_id INTEGER NOT NULL,
    contact_id INTEGER NOT NULL,
    notification_type TEXT NOT NULL CHECK (notification_type = 'sms'),
    delivery_status TEXT NOT NULL CHECK (
        delivery_status IN (
            'pending', 'simulated', 'submitted', 'delivered', 'failed',
            'unknown', 'in_flight'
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

CREATE INDEX IF NOT EXISTS idx_emergency_notification_deliveries_user_event
    ON emergency_notification_deliveries (user_id, emergency_event_id);


CREATE TABLE IF NOT EXISTS sms_notification_rate_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    attempted_at INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sms_notification_rate_attempts_user_time
    ON sms_notification_rate_attempts (user_id, attempted_at);

CREATE TABLE IF NOT EXISTS user_locations (
    user_id INTEGER PRIMARY KEY,
    latitude REAL,
    longitude REAL,
    accuracy_m REAL,
    captured_at TEXT,
    landmark TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (
        (latitude IS NULL AND longitude IS NULL
            AND accuracy_m IS NULL AND captured_at IS NULL)
        OR
        (latitude IS NOT NULL AND longitude IS NOT NULL
            AND accuracy_m IS NOT NULL AND captured_at IS NOT NULL)
    ),
    CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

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
);

CREATE INDEX IF NOT EXISTS idx_fall_assistance_history_user_created
    ON fall_assistance_history (user_id, created_at DESC, id DESC);
