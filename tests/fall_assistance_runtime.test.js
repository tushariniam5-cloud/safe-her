import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";

const script = readFileSync(
    new URL("../app/static/js/fall_assistance.js", import.meta.url),
    "utf8"
);

function createHarness({
    supported = true,
    permission = "granted",
    audioSupported = true,
    fetchImpl = null,
} = {}) {
    const elements = new Map();
    const windowListeners = new Map();
    const documentListeners = new Map();
    const timeouts = new Map();
    const intervals = new Map();
    const requests = [];
    const audioState = { oscillators: [], contexts: [], timeline: [] };
    let nextTimerId = 0;
    let nextConfirmationId = 0;
    let document;

    function createElement() {
        return {
            hidden: false,
            disabled: false,
            value: "",
            textContent: "",
            dataset: {},
            attributes: {},
            listeners: {},
            children: [],
            className: "",
            addEventListener(name, callback) {
                this.listeners[name] = callback;
            },
            removeEventListener(name, callback) {
                if (this.listeners[name] === callback) {
                    delete this.listeners[name];
                }
            },
            click() {
                return this.listeners.click?.();
            },
            focus() {
                document.activeElement = this;
            },
            setAttribute(name, value) {
                this.attributes[name] = value;
            },
            setCustomValidity(message) {
                this.validationMessage = message;
            },
            reportValidity() {},
            append(...items) {
                this.children.push(...items);
            },
            insertBefore(item, before) {
                const index = this.children.indexOf(before);
                if (index === -1) {
                    this.children.push(item);
                } else {
                    this.children.splice(index, 0, item);
                }
            },
            get firstChild() {
                return this.children[0] || null;
            },
        };
    }

    [
        "fall-page",
        "fall-start",
        "fall-stop",
        "fall-manual-assistance",
        "fall-impact-threshold",
        "fall-impact-output",
        "fall-countdown-setting",
        "fall-status",
        "fall-sensor-details",
        "fall-audio-toggle",
        "fall-dialog-audio-toggle",
        "fall-audio-status",
        "fall-confirmation",
        "fall-confirmation-source",
        "fall-confirmation-copy",
        "fall-countdown",
        "fall-confirm",
        "fall-cancel",
        "fall-history-list",
        "fall-history-empty",
        "fall-toast",
    ].forEach((id) => elements.set(`#${id}`, createElement()));
    elements.get("#fall-page").dataset.confirmationEndpoint =
        "/fall-assistance/confirm";
    elements.get("#fall-page").dataset.csrfToken = "fall-test-csrf";
    elements.get("#fall-impact-threshold").value = "20";
    elements.get("#fall-countdown-setting").value = "15";
    elements.get("#fall-confirmation").hidden = true;
    elements.get("#fall-history-empty").hidden = false;
    elements.get("#fall-toast").hidden = true;

    class FakeParam {
        constructor() {
            this.values = [];
            this.ramps = [];
        }

        setValueAtTime(value) {
            this.values.push(value);
        }

        exponentialRampToValueAtTime(value) {
            this.ramps.push(value);
        }
    }

    class FakeAudioContext {
        constructor() {
            this.state = "suspended";
            this.currentTime = 0;
            this.destination = {};
            this.resumeCalls = 0;
            audioState.contexts.push(this);
            audioState.timeline.push("context-created");
        }

        resume() {
            this.resumeCalls += 1;
            this.state = "running";
            audioState.timeline.push("context-resumed");
            return Promise.resolve();
        }

        createGain() {
            return {
                gain: new FakeParam(),
                connect() {},
                disconnect() {},
            };
        }

        createOscillator() {
            const oscillator = {
                frequency: new FakeParam(),
                scheduledStops: 0,
                immediateStops: 0,
                connect(node) {
                    if (node.gain) {
                        this.connectedGain = node;
                    }
                },
                disconnect() {},
                start() {
                    audioState.timeline.push("tone-started");
                },
                stop(when) {
                    if (when === undefined) {
                        this.immediateStops += 1;
                    } else {
                        this.scheduledStops += 1;
                    }
                },
            };
            audioState.oscillators.push(oscillator);
            return oscillator;
        }
    }

    class FakeDeviceMotionEvent {}
    FakeDeviceMotionEvent.requestPermission = async () => permission;

    const window = {
        DeviceMotionEvent: supported ? FakeDeviceMotionEvent : undefined,
        AudioContext: audioSupported ? FakeAudioContext : undefined,
        isSecureContext: true,
        crypto: {
            randomUUID() {
                nextConfirmationId += 1;
                return `fall-confirmation-${nextConfirmationId}`;
            },
        },
        addEventListener(name, callback) {
            windowListeners.set(name, callback);
        },
        removeEventListener(name, callback) {
            if (windowListeners.get(name) === callback) {
                windowListeners.delete(name);
            }
        },
        setTimeout(callback, delay) {
            const id = ++nextTimerId;
            timeouts.set(id, { callback, delay });
            return id;
        },
        clearTimeout(id) {
            timeouts.delete(id);
        },
        setInterval(callback) {
            const id = ++nextTimerId;
            intervals.set(id, callback);
            audioState.timeline.push("countdown-started");
            return id;
        },
        clearInterval(id) {
            intervals.delete(id);
        },
        async fetch(url, options) {
            requests.push({ url, options });
            if (fetchImpl) {
                return fetchImpl(url, options);
            }
            const payload = JSON.parse(options.body);
            return {
                ok: true,
                status: 201,
                async json() {
                    return {
                        id: 41,
                        created_at: "2026-12-03 10:11:12",
                        created_at_iso: "2026-12-03T10:11:12Z",
                        trigger_type: payload.trigger_type,
                        confirmation_status: "confirmed",
                        delivery_status: "local_only",
                        created: true,
                    };
                },
            };
        },
    };
    document = {
        hidden: false,
        activeElement: null,
        addEventListener(name, callback) {
            documentListeners.set(name, callback);
        },
        removeEventListener(name, callback) {
            if (documentListeners.get(name) === callback) {
                documentListeners.delete(name);
            }
        },
        querySelector(selector) {
            return elements.get(selector);
        },
        createElement() {
            return createElement();
        },
    };

    runInNewContext(script, { window, document });
    return {
        elements,
        windowListeners,
        documentListeners,
        document,
        timeouts,
        intervals,
        requests,
        audioState,
        fallDetection: window.SafeHerFallDetection,
    };
}

async function flushPromises() {
    for (let turn = 0; turn < 8; turn += 1) {
        await Promise.resolve();
    }
}

test("normal synthetic movement does not cross the impact threshold", () => {
    const detector = createHarness().fallDetection.createMotionDetector();
    assert.equal(detector.process({ x: 1.5, y: 3, z: 8 }, 100), false);
    assert.equal(detector.process({ x: 5, y: 2, z: 9 }, 200), false);
});

test("a synthetic high-acceleration reading is a possible impact, not a diagnosis", () => {
    const detector = createHarness().fallDetection.createMotionDetector();
    assert.equal(detector.process({ x: 0, y: 0, z: 24 }, 100), true);
    assert.equal(detector.process({ x: 0, y: 0, z: 25 }, 200), false);
    detector.reset();
    assert.equal(detector.process({ x: 0, y: 0, z: 25 }, 300), true);
});

test("the configured impact threshold changes motion detection", async () => {
    const { elements, windowListeners } = createHarness();
    const threshold = elements.get("#fall-impact-threshold");
    threshold.value = "12";
    threshold.listeners.input();
    assert.equal(elements.get("#fall-impact-output").textContent, "12");

    await elements.get("#fall-start").click();
    windowListeners.get("devicemotion")({
        acceleration: { x: 0, y: 0, z: 13 },
        accelerationIncludingGravity: null,
        timeStamp: 100,
    });
    assert.equal(elements.get("#fall-confirmation").hidden, false);
});

test("unsupported motion sensing gives a usable manual-only status", async () => {
    const { elements } = createHarness({ supported: false });
    await elements.get("#fall-start").click();
    assert.equal(elements.get("#fall-status").dataset.state, "unavailable");
    assert.match(elements.get("#fall-status").textContent, /unavailable/);
});

test("denied motion permission does not start monitoring", async () => {
    const { elements, windowListeners } = createHarness({ permission: "denied" });
    await elements.get("#fall-start").click();
    assert.equal(elements.get("#fall-status").dataset.state, "denied");
    assert.equal(windowListeners.has("devicemotion"), false);
});

test("a supported API with no incoming readings reports the sensor unavailable", async () => {
    const { elements, timeouts } = createHarness();
    await elements.get("#fall-start").click();
    const timeout = Array.from(timeouts.values()).find((timer) => timer.delay === 4000);
    timeout.callback();
    assert.equal(elements.get("#fall-status").dataset.state, "unavailable");
    assert.match(elements.get("#fall-status").textContent, /No motion readings received/);
});

test("sensor prompt sounds on open and cancellation stops all audio without saving", async () => {
    const { elements, windowListeners, requests, audioState } = createHarness();
    await elements.get("#fall-start").click();
    windowListeners.get("devicemotion")({
        acceleration: { x: 0, y: 0, z: 25 },
        accelerationIncludingGravity: null,
        timeStamp: 20,
    });
    await flushPromises();
    assert.ok(audioState.oscillators.length > 0);
    assert.match(elements.get("#fall-confirmation-source").textContent, /SENSOR/);

    await elements.get("#fall-cancel").click();
    assert.ok(audioState.oscillators.some((oscillator) => oscillator.immediateStops > 0));
    assert.equal(requests.length, 0);
    assert.equal(elements.get("#fall-toast").hidden, true);
});

test("manual click initializes and resumes AudioContext before countdown and alert tone", async () => {
    const { elements, intervals, audioState } = createHarness();
    const opening = elements.get("#fall-manual-assistance").click();

    assert.deepEqual(audioState.timeline.slice(0, 2), [
        "context-created",
        "context-resumed",
    ]);
    assert.equal(intervals.size, 0);
    await opening;

    const toneStarted = audioState.timeline.indexOf("tone-started");
    const countdownStarted = audioState.timeline.indexOf("countdown-started");
    assert.ok(toneStarted >= 0);
    assert.ok(countdownStarted > toneStarted);
});

test("repeated countdown beeps recover and play if the device suspends AudioContext", async () => {
    const { elements, intervals, audioState } = createHarness();
    await elements.get("#fall-manual-assistance").click();
    await flushPromises();
    const audioContext = audioState.contexts[0];
    const countdown = Array.from(intervals.values())[0];
    const openingToneCount = audioState.timeline.filter(
        (entry) => entry === "tone-started"
    ).length;

    audioContext.state = "suspended";
    for (let second = 0; second < 3; second += 1) {
        countdown();
        await flushPromises();
    }
    assert.equal(audioContext.resumeCalls, 2);

    for (let beep = 0; beep < 2; beep += 1) {
        for (let second = 0; second < 3; second += 1) {
            countdown();
            await flushPromises();
        }
    }
    const playedToneCount = audioState.timeline.filter(
        (entry) => entry === "tone-started"
    ).length;
    assert.ok(
        playedToneCount >= openingToneCount + 3,
        "Expected three countdown tones after the opening alert."
    );
    await elements.get("#fall-cancel").click();
});

test("countdown beeps repeat and become louder and higher in the final seconds", async () => {
    const { elements, intervals, audioState } = createHarness();
    await elements.get("#fall-manual-assistance").click();
    await flushPromises();
    const countdown = Array.from(intervals.values())[0];
    const initialToneCount = audioState.oscillators.length;

    countdown();
    countdown();
    countdown();
    assert.equal(audioState.oscillators.length, initialToneCount + 1);
    assert.equal(audioState.oscillators.at(-1).frequency.values[0], 620);

    countdown();
    countdown();
    countdown();
    countdown();
    countdown();
    countdown();
    countdown();
    assert.equal(audioState.oscillators.at(-1).frequency.values[0], 820);

    countdown();
    countdown();
    const finalTone = audioState.oscillators.at(-1);
    assert.equal(finalTone.frequency.values[0], 1050);
    assert.equal(finalTone.connectedGain.gain.ramps[0], 0.28);
    await elements.get("#fall-cancel").click();
});

test("manual confirmation creates one local history row and announces its timestamp", async () => {
    const { elements, requests, audioState } = createHarness();
    elements.get("#fall-countdown-setting").value = "5";
    elements.get("#fall-countdown-setting").listeners.change();
    await elements.get("#fall-manual-assistance").click();
    await flushPromises();
    assert.match(elements.get("#fall-confirmation-source").textContent, /MANUAL/);
    assert.equal(elements.get("#fall-countdown").textContent, "5");

    const confirming = elements.get("#fall-confirm").click();
    assert.ok(audioState.oscillators.some((oscillator) => oscillator.immediateStops > 0));
    await confirming;
    await elements.get("#fall-confirm").click();

    assert.equal(requests.length, 1);
    assert.equal(requests[0].url, "/fall-assistance/confirm");
    assert.equal(requests[0].options.headers["X-CSRF-Token"], "fall-test-csrf");
    assert.equal(JSON.parse(requests[0].options.body).trigger_type, "manual");
    assert.equal(elements.get("#fall-history-list").children.length, 1);
    assert.equal(elements.get("#fall-history-empty").hidden, true);
    assert.match(elements.get("#fall-toast").textContent, /Manual assistance confirmation recorded locally/);
    assert.match(elements.get("#fall-toast").textContent, /2026/);
    assert.match(elements.get("#fall-status").textContent, /No emergency alert was sent/);
});

test("mute prevents alert and countdown sounds; unmute is available in the prompt", async () => {
    const { elements, audioState } = createHarness();
    await elements.get("#fall-audio-toggle").click();
    await elements.get("#fall-manual-assistance").click();
    await flushPromises();
    assert.equal(elements.get("#fall-dialog-audio-toggle").attributes["aria-pressed"], "true");
    assert.equal(audioState.oscillators.length, 0);

    await elements.get("#fall-dialog-audio-toggle").click();
    await flushPromises();
    assert.equal(elements.get("#fall-audio-toggle").attributes["aria-pressed"], "false");
    assert.ok(audioState.oscillators.length > 0);
    await elements.get("#fall-cancel").click();
});

test("audio unavailability is reported while the visual confirmation remains usable", async () => {
    const { elements } = createHarness({ audioSupported: false });
    await elements.get("#fall-manual-assistance").click();
    await flushPromises();
    assert.equal(elements.get("#fall-confirmation").hidden, false);
    assert.equal(elements.get("#fall-audio-status").dataset.state, "unavailable");
    await elements.get("#fall-cancel").click();
});

test("countdown expiry stops audio and creates no history request", async () => {
    const { elements, intervals, requests, audioState } = createHarness();
    elements.get("#fall-countdown-setting").value = "5";
    await elements.get("#fall-manual-assistance").click();
    await flushPromises();
    const countdown = Array.from(intervals.values())[0];
    for (let second = 0; second < 5; second += 1) {
        countdown();
    }
    assert.ok(audioState.oscillators.some((oscillator) => oscillator.immediateStops > 0));
    assert.equal(elements.get("#fall-confirmation").hidden, true);
    assert.equal(requests.length, 0);
});

test("page hide and page close stop audio and dismiss the pending prompt", async () => {
    const hiddenPage = createHarness();
    await hiddenPage.elements.get("#fall-manual-assistance").click();
    await flushPromises();
    hiddenPage.document.hidden = true;
    hiddenPage.documentListeners.get("visibilitychange")();
    assert.ok(
        hiddenPage.audioState.oscillators.some(
            (oscillator) => oscillator.immediateStops > 0
        )
    );
    assert.equal(hiddenPage.elements.get("#fall-confirmation").hidden, true);

    const closingPage = createHarness();
    await closingPage.elements.get("#fall-manual-assistance").click();
    await flushPromises();
    closingPage.windowListeners.get("pagehide")();
    assert.ok(
        closingPage.audioState.oscillators.some(
            (oscillator) => oscillator.immediateStops > 0
        )
    );
    assert.equal(closingPage.elements.get("#fall-confirmation").hidden, true);
});

test("confirmation toast automatically dismisses", async () => {
    const { elements, timeouts } = createHarness();
    await elements.get("#fall-manual-assistance").click();
    await elements.get("#fall-confirm").click();
    assert.equal(elements.get("#fall-toast").hidden, false);
    const dismissal = Array.from(timeouts.values()).find((timer) => timer.delay === 7000);
    dismissal.callback();
    assert.equal(elements.get("#fall-toast").hidden, true);
});
