# SAFEHER-AI

SAFEHER-AI is a web-first project built with Flask and SQLite. The current version includes account registration, login, logout, a private user profile, an authenticated emergency contacts manager, one-time location assistance, a browser-based Voice SOS prototype, and a dashboard. SOS events are test-mode events and do not contact emergency services. SMS delivery is simulated by default; a separately configured, tightly gated Twilio path can submit a test SMS.

## Requirements

- Python 3.9 or newer
- pip

## Set up on Windows (PowerShell)

From the project directory, create and activate a virtual environment:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install the project's dependencies:

```powershell
python -m pip install -r requirements.txt
```

On PowerShell, if script activation is restricted, run the environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Configure a SECRET\_KEY

The application requires a `SECRET_KEY` environment variable. Without it, the app raises an error on startup and cannot run.

Copy the example environment file and add your own key:

```powershell
Copy-Item .env.example .env
```

Generate a key and paste it into `.env`:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Your `.env` file should look like:

```
SECRET_KEY=the-output-from-the-command-above
```

`.env` is git-ignored and must never be committed. For production, set `SECRET_KEY` as a real environment variable and also set `SESSION_COOKIE_SECURE=true`.

To load `.env` automatically with `run.py`, install python-dotenv:

```powershell
python -m pip install python-dotenv
```

## Run the application

```powershell
python run.py
```

Flask starts a local development server. Open the address shown in the terminal (typically `http://127.0.0.1:5000`).

Open `/register` to create an account or `/login` to sign in. A successful login opens `/dashboard`. Use the dashboard navigation to view `/profile`, edit your name, phone number, city/region, upload a profile picture, or change your password. Choose Emergency contacts to add, edit, view, or delete trusted contacts. Contact phone numbers should include a `+` country calling code; common spaces, parentheses, and hyphens are accepted and stored in normalized international format. Use the Log out button in the header to end the session.

Choose Location assistant to open the location page. Press **Get My Current Location** to request a one-time reading through your browser; the browser may ask for location permission. The page does not request location on load or track continuously. After a successful reading, you can choose to save it as your last-known location, update it later with a new reading, or clear the saved coordinates. You can also save or edit an optional manual landmark. Saved coordinates are always labelled as last-known, and landmarks are labelled as user-entered and not GPS-verified. A map link opens OpenStreetMap; clicking it shares the coordinates with that map service.

Browser geolocation generally requires a secure context: use HTTPS in deployment or `localhost` during development. Permission denial, unavailable device location services, and timeouts are handled without displaying invented coordinates. Browsers may not distinguish disabled device location services from other causes of an unavailable reading. The Location assistant stores coordinates only when you choose to save them. Separately, confirming Manual SOS or Voice SOS requests a fresh one-time browser reading for up to three seconds; if unavailable, the event uses the latest saved coordinates as explicitly marked last-known, or records no location. Coordinates, source, and capture time are stored with the signed-in user's event and included in the server-side SMS message payload. This is one-time event location, not continuous tracking; mock SMS remains the default.

Choose Voice SOS from the dashboard or navigation to open the voice detection prototype. Select English (India), Hindi (India), or Kannada (India), then press **Start Voice Detection** to request microphone access. Press Stop or leave the page to stop recognition. The browser's Web Speech API is not supported everywhere, and phrase and language support can vary by browser, device, connection, and speech service. The prototype checks a small phrase list and asks for confirmation; it is not a trained SAFEHER-AI classifier or a guaranteed background detector.

Choose **Fall assistance** to open the experimental browser motion prototype. Press **Start motion monitoring** to request DeviceMotion access where required. It checks for a configurable high-acceleration reading only while the page is open and visible; sudden movement is not proof of a fall. A possible-impact warning gives you a configurable countdown and explicit confirm/cancel controls. Manual assistance opens the same local-only confirmation flow with a distinct label. Confirmation, cancellation, and countdown expiry do not create an emergency event, send SMS, request location, or contact anyone. DeviceMotion support and permission behavior vary by browser and device, and a secure context may be required. This is not a certified fall detector and is not background monitoring.

SAFEHER-AI does not record or upload microphone audio, and voice transcripts are not saved by the application. Browser speech recognition may process audio through a browser or external provider; review that service's privacy behavior. Confirming or allowing the 15-second confirmation countdown to expire records a test-mode emergency event for the signed-in account and requests a fresh one-time location for up to three seconds. If fresh location is unavailable, the latest saved location is attached as last-known; if neither exists, the event records no coordinates. Coordinates and their source/timestamp are stored with the event and included in the server-side SMS message payload. No continuous tracking is performed. Notification handling follows server configuration and contact consent: mock mode creates simulated records, while explicitly enabled Twilio mode may submit a test SMS to the approved recipient if all safeguards pass. Results show masked phone numbers and server-reported statuses. A submitted message is not confirmed delivered; only an authenticated provider callback sets delivered. A timeout or invalid response is shown as unknown because the server may already have processed the event. No calls or emergency services are contacted.

The dashboard's Manual SOS button opens a confirmation dialog and records a test-mode event only after confirmation. Manual events use the distinct `manual` trigger reason and the same authenticated, CSRF-protected, idempotent event workflow as Voice SOS. Depending on server configuration and the recipient consent/allowlist/rate-limit checks, delivery records may be simulated or a test SMS may be submitted. If the result is uncertain, retrying uses the same idempotency key rather than automatically creating another event. No calls or emergency services are contacted.

The Fall Assistance page plays Web Audio alert/countdown tones when supported; the final seconds are emphasized, and audio can be muted. Browser playback restrictions are reported while the visual countdown remains available. Only an explicit sensor/manual confirmation posts a user-scoped history entry (`confirmed`, `local_only`); cancel and countdown expiry create none. The confirmation appears in a temporary accessible toast with the recorded local date/time. This history does not create an emergency event, send SMS, or store motion readings.

For production, set a strong, private `SECRET_KEY` environment variable and set `SESSION_COOKIE_SECURE=true` when serving the application over HTTPS. The default cookie setting supports local HTTP development. See **Configure a SECRET\_KEY** above.

## SMS notification integration

The emergency-event workflow is shared by Manual SOS and Voice SOS. It uses a
server-side SMS provider abstraction and stores each notification with one of
these states:

- `pending`: created, before provider processing
- `simulated`: generated by the development/mock provider; no SMS was sent
- `submitted`: the real provider accepted the message, but delivery is not confirmed
- `delivered`: reserved for provider-delivery confirmation callbacks only
- `failed`: validation, configuration, consent, rate, or a confirmed provider failure/rejection
- `unknown`: the provider request may have been accepted, but its outcome could not be confirmed; no automatic retry is made

SAFEHER-AI never marks a mock or submitted message as delivered. Delivery
confirmation is accepted only from an authenticated Twilio status callback.
`submitted` means Twilio accepted the request; it does not mean the recipient
received the SMS. A timeout or ambiguous provider response is stored as
`unknown`, because the request may already have been accepted. The app does not
automatically retry unknown submissions. A signed callback correlated to its
notification record can attach the Twilio message SID and reconcile that
record to submitted, delivered, or failed.

Copy SMS values from `.env.example` as needed. The default is:

```text
SMS_PROVIDER=mock
SMS_LIVE_ENABLED=false
SMS_NOTIFICATION_RATE_LIMIT=10
SMS_NOTIFICATION_RATE_WINDOW_SECONDS=3600
```

Mock mode generates simulated records and never calls an external provider.
Real SMS is disabled unless `SMS_LIVE_ENABLED=true` and `SMS_PROVIDER=twilio`.
Mock mode is the default and never contacts Twilio. To configure Twilio, create
an account, configure an SMS-capable Twilio sender, and provide the
server-only `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and
`TWILIO_PHONE_NUMBER` values as environment variables. Never put credentials in
frontend code or version control. Twilio trial accounts may require each
recipient number to be verified in the Twilio console before it can receive a
message.

For `+91` recipients, confirm India is enabled in the account's geographic
permissions and that the configured sender is eligible to deliver to India.
Depending on the sender and message type, Indian TRAI DLT entity, sender/header,
and template registration may also be required. These account- and
sender-specific permissions cannot be verified by this application; confirm
them in the Twilio Console before live activation. The app does not verify
account balance, sender ownership, or destination-country permissions at
startup.

For live delivery to multiple contacts, set `SMS_ALLOWED_RECIPIENTS` to a
comma-separated list of approved E.164 numbers (for example, `+14155550100`;
do not copy example numbers into production). A saved contact is eligible only
when its number matches the allowlist, the user has recorded SMS consent, and
the contact successfully completes phone verification. In `TESTING` mode,
provider calls are restricted to the single `SMS_TEST_RECIPIENT`. If a live
deployment has no `SMS_ALLOWED_RECIPIENTS`, the legacy `SMS_TEST_RECIPIENT`
setting remains a single-number allowlist fallback. Invalid, unverified,
unconsented, or non-allowlisted contacts are not sent live SMS.

After saving a contact and recording consent, the account owner must explicitly
request a verification code from the Emergency contacts page. The code is sent
only when live Twilio is explicitly configured; mock mode never sends OTPs.
The contact must provide the six-digit code to complete verification. Codes
expire after 10 minutes, are limited to five attempts, are stored as keyed
hashes, and cannot be requested again while active or during the resend
cooldown. Changing a contact's number clears its consent and verification.

To deliberately enable production sending, set `SMS_PROVIDER=twilio`,
`SMS_LIVE_ENABLED=true`, configure Twilio credentials/sender, and configure the
approved recipient allowlist. Configure `SMS_STATUS_CALLBACK_URL` as a
publicly reachable HTTPS URL ending in `/api/v1/sms/twilio/status`; configure
Twilio to send status callbacks there. Localhost is not reachable by Twilio.
Only a signed callback marks an emergency SMS `delivered`; a submitted message
does not confirm delivery. To return to development mode, set
`SMS_PROVIDER=mock` and `SMS_LIVE_ENABLED=false` and restart the application.
Do not use real emergency contacts as test recipients.

For live deployments, configure `SMS_STATUS_CALLBACK_URL` with the publicly
reachable HTTPS endpoint
`https://your-domain.example/api/v1/sms/twilio/status`. The Twilio application
or Messaging Service must send `StatusCallback` updates to that URL. The endpoint
validates Twilio's `X-Twilio-Signature` using the configured Auth Token and the
exact callback URL, including the per-delivery correlation query parameter.
Only `delivered` callbacks set `delivered`; `failed` and
`undelivered` set `failed`; other provider statuses remain `submitted` unless
provider acceptance has not changed. Unknown message SIDs and invalid signatures
are rejected.

SMS notification rate limits are stored in SQLite and checked with an
`BEGIN IMMEDIATE` transaction, making them persistent across restarts and safe
for concurrent requests in one SQLite database. Separate application instances
using separate SQLite database files do not share a rate-limit state; deploy
all live instances against one database or replace this mechanism with a shared
store before horizontally scaling.

Recipient phone numbers are validated with an international `+` country calling
code. Notifications are owner-scoped, protected by authentication and CSRF,
rate limited per user, and protected by event/contact uniqueness so repeated
event submissions do not resend. Existing contact and delivery records remain
valid; existing contacts have SMS consent disabled until the contact form or
edit form explicitly records consent.

## Health check

Request `GET /api/v1/health`. For example:

```powershell
Invoke-RestMethod http://127.0.0.1:5000/api/v1/health
```

The endpoint returns JSON:

```json
{"status": "ok"}
```

## Run tests

```powershell
python -m unittest discover -s tests -t .
node --test tests\voice_sos_runtime.test.js tests\manual_sos_runtime.test.js tests\fall_assistance_runtime.test.js
```

The `-t .` flag is required on Python 3.11 and later. It tells unittest that the
workspace root is the top-level package directory so test modules can import the
`app` package correctly. Node.js is required to run the Voice SOS interaction
and Manual SOS interaction tests.

## SQLite database

The SQLite database is configured at `instance/safeher.db`. The `users`, `emergency_contacts`, `emergency_events`, `emergency_notification_deliveries`, `user_locations`, and `fall_assistance_history` tables are created from `database/schema.sql` when the Flask application starts. Startup also runs an idempotent `CREATE TABLE IF NOT EXISTS` migration for `fall_assistance_history`, adding its user/time index on existing installations without changing other tables or records. Fall history rows are owner-scoped, deduplicated by a user-scoped confirmation key, and store only timestamp, sensor/manual trigger, confirmed status, and `local_only` delivery status. SOS-event location columns are added by a non-destructive migration; existing events retain their records and are marked as having no attached location. Back up the database before startup migrations. The notification-state migration adds the stored `unknown` state while preserving delivery rows, recognized statuses, and available provider fields; unsupported legacy statuses are normalized to `failed`. Contacts, emergency events, notification-delivery records, and saved locations are linked to their owner; event deliveries are also linked to the corresponding event and contact, with one record per event/contact pair. Legacy `simulated` rows remain simulated and do not send SMS. Passwords are stored as Werkzeug password hashes, never as plain text. Profile pictures are validated, normalized, and stored privately under `instance/profile_pictures/`; the authenticated user can only retrieve their own picture. Uploads accept JPEG, PNG, or WebP files up to 3 MB. Database and uploaded image files are excluded from Git.

Emergency contacts have separate SMS consent and phone-verification state.
Startup adds verification columns non-destructively for existing databases;
existing contacts remain unverified and cannot receive live SMS until consent
is recorded and the contact completes the code-verification flow.

## Project modules

The API is versioned under `app/api/v1/` for use by the web client and a future Android client. Authentication, profile, contact, location, emergency event, fall-assistance history, and delivery workflows are in `app/services/`, and their database operations are in `app/repositories/`. Manual SOS and Voice SOS record test-mode events through an authenticated, CSRF-protected, idempotent endpoint. Voice transcripts are not persisted. SMS is simulated by default; explicitly enabling the gated Twilio test path can submit an SMS, but the application does not contact emergency services. Cybersecurity assistance is an authenticated, explainable rule-based checker for pasted messages and URLs. It does not use an AI model, visit submitted URLs, or save submitted content, and its results cannot guarantee safety. Fall Assistance remains an experimental foreground-only prototype; Bluetooth and safety guidance automation remain previews.
#   s a f e - h e r  
 