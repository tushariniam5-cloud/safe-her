import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";

const script = readFileSync(
    new URL("../app/static/js/manual_sos.js", import.meta.url),
    "utf8"
);
const locationScript = readFileSync(
    new URL("../app/static/js/sos_location.js", import.meta.url),
    "utf8"
);

function response(
    status = 201,
    idempotent = false,
    notifications = [],
    location = {
        latitude: null,
        longitude: null,
        timestamp: null,
        source: "unavailable",
    }
) {
    return {
        ok: status >= 200 && status < 300,
        status,
        async json() {
            return status >= 400
                ? { error: "event request rejected" }
                : {
                    event_id: 23,
                    event_type: "test_mode_emergency",
                    trigger_reason: "manual",
                    test_mode: true,
                    idempotent,
                    created_at: "2026-12-03 12:00:00",
                    location,
                    notifications,
                };
        },
    };
}

function createHarness(
    fetchImpl = async () => response(),
    geolocation = null,
    savedLocationStatusResponse = async () => ({
        ok: true,
        async json() {
            return { timestamp: null, fresh: false };
        },
    }),
    options = {}
) {
    const elements = new Map();
    const requests = [];
    const statusRequests = [];
    const intervals = new Map();
    const audioContexts = [];
    const windowListeners = {};
    let now = 1_000_000;
    let nextIntervalId = 0;

    function createElement() {
        return {
            hidden: false,
            disabled: false,
            open: false,
            className: "",
            textContent: "",
            dataset: {},
            listeners: {},
            children: [],
            parentNode: null,
            addEventListener(name, callback) {
                this.listeners[name] = callback;
            },
            replaceChildren() {
                this.children.forEach((child) => {
                    child.parentNode = null;
                });
                this.children = [];
            },
            append(...children) {
                children.forEach((child) => this.appendChild(child));
            },
            appendChild(child) {
                child.parentNode = this;
                this.children.push(child);
            },
            prepend(child) {
                child.parentNode = this;
                this.children.unshift(child);
            },
            remove() {
                if (!this.parentNode) {
                    return;
                }
                this.parentNode.children = this.parentNode.children.filter(
                    (child) => child !== this
                );
                this.parentNode = null;
            },
            click() {
                return this.listeners.click?.();
            },
            dispatch(name, event) {
                return this.listeners[name]?.(event);
            },
            showModal() {
                this.open = true;
            },
            close() {
                this.open = false;
            },
        };
    }

    [
        "dashboard",
        "manual-sos-button",
        "manual-sos-dialog",
        "manual-sos-confirm",
        "manual-sos-cancel",
        "sos-status",
        "manual-sos-dialog-status",
        "manual-sos-notification-results",
        "manual-sos-event-details",
        "manual-sos-notification-summary",
        "manual-sos-location-summary",
        "manual-sos-notification-list",
        "manual-sos-countdown-remaining",
        "manual-sos-audio-status",
        "emergency-history-list",
        "emergency-history-empty",
    ].forEach((id) => elements.set(`#${id}`, createElement()));
    elements.get("#dashboard").dataset.eventEndpoint =
        "/api/v1/emergency-events";
    elements.get("#dashboard").dataset.savedLocationStatusEndpoint =
        "/api/v1/location/status";
    elements.get("#dashboard").dataset.csrfToken = "manual-test-csrf";
    elements.get("#manual-sos-dialog-status").hidden = true;

    class FakeAudioContext {
        constructor() {
            this.state = "suspended";
            this.currentTime = 0;
            this.destination = {};
            this.resumeCalls = 0;
            this.startedFrequencies = [];
            this.oscillators = [];
            audioContexts.push(this);
        }

        resume() {
            this.resumeCalls += 1;
            if (options.audioBlocked) {
                return Promise.reject(new Error("Audio playback is blocked."));
            }
            this.state = "running";
            return Promise.resolve();
        }

        createOscillator() {
            const record = { frequency: null, stopArguments: [] };
            const oscillator = {
                type: "",
                frequency: {
                    setValueAtTime(value) {
                        record.frequency = value;
                    },
                },
                onended: null,
                connect() {},
                disconnect() {},
                start() {
                    audioContext.startedFrequencies.push(record.frequency);
                },
                stop(...args) {
                    record.stopArguments.push(args[0]);
                },
            };
            const audioContext = this;
            this.oscillators.push(record);
            Object.defineProperty(record, "node", { value: oscillator });
            return oscillator;
        }

        createGain() {
            return {
                gain: {
                    setValueAtTime() {},
                    exponentialRampToValueAtTime() {},
                },
                connect() {},
                disconnect() {},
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
        setInterval(callback, delay) {
            const id = ++nextIntervalId;
            intervals.set(id, { callback, delay, nextAt: now + delay });
            return id;
        },
        clearInterval(id) {
            intervals.delete(id);
        },
        Date: { now: () => now },
        addEventListener(name, callback) {
            windowListeners[name] = callback;
        },
        crypto: {
            randomUUID: () => "manual-activation-key",
        },
        async fetch(url, options) {
            if (url === "/api/v1/location/status") {
                statusRequests.push({ url, options });
                return typeof savedLocationStatusResponse === "function"
                    ? savedLocationStatusResponse(url, options)
                    : savedLocationStatusResponse;
            }
            requests.push({ url, options });
            return fetchImpl(url, options);
        },
    };
    if (!options.audioUnavailable) {
        window.AudioContext = FakeAudioContext;
    }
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
    runInNewContext(script, { window, document, Uint8Array });
    async function advanceTime(duration) {
        const target = now + duration;
        while (true) {
            const next = Array.from(intervals.entries())
                .filter(([, timer]) => timer.nextAt <= target)
                .sort((left, right) => left[1].nextAt - right[1].nextAt)[0];
            if (!next) {
                break;
            }
            const [id, timer] = next;
            now = timer.nextAt;
            timer.nextAt += timer.delay;
            const result = timer.callback();
            if (result && typeof result.then === "function") {
                await result;
            }
            if (!intervals.has(id)) {
                continue;
            }
        }
        now = target;
    }

    return {
        elements,
        requests,
        statusRequests,
        intervals,
        audioContexts,
        windowListeners,
        advanceTime,
    };
}

function element(elements, id) {
    return elements.get(`#${id}`);
}

async function flushPromises() {
    await new Promise((resolve) => setImmediate(resolve));
}

test("manual SOS countdown begins at 15 seconds and plays an opening alert", async () => {
    const harness = createHarness();
    const { elements, intervals, audioContexts } = harness;

    element(elements, "manual-sos-button").click();
    assert.equal(element(elements, "manual-sos-dialog").open, true);
    assert.equal(
        element(elements, "manual-sos-countdown-remaining").textContent,
        "15"
    );
    assert.equal(intervals.size, 1);
    await flushPromises();
    assert.equal(audioContexts.length, 1);
    assert.equal(audioContexts[0].resumeCalls, 1);
    assert.deepEqual(audioContexts[0].startedFrequencies, [740]);
});

test("manual SOS cancellation stops its timer and sounds without creating an event", async () => {
    const harness = createHarness();
    const { elements, requests, intervals, audioContexts, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();
    element(elements, "manual-sos-cancel").click();
    await advanceTime(15_000);

    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.equal(element(elements, "sos-status").dataset.state, "cancelled");
    assert.equal(requests.length, 0);
    assert.equal(intervals.size, 0);
    assert.ok(
        audioContexts[0].oscillators.some((oscillator) =>
            oscillator.stopArguments.includes(undefined)
        )
    );
});

test("Escape cancels the Manual SOS countdown without submitting an event", async () => {
    const harness = createHarness();
    const { elements, requests, intervals, advanceTime } = harness;
    let prevented = false;

    element(elements, "manual-sos-button").click();
    element(elements, "manual-sos-dialog").dispatch("cancel", {
        preventDefault() {
            prevented = true;
        },
    });
    await advanceTime(15_000);

    assert.equal(prevented, true);
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.equal(element(elements, "sos-status").dataset.state, "cancelled");
    assert.equal(requests.length, 0);
    assert.equal(intervals.size, 0);
});

test("countdown beeps repeat and become more noticeable in the final five seconds", async () => {
    const harness = createHarness();
    const { elements, audioContexts, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();
    await advanceTime(3_000);
    assert.equal(audioContexts[0].startedFrequencies.length, 4);
    assert.ok(audioContexts[0].startedFrequencies.includes(620));

    await advanceTime(7_000);
    assert.ok(audioContexts[0].startedFrequencies.includes(860));
    assert.equal(
        element(elements, "manual-sos-countdown-remaining").textContent,
        "5"
    );
});

test("suspended audio resumes for countdown beeps while monitoring continues", async () => {
    const harness = createHarness();
    const { elements, audioContexts, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();
    audioContexts[0].state = "suspended";
    await advanceTime(1_000);
    await flushPromises();

    assert.equal(audioContexts[0].resumeCalls, 2);
    assert.ok(audioContexts[0].startedFrequencies.includes(620));
    assert.equal(
        element(elements, "manual-sos-countdown-remaining").textContent,
        "14"
    );
});

test("unavailable audio leaves the visual countdown and automatic request active", async () => {
    const harness = createHarness(
        undefined,
        null,
        undefined,
        { audioUnavailable: true }
    );
    const { elements, requests, intervals, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    assert.equal(intervals.size, 1);
    assert.equal(
        element(elements, "manual-sos-audio-status").dataset.state,
        "unavailable"
    );
    await advanceTime(15_000);

    assert.equal(requests.length, 1);
    assert.equal(element(elements, "sos-status").dataset.state, "success");
});

test("blocked audio is reported without stopping the visual countdown", async () => {
    const harness = createHarness(
        undefined,
        null,
        undefined,
        { audioBlocked: true }
    );
    const { elements, intervals } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();

    assert.equal(intervals.size, 1);
    assert.equal(
        element(elements, "manual-sos-audio-status").dataset.state,
        "unavailable"
    );
    assert.match(
        element(elements, "manual-sos-audio-status").textContent,
        /visual countdown will continue/
    );
});

test("page exit stops Manual SOS sounds and countdown without submitting", async () => {
    const harness = createHarness();
    const {
        elements,
        requests,
        intervals,
        audioContexts,
        windowListeners,
        advanceTime,
    } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();
    windowListeners.pagehide();
    await advanceTime(15_000);

    assert.equal(intervals.size, 0);
    assert.equal(requests.length, 0);
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.ok(
        audioContexts[0].oscillators.some((oscillator) =>
            oscillator.stopArguments.includes(undefined)
        )
    );
});

test("timeout submits one Manual SOS event and immediately updates history", async () => {
    const notifications = [
        {
            contact_name: "Primary Contact",
            delivery_status: "submitted",
            notification_type: "sms",
            provider_name: "mock",
            masked_phone_number: "•••• 1234",
            error_message: null,
        },
    ];
    const freshLocation = {
        latitude: 51.5074,
        longitude: -0.1278,
        timestamp: "2026-12-03T11:59:00Z",
        source: "fresh",
    };
    const harness = createHarness(
        async () => response(201, false, notifications, freshLocation),
        {
            getCurrentPosition(success) {
                success({
                    coords: {
                        latitude: freshLocation.latitude,
                        longitude: freshLocation.longitude,
                    },
                    timestamp: Date.parse(freshLocation.timestamp),
                });
            },
        }
    );
    const { elements, requests, audioContexts, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();
    await advanceTime(15_000);

    assert.equal(requests.length, 1);
    assert.deepEqual(JSON.parse(requests[0].options.body), {
        event_type: "test_mode_emergency",
        trigger_reason: "manual",
        idempotency_key: "manual-activation-key",
        location: {
            latitude: freshLocation.latitude,
            longitude: freshLocation.longitude,
            captured_at: "2026-12-03T11:59:00.000Z",
        },
    });
    assert.equal(element(elements, "sos-status").dataset.state, "success");
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.equal(element(elements, "emergency-history-list").children.length, 1);
    assert.equal(element(elements, "emergency-history-empty").hidden, true);
    const historyEvent = element(elements, "emergency-history-list").children[0];
    assert.equal(historyEvent.dataset.eventId, "23");
    assert.match(
        historyEvent.children[0].children[0].children[1].textContent,
        /2026-12-03 12:00:00 UTC/
    );
    assert.match(historyEvent.children[0].children[1].textContent, /Fresh location/);
    const historyNotification =
        historyEvent.children[1].children[0].children[1];
    assert.equal(historyNotification.dataset.state, "submitted");
    assert.match(historyNotification.textContent, /^SUBMITTED/);
    assert.doesNotMatch(historyNotification.textContent, /DELIVERED/);
    assert.match(
        historyEvent.children[1].children[0].children[0].children[0].textContent,
        /•••• 1234/
    );
    assert.ok(
        audioContexts[0].oscillators.some((oscillator) =>
            oscillator.stopArguments.includes(undefined)
        )
    );
});

test("duplicate timer callbacks cannot submit a second Manual SOS event", async () => {
    const harness = createHarness();
    const { elements, requests, intervals, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    const timerCallback = Array.from(intervals.values())[0].callback;
    await advanceTime(15_000);
    timerCallback();
    timerCallback();

    assert.equal(requests.length, 1);
    assert.equal(element(elements, "sos-status").dataset.state, "success");
});

test("timeout network uncertainty remains explicit and retry reuses the event key", async () => {
    let attempts = 0;
    const harness = createHarness(async () => {
        attempts += 1;
        if (attempts === 1) {
            throw new Error("request timed out");
        }
        return response(200, true);
    });
    const { elements, requests, advanceTime } = harness;

    element(elements, "manual-sos-button").click();
    await advanceTime(15_000);
    assert.equal(requests.length, 1);
    assert.equal(element(elements, "sos-status").dataset.state, "unknown");
    assert.match(element(elements, "sos-status").textContent, /Outcome unknown/);
    assert.equal(element(elements, "manual-sos-dialog").open, true);

    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 2);
    assert.equal(
        JSON.parse(requests[0].options.body).idempotency_key,
        JSON.parse(requests[1].options.body).idempotency_key
    );
    assert.equal(element(elements, "sos-status").dataset.state, "duplicate");
    assert.match(
        element(elements, "sos-status").textContent,
        /No duplicate event/
    );
});

test("explicit submission stops countdown and sounds and blocks cancellation", async () => {
    let resolveEvent;
    const harness = createHarness(
        () =>
            new Promise((resolve) => {
                resolveEvent = resolve;
            })
    );
    const { elements, intervals, audioContexts } = harness;

    element(elements, "manual-sos-button").click();
    await flushPromises();
    const submission = element(elements, "manual-sos-confirm").click();
    element(elements, "manual-sos-cancel").click();
    for (let attempt = 0; attempt < 10 && !resolveEvent; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 0));
    }

    assert.equal(intervals.size, 0);
    assert.equal(element(elements, "manual-sos-dialog").open, true);
    assert.equal(element(elements, "manual-sos-cancel").disabled, true);
    assert.equal(typeof resolveEvent, "function");
    assert.ok(
        audioContexts[0].oscillators.some((oscillator) =>
            oscillator.stopArguments.includes(undefined)
        )
    );
    resolveEvent(response());
    await submission;
});

test("manual SOS displays simulated status returned by the server", async () => {
    const { elements, requests } = createHarness(async () =>
        response(201, false, [
            {
                contact_name: "Test Contact",
                masked_phone_number: "•••• 1234",
                notification_type: "sms",
                delivery_status: "simulated",
            },
        ])
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 1);
    assert.equal(requests[0].url, "/api/v1/emergency-events");
    assert.equal(requests[0].options.credentials, "same-origin");
    assert.equal(
        requests[0].options.headers["X-CSRF-Token"],
        "manual-test-csrf"
    );
    assert.deepEqual(JSON.parse(requests[0].options.body), {
        event_type: "test_mode_emergency",
        trigger_reason: "manual",
        idempotency_key: "manual-activation-key",
        location: null,
    });
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.equal(element(elements, "sos-status").dataset.state, "success");
    assert.match(element(elements, "sos-status").textContent, /recorded/);
    assert.equal(element(elements, "manual-sos-notification-results").hidden, false);
    assert.match(
        element(elements, "manual-sos-notification-list").children[0].children[0].textContent,
        /SIMULATED — no real SMS was sent/
    );
});

test("Manual SOS accepts the actual 201 top-level response without location", async () => {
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
    const { elements, requests } = createHarness(async (url, options) => ({
        ok: true,
        status: 201,
        async json() {
            return {
                event_id: 9,
                event_type: "test_mode_emergency",
                idempotent: false,
                test_mode: true,
                created_at: createdAt,
                trigger_reason: "manual",
                notifications,
            };
        },
    }));

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 1);
    assert.equal(element(elements, "sos-status").dataset.state, "success");
    assert.equal(
        element(elements, "manual-sos-event-details").textContent,
        `Event ID 9 · created at ${createdAt}`
    );
    assert.match(
        element(elements, "manual-sos-notification-summary").textContent,
        /2 simulated/
    );
    const rows = element(elements, "manual-sos-notification-list").children;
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
        element(elements, "manual-sos-location-summary").textContent,
        /Location details were not returned by the server; attachment cannot be verified/
    );
});

test("manual SOS displays each server-reported notification status", async () => {
    const statuses = ["pending", "submitted", "delivered", "failed", "unknown"];
    const { elements } = createHarness(async () =>
        response(
            201,
            false,
            statuses.map((delivery_status) => ({
                contact_name: `${delivery_status} contact`,
                masked_phone_number: "•••• 1234",
                notification_type: "sms",
                delivery_status,
            }))
        )
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    const items = element(elements, "manual-sos-notification-list").children;
    assert.equal(items.length, statuses.length);
    [
        /PENDING — notification processing has not completed/,
        /SUBMITTED — provider accepted the request; delivery is not confirmed/,
        /DELIVERED — authenticated provider callback confirmed delivery/,
        /FAILED — the provider or application reported failure/,
        /UNKNOWN — the outcome cannot be confidently determined/,
    ].forEach((expected, index) => {
        assert.match(items[index].children[0].textContent, expected);
    });
});

test("manual SOS confirmation uses CSRF protection and reports no records returned", async () => {
    const { elements, requests } = createHarness();

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 1);
    assert.equal(requests[0].url, "/api/v1/emergency-events");
    assert.equal(requests[0].options.credentials, "same-origin");
    assert.equal(
        requests[0].options.headers["X-CSRF-Token"],
        "manual-test-csrf"
    );
    assert.deepEqual(JSON.parse(requests[0].options.body), {
        event_type: "test_mode_emergency",
        trigger_reason: "manual",
        idempotency_key: "manual-activation-key",
        location: null,
    });
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.equal(element(elements, "sos-status").dataset.state, "success");
    assert.match(element(elements, "sos-status").textContent, /recorded/);
    assert.match(
        element(elements, "manual-sos-notification-summary").textContent,
        /no notification records/
    );
});

test("manual SOS retry reuses its key and displays duplicate status", async () => {
    let attempts = 0;
    const { elements, requests } = createHarness(async () => {
        attempts += 1;
        return attempts === 1 ? response(503) : response(200, true);
    });

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();
    assert.equal(element(elements, "manual-sos-dialog").open, true);
    assert.equal(element(elements, "sos-status").dataset.state, "unknown");
    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 2);
    assert.equal(
        JSON.parse(requests[0].options.body).idempotency_key,
        JSON.parse(requests[1].options.body).idempotency_key
    );
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.equal(element(elements, "sos-status").dataset.state, "duplicate");
    assert.match(element(elements, "sos-status").textContent, /No duplicate event/);
});

test("manual SOS retries an uncertain outcome with the same event identifier", async () => {
    let attempts = 0;
    const { elements, requests } = createHarness(async () => {
        attempts += 1;
        if (attempts === 1) {
            throw new Error("request timed out");
        }
        return response(200, true, [
            {
                contact_name: "Test Contact",
                masked_phone_number: "•••• 1234",
                notification_type: "sms",
                delivery_status: "delivered",
            },
        ]);
    });

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();
    assert.equal(element(elements, "sos-status").dataset.state, "unknown");
    assert.match(element(elements, "sos-status").textContent, /Outcome unknown/);
    assert.equal(element(elements, "manual-sos-dialog").open, true);

    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 2);
    assert.equal(
        JSON.parse(requests[0].options.body).idempotency_key,
        JSON.parse(requests[1].options.body).idempotency_key
    );
    assert.equal(element(elements, "sos-status").dataset.state, "duplicate");
    assert.equal(element(elements, "manual-sos-dialog").open, false);
    assert.match(
        element(elements, "manual-sos-notification-list").children[0].children[0].textContent,
        /DELIVERED — authenticated provider callback confirmed delivery/
    );
});

test("manual SOS attaches a fresh browser location to the event request", async () => {
    const capturedAt = new Date().toISOString();
    const freshLocation = {
        latitude: 51.5074,
        longitude: -0.1278,
        captured_at: capturedAt,
    };
    const { elements, requests } = createHarness(
        async () =>
            response(201, false, [], {
                latitude: freshLocation.latitude,
                longitude: freshLocation.longitude,
                timestamp: capturedAt,
                source: "fresh",
            }),
        {
            getCurrentPosition(success) {
                success({
                    coords: freshLocation,
                    timestamp: Date.parse(capturedAt),
                });
            },
        }
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.deepEqual(
        JSON.parse(requests[0].options.body).location,
        freshLocation
    );
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /Fresh browser location attached: 51\.507400, -0\.127800/
    );
});

test("manual SOS uses and labels the saved last-known location after permission denial", async () => {
    const savedTimestamp = "2026-11-30T12:00:00.000Z";
    const { elements, requests } = createHarness(
        async () =>
            response(201, false, [], {
                latitude: 40.7128,
                longitude: -74.006,
                timestamp: savedTimestamp,
                source: "saved",
            }),
        {
            getCurrentPosition(success, error) {
                error({ code: 1 });
            },
        }
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /permission was denied/
    );
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /Saved last-known location \(not live\)/
    );
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /2026-11-30T12:00:00.000Z/
    );
});

test("manual SOS uses a recent saved location without another GPS request", async () => {
    const savedTimestamp = new Date(Date.now() - 60_000).toISOString();
    let locationRequested = false;
    const savedLocation = {
        latitude: 40.7128,
        longitude: -74.006,
        timestamp: savedTimestamp,
        source: "saved",
    };
    const { elements, requests, statusRequests } = createHarness(
        async () => response(201, false, [], savedLocation),
        {
            getCurrentPosition() {
                locationRequested = true;
            },
        },
        async () => ({
            ok: true,
            async json() {
                return { timestamp: savedTimestamp, fresh: true };
            },
        })
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(locationRequested, false);
    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.equal(statusRequests.length, 1);
    assert.equal(statusRequests[0].options.method, "GET");
    assert.equal(statusRequests[0].options.credentials, "same-origin");
    assert.equal(
        statusRequests[0].options.headers["X-CSRF-Token"],
        "manual-test-csrf"
    );
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /Saved last-known location \(not live\)/
    );
});

test("manual SOS uses the server-saved location after a fresh lookup times out", async () => {
    const savedTimestamp = new Date(Date.now() - 60_000).toISOString();
    const { elements, requests } = createHarness(
        async () =>
            response(201, false, [], {
                latitude: 40.7128,
                longitude: -74.006,
                timestamp: savedTimestamp,
                source: "saved",
            }),
        {
            getCurrentPosition(success, error) {
                error({ code: 3 });
            },
        }
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /browser location request timed out/
    );
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /Saved last-known location \(not live\)/
    );
});

test("manual SOS proceeds without location when fresh lookup times out and nothing is saved", async () => {
    const { elements, requests } = createHarness(
        async () => response(),
        {
            getCurrentPosition(success, error) {
                error({ code: 3 });
            },
        }
    );

    element(elements, "manual-sos-button").click();
    await element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 1);
    assert.equal(JSON.parse(requests[0].options.body).location, null);
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /request timed out/
    );
    assert.match(
        element(elements, "manual-sos-location-summary").textContent,
        /recorded without location/
    );
});

test("a second confirmation while saving does not submit another request", async () => {
    let resolveFetch;
    const { elements, requests } = createHarness(
        () =>
            new Promise((resolve) => {
                resolveFetch = resolve;
            })
    );

    element(elements, "manual-sos-button").click();
    const firstRequest = element(elements, "manual-sos-confirm").click();
    await new Promise((resolve) => setImmediate(resolve));
    element(elements, "manual-sos-confirm").click();

    assert.equal(requests.length, 1);
    assert.equal(element(elements, "sos-status").dataset.state, "duplicate");
    resolveFetch(response());
    await firstRequest;
    assert.equal(element(elements, "sos-status").dataset.state, "success");
});
