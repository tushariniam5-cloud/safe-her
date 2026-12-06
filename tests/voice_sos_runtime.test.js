import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";

const script = readFileSync(
    new URL("../app/static/js/voice_sos.js", import.meta.url),
    "utf8"
);
const locationScript = readFileSync(
    new URL("../app/static/js/sos_location.js", import.meta.url),
    "utf8"
);

function createHarness(fetchStatus = 201, fetchNotifications = [
    {
        contact_name: "Test Contact",
        masked_phone_number: "•••• 1234",
        notification_type: "sms",
        delivery_status: "simulated",
        created_at: "2026-11-27 12:00:00",
    },
], fetchImpl = null, geolocation = null, serverLocation = {
    latitude: null,
    longitude: null,
    timestamp: null,
    source: "unavailable",
},
savedLocationStatusResponse = null) {
    const elements = new Map();
    const intervals = new Map();
    let nextIntervalId = 0;
    const recognitionInstances = [];
    const requests = [];
    const statusRequests = [];

    function createElement() {
        return {
            hidden: false,
            disabled: false,
            textContent: "",
            dataset: {},
            value: "en-IN",
            selectedOptions: [{ text: "English (India)" }],
            listeners: {},
            children: [],
            addEventListener(name, callback) {
                this.listeners[name] = callback;
            },
            replaceChildren() {
                this.children = [];
            },
            append(...children) {
                this.children.push(...children);
            },
            appendChild(child) {
                this.children.push(child);
            },
            click() {
                return this.listeners.click?.();
            },
        };
    }

    [
        "voice-page",
        "voice-language",
        "start-voice-detection",
        "stop-voice-detection",
        "voice-status",
        "voice-transcript",
        "voice-language-note",
        "voice-confirmation",
        "voice-matched-transcript",
        "voice-countdown",
        "confirm-assistance",
        "cancel-assistance",
        "voice-prototype-event",
        "voice-event-message",
        "voice-event-location",
        "voice-event-status-badge",
        "voice-contacts-processed",
        "voice-simulated-sms-count",
        "voice-event-timestamp",
        "voice-notification-results",
        "voice-notification-summary",
        "voice-notification-list",
        "voice-retry-event",
        "alarm-status-note",
    ].forEach((id) => elements.set(`#${id}`, createElement()));
    elements.get("#voice-page").dataset.eventEndpoint =
        "/api/v1/emergency-events";
    elements.get("#voice-page").dataset.savedLocationStatusEndpoint =
        "/api/v1/location/status";
    elements.get("#voice-page").dataset.csrfToken = "test-csrf-token";
    elements.get("#voice-confirmation").hidden = true;
    elements.get("#voice-prototype-event").hidden = true;
    elements.get("#voice-retry-event").hidden = true;

    class FakeRecognition {
        constructor() {
            recognitionInstances.push(this);
        }

        start() {}

        abort() {}
    }

    class FakeAudioContext {
        constructor() {
            this.state = "running";
            this.currentTime = 0;
            this.destination = {};
        }

        createGain() {
            return {
                gain: {
                    setValueAtTime() {},
                    setTargetAtTime() {},
                },
                connect() {},
                disconnect() {},
            };
        }

        createOscillator() {
            return {
                frequency: {
                    setValueAtTime() {},
                    setTargetAtTime() {},
                },
                connect() {},
                disconnect() {},
                start() {},
                stop() {},
            };
        }
    }

    const window = {
        isSecureContext: true,
        setTimeout(callback) {
            return setTimeout(callback, 0);
        },
        clearTimeout(timer) {
            clearTimeout(timer);
        },
        SpeechRecognition: FakeRecognition,
        AudioContext: FakeAudioContext,
        crypto: {
            randomUUID: () => "activation-idempotency-key",
        },
        async fetch(url, options) {
            if (url === "/api/v1/location/status") {
                statusRequests.push({ url, options });
                if (typeof savedLocationStatusResponse === "function") {
                    return savedLocationStatusResponse(url, options);
                }
                return savedLocationStatusResponse || {
                    ok: true,
                    async json() {
                        return { timestamp: null, fresh: false };
                    },
                };
            }
            requests.push({ url, options });
            const payload = JSON.parse(options.body);
            if (fetchImpl) {
                return fetchImpl(url, options, payload);
            }
            return {
                ok: fetchStatus >= 200 && fetchStatus < 300,
                status: fetchStatus,
                async json() {
                    if (fetchStatus >= 400) {
                        return { error: "event request rejected" };
                    }
                    return {
                        event_id: 17,
                        event_type: "test_mode_emergency",
                        trigger_reason: payload.trigger_reason,
                        test_mode: true,
                        idempotent: false,
                        created_at: "2026-11-27 12:00:00",
                        location: serverLocation,
                        notifications: fetchNotifications,
                    };
                },
            };
        },
        setInterval(callback) {
            const id = ++nextIntervalId;
            intervals.set(id, callback);
            return id;
        },
        clearInterval(id) {
            intervals.delete(id);
        },
        addEventListener() {},
    };
    const document = {
        querySelector(selector) {
            return elements.get(selector);
        },
        createElement() {
            return createElement();
        },
    };

    const navigator = {
        geolocation: geolocation || {
            getCurrentPosition(success, error) {
                error({ code: 2 });
            },
        },
    };
    runInNewContext(locationScript, { window, navigator });
    runInNewContext(script, { window, document });

    elements.get("#start-voice-detection").click();
    const recognition = recognitionInstances[0];
    assert.ok(
        recognition,
        `speech recognition did not start: ${el(elements, "voice-status").textContent}`
    );
    recognition.onresult({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: "Help me" } }],
    });

    return { elements, intervals, requests, statusRequests };
}

function getTimerCallback(intervals) {
    const callback = intervals.values().next().value;
    assert.equal(typeof callback, "function");
    return callback;
}

function el(elements, id) {
    return elements.get(`#${id}`);
}

test("countdown expiry persists a locally verifiable test-mode event", async () => {
    const { elements, intervals, requests } = createHarness();
    const tick = getTimerCallback(intervals);

    for (let second = 0; second < 15; second += 1) {
        await tick();
    }

    const event = el(elements, "voice-prototype-event");
    assert.equal(event.hidden, false);
    assert.equal(event.dataset.mode, "test");
    assert.equal(event.dataset.eventType, "test_mode_emergency");
    assert.equal(event.dataset.triggeredBy, "timeout");
    assert.equal(event.dataset.eventId, "17");
    assert.equal(event.dataset.state, "recorded");
    assert.equal(el(elements, "voice-event-status-badge").textContent, "RECORDED · TEST MODE");
    assert.equal(el(elements, "voice-contacts-processed").textContent, "1");
    assert.equal(el(elements, "voice-simulated-sms-count").textContent, "1");
    assert.equal(
        el(elements, "voice-event-timestamp").textContent,
        "2026-11-27 12:00:00"
    );
    assert.equal(el(elements, "voice-notification-results").hidden, false);
    assert.match(
        el(elements, "voice-notification-summary").textContent,
        /1 emergency contact processed\. SMS notification states: 1 simulated/
    );
    assert.match(
        el(elements, "voice-notification-list").children[0].children[0].textContent,
        /SIMULATED — no real SMS was sent/
    );
    assert.match(
        el(elements, "voice-notification-list").children[0].children[1].textContent,
        /SMS · Test Contact · •••• 1234/
    );
    assert.equal(requests.length, 1);
    assert.equal(requests[0].url, "/api/v1/emergency-events");
    assert.equal(requests[0].options.headers["X-CSRF-Token"], "test-csrf-token");
    assert.equal(requests[0].options.credentials, "same-origin");
    assert.deepEqual(JSON.parse(requests[0].options.body), {
        event_type: "test_mode_emergency",
        trigger_reason: "timeout",
        idempotency_key: "activation-idempotency-key",
        location: null,
    });
    assert.equal(el(elements, "voice-confirmation").hidden, true);
    assert.equal(intervals.size, 0);
});

test("confirmation immediately persists an event and stops the timer", async () => {
    const { elements, intervals, requests } = createHarness();

    await el(elements, "confirm-assistance").click();

    const event = el(elements, "voice-prototype-event");
    assert.equal(event.hidden, false);
    assert.equal(event.dataset.mode, "test");
    assert.equal(event.dataset.triggeredBy, "confirmation");
    assert.equal(event.dataset.state, "recorded");
    assert.equal(el(elements, "voice-contacts-processed").textContent, "1");
    assert.equal(el(elements, "voice-simulated-sms-count").textContent, "1");
    assert.equal(requests.length, 1);
    assert.equal(
        JSON.parse(requests[0].options.body).trigger_reason,
        "confirmation"
    );
    assert.equal(el(elements, "voice-confirmation").hidden, true);
    assert.equal(intervals.size, 0);
});

test("Voice SOS attaches a fresh browser location to the event request", async () => {
    const capturedAt = new Date().toISOString();
    const freshLocation = {
        latitude: 40.7128,
        longitude: -74.006,
        captured_at: capturedAt,
    };
    const { elements, requests } = createHarness(
        201,
        undefined,
        null,
        {
            getCurrentPosition(success) {
                success({
                    coords: freshLocation,
                    timestamp: Date.parse(capturedAt),
                });
            },
        },
        {
            latitude: freshLocation.latitude,
            longitude: freshLocation.longitude,
            timestamp: capturedAt,
            source: "fresh",
        }
    );

    await el(elements, "confirm-assistance").click();

    assert.deepEqual(
        JSON.parse(requests[0].options.body).location,
        freshLocation
    );
    assert.match(
        el(elements, "voice-event-location").textContent,
        /Fresh browser location attached: 40\.712800, -74\.006000/
    );
});

test("Voice SOS reports a saved fallback as last-known, not live", async () => {
    const savedTimestamp = "2026-11-30T12:00:00.000Z";
    const { elements, requests } = createHarness(
        201,
        undefined,
        null,
        {
            getCurrentPosition(success, error) {
                error({ code: 1 });
            },
        },
        {
            latitude: 40.7128,
            longitude: -74.006,
            timestamp: savedTimestamp,
            source: "saved",
        }
    );

    await el(elements, "confirm-assistance").click();

    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.match(
        el(elements, "voice-event-location").textContent,
        /Saved last-known location \(not live\)/
    );
});

test("Voice SOS uses a recent saved location without another GPS request", async () => {
    const savedTimestamp = new Date(Date.now() - 60_000).toISOString();
    let locationRequested = false;
    const savedLocation = {
        latitude: 40.7128,
        longitude: -74.006,
        timestamp: savedTimestamp,
        source: "saved",
    };
    const { elements, requests, statusRequests } = createHarness(
        201,
        undefined,
        null,
        {
            getCurrentPosition() {
                locationRequested = true;
            },
        },
        savedLocation,
        {
            ok: true,
            async json() {
                return { timestamp: savedTimestamp, fresh: true };
            },
        }
    );

    await el(elements, "confirm-assistance").click();

    assert.equal(locationRequested, false);
    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.equal(statusRequests.length, 1);
    assert.equal(statusRequests[0].options.method, "GET");
    assert.equal(statusRequests[0].options.credentials, "same-origin");
    assert.equal(
        statusRequests[0].options.headers["X-CSRF-Token"],
        "test-csrf-token"
    );
    assert.match(
        el(elements, "voice-event-location").textContent,
        /Saved last-known location \(not live\)/
    );
});

test("Voice SOS keeps the saved fallback after a fresh location timeout", async () => {
    const savedTimestamp = new Date(Date.now() - 60_000).toISOString();
    const savedLocation = {
        latitude: 40.7128,
        longitude: -74.006,
        timestamp: savedTimestamp,
        source: "saved",
    };
    const { elements, requests } = createHarness(
        201,
        undefined,
        null,
        {
            getCurrentPosition(success, error) {
                error({ code: 3 });
            },
        },
        savedLocation
    );

    await el(elements, "confirm-assistance").click();

    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.match(
        el(elements, "voice-event-location").textContent,
        /browser location request timed out/
    );
    assert.match(
        el(elements, "voice-event-location").textContent,
        /Saved last-known location \(not live\)/
    );
});

test("cancellation stops the countdown without requesting event persistence", () => {
    const { elements, intervals, requests } = createHarness();
    const tick = getTimerCallback(intervals);

    el(elements, "cancel-assistance").click();
    for (let second = 0; second < 15; second += 1) {
        tick();
    }

    assert.equal(el(elements, "voice-prototype-event").hidden, true);
    assert.equal(el(elements, "voice-confirmation").hidden, true);
    assert.equal(intervals.size, 0);
    assert.equal(requests.length, 0);
});

test("a timer callback queued before confirmation cannot persist a duplicate", async () => {
    const { elements, intervals, requests } = createHarness();
    const tick = getTimerCallback(intervals);

    await el(elements, "confirm-assistance").click();
    const eventId = el(elements, "voice-prototype-event").dataset.eventId;
    for (let second = 0; second < 15; second += 1) {
        tick();
    }

    assert.equal(el(elements, "voice-prototype-event").dataset.eventId, eventId);
    assert.equal(
        el(elements, "voice-prototype-event").dataset.triggeredBy,
        "confirmation"
    );
    assert.equal(el(elements, "voice-notification-list").children.length, 1);
    assert.equal(
        el(elements, "voice-notification-list").children[0].children.length,
        2
    );
    assert.equal(requests.length, 1);
});

test("a confirmation click after timeout cannot persist a duplicate", async () => {
    const { elements, intervals, requests } = createHarness();
    const tick = getTimerCallback(intervals);

    for (let second = 0; second < 15; second += 1) {
        await tick();
    }
    const eventId = el(elements, "voice-prototype-event").dataset.eventId;
    await el(elements, "confirm-assistance").click();

    assert.equal(el(elements, "voice-prototype-event").dataset.eventId, eventId);
    assert.equal(
        el(elements, "voice-prototype-event").dataset.triggeredBy,
        "timeout"
    );
    assert.equal(requests.length, 1);
});

test("HTTP 400 rejection shows the server error without an unknown retry", async () => {
    const { elements } = createHarness(400);

    await el(elements, "confirm-assistance").click();

    assert.equal(el(elements, "voice-prototype-event").dataset.state, "rejected");
    assert.equal(el(elements, "voice-retry-event").hidden, true);
    assert.match(
        el(elements, "voice-event-message").textContent,
        /HTTP 400/
    );
    assert.match(
        el(elements, "voice-event-message").textContent,
        /event request rejected/
    );
    assert.equal(el(elements, "voice-status").dataset.state, "error");
});

test("HTTP 401 rejection is shown as a session error", async () => {
    const { elements } = createHarness(401);

    await el(elements, "confirm-assistance").click();

    assert.equal(el(elements, "voice-prototype-event").dataset.state, "rejected");
    assert.equal(el(elements, "voice-retry-event").hidden, true);
    assert.match(el(elements, "voice-event-status-badge").textContent, /SESSION ERROR/);
    assert.match(el(elements, "voice-event-message").textContent, /session is no longer valid/i);
    assert.doesNotMatch(el(elements, "voice-event-message").textContent, /recorded/i);
});

test("HTTP 403 rejection is shown as a permission error", async () => {
    const { elements } = createHarness(403);

    await el(elements, "confirm-assistance").click();

    assert.equal(el(elements, "voice-prototype-event").dataset.state, "rejected");
    assert.equal(el(elements, "voice-retry-event").hidden, true);
    assert.match(el(elements, "voice-event-status-badge").textContent, /PERMISSION ERROR/);
    assert.match(el(elements, "voice-event-message").textContent, /not permitted/i);
    assert.doesNotMatch(el(elements, "voice-event-message").textContent, /recorded/i);
});

test("HTTP 500 remains uncertain and retries successfully with the same key", async () => {
    let attempts = 0;
    const { elements, requests } = createHarness(
        201,
        [],
        async (url, options, payload) => {
            attempts += 1;
            if (attempts === 1) {
                return {
                    ok: false,
                    status: 500,
                    async json() {
                        return { error: "server failure" };
                    },
                };
            }
            return {
                ok: true,
                status: 200,
                async json() {
                    return {
                        event_id: 17,
                        event_type: "test_mode_emergency",
                        trigger_reason: payload.trigger_reason,
                        test_mode: true,
                        idempotent: true,
                        created_at: "2026-11-27 12:00:00",
                        location: {
                            latitude: null,
                            longitude: null,
                            timestamp: null,
                            source: "unavailable",
                        },
                        notifications: [],
                    };
                },
            };
        }
    );

    await el(elements, "confirm-assistance").click();

    assert.equal(el(elements, "voice-prototype-event").dataset.state, "unknown");
    assert.equal(el(elements, "voice-retry-event").hidden, false);
    assert.match(
        el(elements, "voice-event-message").textContent,
        /did not confirm the event or notification outcome/
    );

    await el(elements, "voice-retry-event").click();

    assert.equal(requests.length, 2);
    assert.equal(
        JSON.parse(requests[0].options.body).idempotency_key,
        JSON.parse(requests[1].options.body).idempotency_key
    );
    assert.equal(el(elements, "voice-prototype-event").dataset.state, "recorded");
    assert.equal(el(elements, "voice-prototype-event").dataset.eventId, "17");
});

test("event with no contacts displays that no simulations were created", async () => {
    const { elements } = createHarness(201, []);

    await el(elements, "confirm-assistance").click();

    assert.equal(el(elements, "voice-notification-results").hidden, false);
    assert.match(
        el(elements, "voice-notification-summary").textContent,
        /0 emergency contacts processed\. 0 SMS notification records created/
    );
    assert.equal(el(elements, "voice-contacts-processed").textContent, "0");
    assert.equal(el(elements, "voice-simulated-sms-count").textContent, "0");
    assert.equal(el(elements, "voice-notification-list").hidden, true);
});

test("Voice SOS accepts the actual 201 top-level response without location", async () => {
    const createdAt = "2026-12-02 10:30:45";
    const notifications = [
        {
            contact_name: "Primary Contact",
            delivery_status: "simulated",
            notification_type: "sms",
            provider_name: "mock",
            masked_phone_number: "•••• 1234",
            error_message: null,
        },
        {
            contact_name: "Secondary Contact",
            delivery_status: "simulated",
            notification_type: "sms",
            provider_name: "mock",
            masked_phone_number: "•••• 5678",
            error_message: null,
        },
    ];
    const { elements, requests } = createHarness(
        201,
        [],
        async (url, options, payload) => ({
            ok: true,
            status: 201,
            async json() {
                return {
                    event_id: 9,
                    event_type: "test_mode_emergency",
                    idempotent: false,
                    test_mode: true,
                    created_at: createdAt,
                    trigger_reason: payload.trigger_reason,
                    notifications,
                };
            },
        })
    );

    await el(elements, "confirm-assistance").click();

    assert.equal(requests.length, 1);
    assert.equal(el(elements, "voice-prototype-event").dataset.state, "recorded");
    assert.equal(el(elements, "voice-prototype-event").dataset.eventId, "9");
    assert.match(el(elements, "voice-event-message").textContent, /TEST-9/);
    assert.equal(el(elements, "voice-event-timestamp").textContent, createdAt);
    assert.equal(el(elements, "voice-contacts-processed").textContent, "2");
    assert.equal(el(elements, "voice-simulated-sms-count").textContent, "2");
    assert.match(
        el(elements, "voice-notification-summary").textContent,
        /2 emergency contacts processed\. SMS notification states: 2 simulated/
    );
    const rows = el(elements, "voice-notification-list").children;
    assert.equal(rows.length, 2);
    rows.forEach((row, index) => {
        assert.match(row.children[0].textContent, /^SIMULATED — no real SMS was sent$/);
        assert.match(
            row.children[1].textContent,
            new RegExp(`Provider: mock · ${notifications[index].contact_name}`)
        );
        assert.match(row.children[1].textContent, /••••/);
    });
    assert.match(
        el(elements, "voice-event-location").textContent,
        /Location details were not returned by the server; attachment cannot be verified/
    );
    assert.doesNotMatch(
        el(elements, "voice-event-location").textContent,
        /location attached/i
    );
});

test("voice status display shows server states without claiming mock delivery", async () => {
    const notifications = [
        {
            contact_name: "Pending Contact",
            masked_phone_number: "•••• 0000",
            notification_type: "sms",
            delivery_status: "pending",
            created_at: "2026-11-27 12:00:00",
        },
        {
            contact_name: "In Flight Contact",
            masked_phone_number: "•••• 9999",
            notification_type: "sms",
            delivery_status: "in_flight",
            created_at: "2026-11-27 12:00:00",
        },
        {
            contact_name: "Submitted Contact",
            masked_phone_number: "•••• 1111",
            notification_type: "sms",
            delivery_status: "submitted",
            created_at: "2026-11-27 12:00:00",
        },
        {
            contact_name: "Delivered Contact",
            masked_phone_number: "•••• 2222",
            notification_type: "sms",
            delivery_status: "delivered",
            created_at: "2026-11-27 12:00:00",
        },
        {
            contact_name: "Failed Contact",
            masked_phone_number: "•••• 3333",
            notification_type: "sms",
            delivery_status: "failed",
            created_at: "2026-11-27 12:00:00",
        },
    ];
    const { elements } = createHarness(201, notifications);

    await el(elements, "confirm-assistance").click();

    assert.match(
        el(elements, "voice-notification-summary").textContent,
        /SMS notification states: 1 pending, 1 in_flight, 1 submitted, 1 delivered, 1 failed/
    );
    assert.equal(
        el(elements, "voice-notification-list").children[0].children[0].textContent,
        "PENDING — notification processing has not completed"
    );
    assert.equal(
        el(elements, "voice-notification-list").children[1].children[0].textContent,
        "IN FLIGHT — a notification attempt is still being processed"
    );
    assert.equal(
        el(elements, "voice-notification-list").children[2].children[0].textContent,
        "SUBMITTED — provider accepted the request; delivery is not confirmed"
    );
    assert.equal(
        el(elements, "voice-notification-list").children[3].children[0].textContent,
        "DELIVERED — authenticated provider callback confirmed delivery"
    );
    assert.equal(
        el(elements, "voice-notification-list").children[4].children[0].textContent,
        "FAILED — the provider or application reported failure"
    );
    assert.doesNotMatch(
        el(elements, "voice-event-message").textContent,
        /No real notifications were delivered/
    );
    assert.doesNotMatch(
        el(elements, "voice-event-message").textContent,
        /No SMS messages were sent|No external notifications were sent/
    );
});

test("network failure remains uncertain and retry reuses the same idempotency key", async () => {
    let attempts = 0;
    const { elements, requests } = createHarness(201, [], async (url, options, payload) => {
        attempts += 1;
        if (attempts === 1) {
            throw new Error("request timed out");
        }
        return {
            ok: true,
            status: 200,
            async json() {
                return {
                    event_id: 17,
                    event_type: "test_mode_emergency",
                    trigger_reason: payload.trigger_reason,
                    test_mode: true,
                    idempotent: true,
                    created_at: "2026-11-27 12:00:00",
                    location: {
                        latitude: null,
                        longitude: null,
                        timestamp: null,
                        source: "unavailable",
                    },
                    notifications: [
                        {
                            contact_name: "Delivered Contact",
                            masked_phone_number: "•••• 2222",
                            notification_type: "sms",
                            delivery_status: "delivered",
                            created_at: "2026-11-27 12:00:00",
                        },
                    ],
                };
            },
        };
    });

    await el(elements, "confirm-assistance").click();
    assert.equal(el(elements, "voice-prototype-event").dataset.state, "unknown");
    assert.equal(el(elements, "voice-retry-event").hidden, false);

    await el(elements, "voice-retry-event").click();

    assert.equal(requests.length, 2);
    assert.equal(
        JSON.parse(requests[0].options.body).idempotency_key,
        JSON.parse(requests[1].options.body).idempotency_key
    );
    assert.equal(
        JSON.parse(requests[0].options.body).trigger_reason,
        JSON.parse(requests[1].options.body).trigger_reason
    );
    assert.equal(el(elements, "voice-prototype-event").dataset.state, "recorded");
    assert.equal(el(elements, "voice-prototype-event").dataset.eventId, "17");
    assert.equal(el(elements, "voice-retry-event").hidden, true);
    assert.equal(el(elements, "voice-notification-list").children[0].children[0].textContent,
        "DELIVERED — authenticated provider callback confirmed delivery");
});
