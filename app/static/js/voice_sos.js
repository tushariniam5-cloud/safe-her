const languageSelect = document.querySelector("#voice-language");
const startButton = document.querySelector("#start-voice-detection");
const stopButton = document.querySelector("#stop-voice-detection");
const statusMessage = document.querySelector("#voice-status");
const transcriptOutput = document.querySelector("#voice-transcript");
const languageNote = document.querySelector("#voice-language-note");
const confirmationPanel = document.querySelector("#voice-confirmation");
const matchedTranscript = document.querySelector("#voice-matched-transcript");
const countdownOutput = document.querySelector("#voice-countdown");
const confirmButton = document.querySelector("#confirm-assistance");
const cancelButton = document.querySelector("#cancel-assistance");
const prototypeEvent = document.querySelector("#voice-prototype-event");
const prototypeEventMessage = document.querySelector("#voice-event-message");
const prototypeEventLocation = document.querySelector("#voice-event-location");
const eventStatusBadge = document.querySelector("#voice-event-status-badge");
const contactsProcessed = document.querySelector("#voice-contacts-processed");
const simulatedSmsCount = document.querySelector("#voice-simulated-sms-count");
const eventTimestamp = document.querySelector("#voice-event-timestamp");
const notificationResults = document.querySelector("#voice-notification-results");
const notificationSummary = document.querySelector("#voice-notification-summary");
const notificationList = document.querySelector("#voice-notification-list");
const retryEventButton = document.querySelector("#voice-retry-event");
const alarmStatusNote = document.querySelector("#alarm-status-note");
const voicePage = document.querySelector("#voice-page");
const emergencyEventEndpoint = voicePage.dataset.eventEndpoint;
const savedLocationStatusEndpoint =
    voicePage.dataset.savedLocationStatusEndpoint;
const csrfToken = voicePage.dataset.csrfToken;

const CONFIRMATION_SECONDS = 15;
const EMERGENCY_PHRASES = Object.freeze([
    "help",
    "help me",
    "save me",
    "bachao",
    "बचाओ",
    "मदद",
    "मदद करो",
    "ಸಹಾಯ",
    "ಸಹಾಯ ಮಾಡಿ",
    "ಕಾಪಾಡಿ",
    "ಉಳಿಸಿ",
    "ರಕ್ಷಿಸಿ",
    "ಪಾರುಮಾಡಿ",
]);
const Recognition =
    window.SpeechRecognition || window.webkitSpeechRecognition || null;
const notificationStatusDetails = Object.freeze({
    pending: "PENDING — notification processing has not completed",
    in_flight: "IN FLIGHT — a notification attempt is still being processed",
    simulated: "SIMULATED — no real SMS was sent",
    submitted: "SUBMITTED — provider accepted the request; delivery is not confirmed",
    delivered: "DELIVERED — authenticated provider callback confirmed delivery",
    failed: "FAILED — the provider or application reported failure",
    unknown: "UNKNOWN — the outcome cannot be confidently determined",
});

let recognition = null;
let isListening = false;
let countdownTimer = null;
let handledTranscripts = new Set();
let prototypeEmergencyEvent = null;
let pendingLanguage = null;
let pendingIdempotencyKey = null;
let confirmationSequence = 0;
let activeConfirmationId = null;

// ---------------------------------------------------------------------------
// Alarm — Web Audio API buzzer.
// Built on AudioContext so it works without a media file and without
// requiring autoplay permission (it is started inside the confirmation
// handler which runs after a user-gesture-initiated speech recognition
// event, satisfying browser autoplay policies).
// ---------------------------------------------------------------------------
const AlarmPlayer = (() => {
    let _ctx = null;
    let _gainNode = null;
    let _oscillators = [];
    let _lfoGain = null;
    let _lfo = null;
    let _running = false;

    function _createContext() {
        if (_ctx) return _ctx;
        try {
            _ctx = new (window.AudioContext || window.webkitAudioContext)();
        } catch (_) {
            _ctx = null;
        }
        return _ctx;
    }

    function start() {
        if (_running) return;
        const ctx = _createContext();
        if (!ctx) {
            _reportUnavailable("Web Audio API is not supported in this browser.");
            return;
        }
        // Resume suspended context (required after user gesture in some browsers).
        if (ctx.state === "suspended") {
            ctx.resume().catch(() => {});
        }

        try {
            // Master gain — provides overall volume control.
            _gainNode = ctx.createGain();
            _gainNode.gain.setValueAtTime(0.35, ctx.currentTime);
            _gainNode.connect(ctx.destination);

            // LFO (low-frequency oscillator) makes the alarm pulse rhythmically.
            _lfo = ctx.createOscillator();
            _lfo.type = "square";
            _lfo.frequency.setValueAtTime(2.5, ctx.currentTime); // 2.5 Hz pulse
            _lfoGain = ctx.createGain();
            _lfoGain.gain.setValueAtTime(0.3, ctx.currentTime);
            _lfo.connect(_lfoGain);
            _lfoGain.connect(_gainNode.gain);
            _lfo.start();

            // Two oscillators at slightly different frequencies for a siren effect.
            const freqs = [880, 1100];
            _oscillators = freqs.map((freq) => {
                const osc = ctx.createOscillator();
                osc.type = "sawtooth";
                osc.frequency.setValueAtTime(freq, ctx.currentTime);
                // Sweep each oscillator up and down over 0.6 s.
                osc.frequency.setTargetAtTime(freq * 1.18, ctx.currentTime, 0.3);
                osc.connect(_gainNode);
                osc.start();
                return osc;
            });

            _running = true;
            _reportAvailable();
        } catch (err) {
            _reportUnavailable("Alarm could not start: " + err.message);
        }
    }

    function stop() {
        if (!_running) return;
        _running = false;
        try {
            if (_lfo) { _lfo.stop(); _lfo.disconnect(); }
            if (_lfoGain) { _lfoGain.disconnect(); }
            _oscillators.forEach((o) => { try { o.stop(); o.disconnect(); } catch (_) {} });
            if (_gainNode) { _gainNode.disconnect(); }
        } catch (_) {}
        _oscillators = [];
        _lfo = null;
        _lfoGain = null;
        _gainNode = null;
    }

    function _reportAvailable() {
        if (!alarmStatusNote) return;
        alarmStatusNote.textContent = "Alarm is active.";
        alarmStatusNote.dataset.state = "active";
    }

    function _reportUnavailable(reason) {
        if (!alarmStatusNote) return;
        alarmStatusNote.textContent = "Alarm unavailable: " + reason;
        alarmStatusNote.dataset.state = "unavailable";
    }

    function clearNote() {
        if (!alarmStatusNote) return;
        alarmStatusNote.textContent = "";
        alarmStatusNote.dataset.state = "";
    }

    return { start, stop, clearNote };
})();

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function setStatus(message, state) {
    statusMessage.textContent = message;
    statusMessage.dataset.state = state;
}

function updateControls() {
    const confirmationPending = !confirmationPanel.hidden;
    startButton.disabled = isListening || confirmationPending || !Recognition;
    stopButton.disabled = !isListening;
    languageSelect.disabled = isListening || confirmationPending;
}

function tokenize(value) {
    return value.toLocaleLowerCase().match(/[\p{L}\p{N}\p{M}]+/gu) || [];
}

function findEmergencyPhrase(transcript) {
    const transcriptTokens = tokenize(transcript);
    for (const phrase of EMERGENCY_PHRASES) {
        const phraseTokens = tokenize(phrase);
        for (
            let start = 0;
            start <= transcriptTokens.length - phraseTokens.length;
            start += 1
        ) {
            if (
                phraseTokens.every(
                    (token, offset) => transcriptTokens[start + offset] === token
                )
            ) {
                return phrase;
            }
        }
    }
    return null;
}

function clearCountdown() {
    if (countdownTimer !== null) {
        window.clearInterval(countdownTimer);
        countdownTimer = null;
    }
}

function stopRecognition() {
    const activeRecognition = recognition;
    recognition = null;
    isListening = false;
    updateControls();

    if (activeRecognition) {
        try {
            activeRecognition.abort();
        } catch (error) {
            if (!error || error.name !== "InvalidStateError") {
                setStatus(
                    "The browser could not stop speech recognition cleanly. Check browser microphone controls.",
                    "error"
                );
            }
        }
    }
}

function finishWithoutConfirmation(message, state) {
    clearCountdown();
    activeConfirmationId = null;
    pendingIdempotencyKey = null;
    AlarmPlayer.stop();
    AlarmPlayer.clearNote();
    confirmationPanel.hidden = true;
    pendingLanguage = null;
    updateControls();
    setStatus(message, state);
}

function createIdempotencyKey() {
    const cryptoApi = window.crypto;
    if (!cryptoApi) {
        throw new Error("Secure random values are unavailable.");
    }
    if (typeof cryptoApi.randomUUID === "function") {
        return cryptoApi.randomUUID();
    }

    const bytes = new Uint8Array(16);
    cryptoApi.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0"));
    return [
        hex.slice(0, 4).join(""),
        hex.slice(4, 6).join(""),
        hex.slice(6, 8).join(""),
        hex.slice(8, 10).join(""),
        hex.slice(10, 16).join(""),
    ].join("-");
}

function beginConfirmation(transcript) {
    stopRecognition();
    try {
        pendingIdempotencyKey = createIdempotencyKey();
    } catch (error) {
        pendingLanguage = null;
        setStatus(
            "Error · a secure event identifier could not be created. Try again.",
            "error"
        );
        return;
    }
    pendingLanguage = languageSelect.value;
    matchedTranscript.textContent = transcript;
    confirmationPanel.hidden = false;
    prototypeEvent.hidden = true;
    eventStatusBadge.textContent = "RECORDING";
    eventStatusBadge.dataset.state = "pending";
    contactsProcessed.textContent = "—";
    simulatedSmsCount.textContent = "—";
    eventTimestamp.textContent = "—";
    eventTimestamp.dateTime = "";
    notificationResults.hidden = true;
    notificationSummary.textContent = "";
    notificationList.replaceChildren();
    prototypeEmergencyEvent = null;
    updateControls();
    setStatus(
        "Detected · microphone recognition stopped while you choose an option.",
        "detected"
    );

    // Start the alarm. This runs inside a speech recognition result callback
    // which originates from a user gesture (pressing Start), satisfying
    // browser autoplay policies in all major browsers.
    AlarmPlayer.start();

    let remainingSeconds = CONFIRMATION_SECONDS;
    const confirmationId = ++confirmationSequence;
    activeConfirmationId = confirmationId;
    countdownOutput.textContent = String(remainingSeconds);
    countdownTimer = window.setInterval(() => {
        remainingSeconds -= 1;
        if (remainingSeconds <= 0) {
            return triggerEmergencyEvent("timeout", confirmationId);
        }
        countdownOutput.textContent = String(remainingSeconds);
    }, 1000);
}

function handleRecognizedTranscript(transcript) {
    const cleanedTranscript = transcript.trim();
    if (!cleanedTranscript) {
        return;
    }

    transcriptOutput.textContent = cleanedTranscript;
    const normalizedTranscript = tokenize(cleanedTranscript).join(" ");
    const matchedPhrase = findEmergencyPhrase(cleanedTranscript);
    if (!matchedPhrase) {
        setStatus(
            "Listening · no configured emergency phrase matched.",
            "listening"
        );
        return;
    }
    if (handledTranscripts.has(normalizedTranscript)) {
        return;
    }

    handledTranscripts.add(normalizedTranscript);
    beginConfirmation(cleanedTranscript);
}

function startRecognition() {
    if (confirmationPanel && !confirmationPanel.hidden) {
        return;
    }

    if (!Recognition) {
        startButton.disabled = true;
        setStatus(
            "Unsupported · this browser does not provide speech recognition.",
            "unsupported"
        );
        return;
    }

    let activeRecognition;
    try {
        activeRecognition = new Recognition();
        activeRecognition.lang = languageSelect.value;
        activeRecognition.continuous = true;
        activeRecognition.interimResults = false;
        activeRecognition.maxAlternatives = 1;
    } catch (error) {
        setStatus(
            "Error · speech recognition could not be initialized in this browser.",
            "error"
        );
        updateControls();
        return;
    }

    recognition = activeRecognition;
    isListening = true;
    handledTranscripts = new Set();
    updateControls();
    setStatus(
        `Listening · ${languageSelect.selectedOptions[0].text}. Microphone is active.`,
        "listening"
    );

    activeRecognition.onresult = (event) => {
        if (!isListening) {
            return;
        }
        for (let index = event.resultIndex; index < event.results.length; index += 1) {
            const result = event.results[index];
            if (result.isFinal && result[0]) {
                handleRecognizedTranscript(result[0].transcript);
                if (!isListening) {
                    break;
                }
            }
        }
    };

    activeRecognition.onerror = (event) => {
        if (!isListening) {
            return;
        }
        isListening = false;
        recognition = null;
        updateControls();
        if (event.error === "language-not-supported") {
            setStatus(
                `Unsupported · this browser's speech service does not support ${languageSelect.selectedOptions[0].text}. Choose another language.`,
                "unsupported"
            );
        } else if (event.error === "not-allowed" || event.error === "service-not-allowed") {
            setStatus(
                "Error · microphone or speech recognition permission was denied. Check browser permissions and try again.",
                "error"
            );
        } else if (event.error === "audio-capture") {
            setStatus(
                "Error · no usable microphone was found. Check the device microphone and try again.",
                "error"
            );
        } else {
            setStatus(
                "Error · browser speech recognition stopped unexpectedly. Try starting again.",
                "error"
            );
        }
    };

    activeRecognition.onend = () => {
        if (isListening) {
            recognition = null;
            isListening = false;
            updateControls();
            setStatus(
                "Idle · speech recognition ended. Press Start to listen again.",
                "idle"
            );
        }
    };

    try {
        activeRecognition.start();
    } catch (error) {
        recognition = null;
        isListening = false;
        updateControls();
        setStatus(
            error && error.name === "NotAllowedError"
                ? "Error · microphone permission was denied. Check browser permissions and try again."
                : "Error · the browser could not start speech recognition. Try again.",
            "error"
        );
    }
}

async function captureSosLocation() {
    try {
        return await window.SafeHerSosLocation.getLocationForSos({
            savedLocationStatusEndpoint,
            csrfToken,
        });
    } catch (error) {
        return { location: null, reason: "unavailable" };
    }
}

function isValidEventLocation(location) {
    if (
        !location ||
        !["fresh", "saved", "unavailable"].includes(location.source)
    ) {
        return false;
    }
    if (location.source === "unavailable") {
        return (
            location.latitude === null &&
            location.longitude === null &&
            location.timestamp === null
        );
    }
    return (
        Number.isFinite(location.latitude) &&
        location.latitude >= -90 &&
        location.latitude <= 90 &&
        Number.isFinite(location.longitude) &&
        location.longitude >= -180 &&
        location.longitude <= 180 &&
        typeof location.timestamp === "string" &&
        location.timestamp.length > 0
    );
}

async function persistEmergencyEvent(triggeredBy, idempotencyKey, location) {
    const response = await window.fetch(emergencyEventEndpoint, {
        method: "POST",
        credentials: "same-origin",
        headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({
            event_type: "test_mode_emergency",
            trigger_reason: triggeredBy,
            idempotency_key: idempotencyKey,
            location,
        }),
    });

    let result;
    try {
        result = await response.json();
    } catch (error) {
        if (response.ok) {
            throw new Error("The server returned an invalid event response.");
        }
    }
    if (!response.ok) {
        const error = new Error(
            result && result.error
                ? result.error
                : `The server rejected the event (${response.status}).`
        );
        error.status = response.status;
        throw error;
    }
    if (
        !result ||
        !Number.isInteger(result.event_id) ||
        result.event_type !== "test_mode_emergency" ||
        result.test_mode !== true ||
        typeof result.idempotent !== "boolean" ||
        !Array.isArray(result.notifications)
    ) {
        throw new Error("The server returned an invalid event response.");
    }
    return result;
}

function renderNotificationStatuses(notifications, outcomeUnknown = false) {
    notificationList.replaceChildren();
    notificationList.hidden = true;
    notificationResults.hidden = false;
    if (outcomeUnknown) {
        notificationSummary.textContent =
            "UNKNOWN — the event or notifications may already have been processed. " +
            "Retrying uses the same event identifier.";
        return;
    }

    const count = notifications.length;
    const statusCounts = {
        pending: 0,
        in_flight: 0,
        simulated: 0,
        submitted: 0,
        delivered: 0,
        failed: 0,
        unknown: 0,
    };
    const normalizedStatuses = [];
    notifications.forEach((notification) => {
        const status = Object.prototype.hasOwnProperty.call(
            statusCounts,
            notification.delivery_status
        )
            ? notification.delivery_status
            : "unknown";
        statusCounts[status] += 1;
        normalizedStatuses.push(status);
    });
    if (notifications.length === 0) {
        notificationSummary.textContent =
            "0 emergency contacts processed. 0 SMS notification records created. " +
            "No registered contacts were available.";
    } else {
        const statusSummary = Object.entries(statusCounts)
            .filter(([, statusCount]) => statusCount > 0)
            .map(([status, statusCount]) =>
                `${statusCount} ${status}`
            )
            .join(", ");
        notificationSummary.textContent = `${count} emergency contact` +
            `${count === 1 ? "" : "s"} processed. SMS notification states: ` +
            `${statusSummary}.`;
    }
    notifications.forEach((notification, index) => {
        const status = normalizedStatuses[index];
        const listItem = document.createElement("li");
        const statusLabel = document.createElement("span");
        statusLabel.className = "voice-notification-status";
        statusLabel.textContent = notificationStatusDetails[status];
        statusLabel.dataset.state = status;
        const details = document.createElement("span");
        const detailParts = [
            typeof notification.notification_type === "string"
                ? notification.notification_type.toUpperCase()
                : "NOTIFICATION",
            typeof notification.provider_name === "string" &&
                notification.provider_name
                ? `Provider: ${notification.provider_name}`
                : "",
            notification.contact_name || "Contact",
            notification.masked_phone_number || "phone unavailable",
            notification.created_at || "",
            typeof notification.error_message === "string" &&
                notification.error_message.trim()
                ? `Error: ${notification.error_message}`
                : "",
        ].filter(Boolean);
        details.textContent = detailParts.join(" · ");
        listItem.append(statusLabel, details);
        notificationList.appendChild(listItem);
    });
    notificationList.hidden = notifications.length === 0;
}

function showRecordedEmergencyEvent(event, idempotencyKey, locationReason) {
    if (
        !prototypeEmergencyEvent ||
        prototypeEmergencyEvent.idempotencyKey !== idempotencyKey
    ) {
        return;
    }
    prototypeEmergencyEvent.eventId = event.event_id;
    prototypeEvent.dataset.eventId = String(event.event_id);
    prototypeEvent.dataset.state = "recorded";
    eventStatusBadge.textContent = "RECORDED · TEST MODE";
    eventStatusBadge.dataset.state = "recorded";
    contactsProcessed.textContent = String(event.notifications.length);
    simulatedSmsCount.textContent = String(
        event.notifications.filter((notification) =>
            notification.delivery_status === "simulated"
        ).length
    );
    eventTimestamp.textContent = event.created_at || "—";
    eventTimestamp.dateTime = event.created_at
        ? `${event.created_at.replace(" ", "T")}Z`
        : "";
    prototypeEventMessage.textContent = event.idempotent
        ? `Test event TEST-${event.event_id} was already recorded. No duplicate event was created.`
        : `Test event TEST-${event.event_id} recorded. Notification statuses are shown below.`;
    prototypeEventLocation.textContent = isValidEventLocation(event.location)
        ? window.SafeHerSosLocation.describeResolution(
            event.location,
            locationReason
        )
        : "Location details were not returned by the server; attachment cannot be verified.";
    retryEventButton.hidden = true;
    renderNotificationStatuses(event.notifications);
    setStatus(
        `TEST MODE · event TEST-${event.event_id} recorded for this account.`,
        "detected"
    );
}

function showUnknownEmergencyEvent(idempotencyKey) {
    if (
        !prototypeEmergencyEvent ||
        prototypeEmergencyEvent.idempotencyKey !== idempotencyKey
    ) {
        return;
    }
    prototypeEvent.dataset.state = "unknown";
    eventStatusBadge.textContent = "OUTCOME UNKNOWN";
    eventStatusBadge.dataset.state = "unknown";
    contactsProcessed.textContent = "—";
    simulatedSmsCount.textContent = "—";
    eventTimestamp.textContent = "—";
    eventTimestamp.dateTime = "";
    prototypeEventMessage.textContent =
        "The server response did not confirm the event or notification outcome. " +
        "Retry status check to reuse this event identifier.";
    prototypeEventLocation.textContent =
        "Location outcome unknown; the event may already include a location.";
    retryEventButton.hidden = false;
    retryEventButton.disabled = false;
    renderNotificationStatuses([], true);
    setStatus(
        "UNKNOWN · the event or notifications may already have been processed.",
        "unknown"
    );
}

function showRejectedEmergencyEvent(status, errorMessage) {
    if (!prototypeEmergencyEvent) {
        return;
    }

    prototypeEvent.dataset.state = "rejected";
    eventStatusBadge.dataset.state = "rejected";
    contactsProcessed.textContent = "—";
    simulatedSmsCount.textContent = "—";
    eventTimestamp.textContent = "—";
    eventTimestamp.dateTime = "";
    retryEventButton.hidden = true;
    notificationResults.hidden = true;
    notificationList.replaceChildren();

    let message;
    if (status === 401) {
        eventStatusBadge.textContent = "SESSION ERROR";
        message = "Your session is no longer valid. Sign in again before using Voice SOS.";
    } else if (status === 403) {
        eventStatusBadge.textContent = "PERMISSION ERROR";
        message = "The server rejected this request because it is not permitted. Refresh the page and try again.";
    } else {
        eventStatusBadge.textContent = "REQUEST REJECTED";
        message = `The server rejected this Voice SOS request (HTTP ${status}).`;
    }
    if (errorMessage) {
        message += ` Server message: ${errorMessage}`;
    }

    prototypeEventMessage.textContent = message;
    prototypeEventLocation.textContent =
        "The request was rejected; this response did not confirm an event.";
    setStatus(message, "error");
}

function showEmergencyEventFailure(error, idempotencyKey) {
    if (
        Number.isInteger(error && error.status) &&
        error.status >= 400 &&
        error.status < 500
    ) {
        showRejectedEmergencyEvent(error.status, error.message);
        return;
    }
    showUnknownEmergencyEvent(idempotencyKey);
}

async function triggerEmergencyEvent(triggeredBy, confirmationId) {
    if (
        confirmationPanel.hidden ||
        confirmationId === null ||
        confirmationId !== activeConfirmationId
    ) {
        return;
    }

    const idempotencyKey = pendingIdempotencyKey;
    if (!idempotencyKey) {
        finishWithoutConfirmation(
            "Error · the test-mode event could not be identified. Try again.",
            "error"
        );
        return;
    }

    activeConfirmationId = null;
    pendingIdempotencyKey = null;
    clearCountdown();
    AlarmPlayer.stop();
    AlarmPlayer.clearNote();
    confirmationPanel.hidden = true;
    updateControls();
    prototypeEmergencyEvent = {
        idempotencyKey,
        eventId: null,
        eventType: "test_mode_emergency",
        triggeredBy,
    };
    pendingLanguage = null;
    prototypeEvent.dataset.mode = "test";
    prototypeEvent.dataset.eventType = prototypeEmergencyEvent.eventType;
    delete prototypeEvent.dataset.eventId;
    prototypeEvent.dataset.triggeredBy = triggeredBy;
    prototypeEvent.dataset.state = "pending";
    retryEventButton.hidden = true;
    eventStatusBadge.textContent = "RECORDING";
    eventStatusBadge.dataset.state = "pending";
    contactsProcessed.textContent = "—";
    simulatedSmsCount.textContent = "—";
    eventTimestamp.textContent = "—";
    eventTimestamp.dateTime = "";
    prototypeEventMessage.textContent =
    "Reusing a recent saved location as last-known when available; otherwise requesting a fresh browser location for up to 3 seconds.";
    prototypeEvent.hidden = false;
    setStatus(
        "TEST MODE · recording the emergency event for this account.",
        "pending"
    );

    try {
        const locationAttempt = await captureSosLocation();
        prototypeEmergencyEvent.location = locationAttempt.location;
        prototypeEmergencyEvent.locationReason = locationAttempt.reason;
        const event = await persistEmergencyEvent(
            triggeredBy,
            idempotencyKey,
            locationAttempt.location
        );
        showRecordedEmergencyEvent(
            event,
            idempotencyKey,
            locationAttempt.reason
        );
    } catch (error) {
        showEmergencyEventFailure(error, idempotencyKey);
    }
}

async function retryUncertainEmergencyEvent() {
    if (
        !prototypeEmergencyEvent ||
        prototypeEmergencyEvent.eventId !== null ||
        prototypeEvent.dataset.state !== "unknown"
    ) {
        return;
    }

    const { idempotencyKey, triggeredBy } = prototypeEmergencyEvent;
    retryEventButton.disabled = true;
    setStatus("TEST MODE · checking the same event identifier.", "pending");
    try {
        const event = await persistEmergencyEvent(
            triggeredBy,
            idempotencyKey,
            prototypeEmergencyEvent.location
        );
        showRecordedEmergencyEvent(
            event,
            idempotencyKey,
            prototypeEmergencyEvent.locationReason
        );
    } catch (error) {
        showEmergencyEventFailure(error, idempotencyKey);
    } finally {
        retryEventButton.disabled = false;
    }
}

function confirmAssistance() {
    return triggerEmergencyEvent("confirmation", activeConfirmationId);
}

if (!Recognition) {
    startButton.disabled = true;
    setStatus(
        "Unsupported · this browser does not provide speech recognition.",
        "unsupported"
    );
    languageNote.textContent =
        "Try a browser that supports the Web Speech API. No microphone was accessed.";
} else {
    startButton.addEventListener("click", startRecognition);
    stopButton.addEventListener("click", () => {
        stopRecognition();
        setStatus("Idle · voice detection stopped. Microphone is off.", "idle");
    });
}

confirmButton.addEventListener("click", confirmAssistance);
retryEventButton.addEventListener("click", retryUncertainEmergencyEvent);
cancelButton.addEventListener("click", () => {
    finishWithoutConfirmation(
        "Cancelled · no test-mode emergency event was triggered. No external notifications were sent.",
        "cancelled"
    );
});

function stopOnPageLeave() {
    clearCountdown();
    activeConfirmationId = null;
    pendingIdempotencyKey = null;
    AlarmPlayer.stop();
    stopRecognition();
}

window.addEventListener("pagehide", stopOnPageLeave);
window.addEventListener("beforeunload", stopOnPageLeave);
