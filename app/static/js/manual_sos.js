const dashboard = document.querySelector("#dashboard");
const manualSosButton = document.querySelector("#manual-sos-button");
const manualSosDialog = document.querySelector("#manual-sos-dialog");
const confirmButton = document.querySelector("#manual-sos-confirm");
const cancelButton = document.querySelector("#manual-sos-cancel");
const sosStatus = document.querySelector("#sos-status");
const dialogStatus = document.querySelector("#manual-sos-dialog-status");
const notificationResults = document.querySelector("#manual-sos-notification-results");
const eventDetails = document.querySelector("#manual-sos-event-details");
const notificationSummary = document.querySelector("#manual-sos-notification-summary");
const locationSummary = document.querySelector("#manual-sos-location-summary");
const notificationList = document.querySelector("#manual-sos-notification-list");
const countdownOutput = document.querySelector("#manual-sos-countdown-remaining");
const audioStatus = document.querySelector("#manual-sos-audio-status");
const emergencyHistoryList = document.querySelector("#emergency-history-list");
const emergencyHistoryEmpty = document.querySelector("#emergency-history-empty");
const eventEndpoint = dashboard.dataset.eventEndpoint;
const savedLocationStatusEndpoint =
    dashboard.dataset.savedLocationStatusEndpoint;
const csrfToken = dashboard.dataset.csrfToken;
const COUNTDOWN_SECONDS = 15;

const notificationStatusDetails = Object.freeze({
    simulated: "SIMULATED — no real SMS was sent",
    pending: "PENDING — notification processing has not completed",
    in_flight: "IN FLIGHT — a notification attempt is still being processed",
    submitted: "SUBMITTED — provider accepted the request; delivery is not confirmed",
    delivered: "DELIVERED — authenticated provider callback confirmed delivery",
    failed: "FAILED — the provider or application reported failure",
    unknown: "UNKNOWN — the outcome cannot be confidently determined",
});

let idempotencyKey = null;
let requestAttempted = false;
let requestInFlight = false;
let countdownTimer = null;
let countdownDeadline = null;
let countdownRemaining = COUNTDOWN_SECONDS;
let countdownSoundSession = null;

function setStatus(message, state) {
    sosStatus.textContent = message;
    sosStatus.dataset.state = state;
}

function setDialogStatus(message, state) {
    dialogStatus.textContent = message;
    dialogStatus.dataset.state = state;
    dialogStatus.hidden = false;
}

function createCountdownSound() {
    let audioContext = null;
    let activeSession = 0;
    let sessionActive = false;
    const activeOscillators = new Set();

    function setUnavailableStatus() {
        audioStatus.textContent =
            "Sound unavailable or blocked. The visual countdown will continue.";
        audioStatus.dataset.state = "unavailable";
    }

    function prepare() {
        const AudioContextConstructor =
            window.AudioContext || window.webkitAudioContext;
        if (!AudioContextConstructor) {
            setUnavailableStatus();
            return Promise.resolve(false);
        }

        try {
            if (!audioContext || audioContext.state === "closed") {
                audioContext = new AudioContextConstructor();
            }
            if (audioContext.state === "running") {
                audioStatus.textContent = "Countdown sounds are on.";
                audioStatus.dataset.state = "ready";
                return Promise.resolve(true);
            }
            if (typeof audioContext.resume !== "function") {
                setUnavailableStatus();
                return Promise.resolve(false);
            }
            return Promise.resolve(audioContext.resume()).then(() => {
                if (audioContext.state !== "running") {
                    setUnavailableStatus();
                    return false;
                }
                audioStatus.textContent = "Countdown sounds are on.";
                audioStatus.dataset.state = "ready";
                return true;
            }).catch(() => {
                setUnavailableStatus();
                return false;
            });
        } catch (error) {
            setUnavailableStatus();
            return Promise.resolve(false);
        }
    }

    function playTone(frequency, duration, volume, session) {
        if (!sessionActive || session !== activeSession) {
            return;
        }
        if (!audioContext || audioContext.state !== "running") {
            prepare().then((ready) => {
                if (ready && sessionActive && session === activeSession) {
                    playTone(frequency, duration, volume, session);
                }
            });
            return;
        }

        try {
            const oscillator = audioContext.createOscillator();
            const gain = audioContext.createGain();
            const now = audioContext.currentTime;
            oscillator.type = "sine";
            oscillator.frequency.setValueAtTime(frequency, now);
            gain.gain.setValueAtTime(0.0001, now);
            gain.gain.exponentialRampToValueAtTime(volume, now + 0.015);
            gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
            oscillator.connect(gain);
            gain.connect(audioContext.destination);
            oscillator.onended = () => {
                activeOscillators.delete(oscillator);
                oscillator.disconnect();
                gain.disconnect();
            };
            activeOscillators.add(oscillator);
            oscillator.start(now);
            oscillator.stop(now + duration + 0.02);
        } catch (error) {
            setUnavailableStatus();
        }
    }

    function start() {
        sessionActive = true;
        const session = ++activeSession;
        const audioReady = prepare();
        Promise.resolve(audioReady).then((ready) => {
            if (ready && sessionActive && session === activeSession) {
                playTone(740, 0.2, 0.18, session);
            }
        });
        return session;
    }

    function playCountdown(secondsRemaining, session) {
        if (!sessionActive || session !== activeSession || secondsRemaining <= 0) {
            return;
        }
        const finalThreeSeconds = secondsRemaining <= 3;
        const finalFiveSeconds = secondsRemaining <= 5;
        const frequency = finalThreeSeconds ? 1050 : finalFiveSeconds ? 860 : 620;
        const duration = finalFiveSeconds ? 0.2 : 0.12;
        const volume = finalThreeSeconds ? 0.28 : finalFiveSeconds ? 0.2 : 0.12;
        playTone(frequency, duration, volume, session);
    }

    function stopAll() {
        sessionActive = false;
        activeSession += 1;
        for (const oscillator of activeOscillators) {
            try {
                oscillator.stop();
                oscillator.disconnect();
            } catch (error) {
                audioStatus.textContent = "Countdown sound playback stopped.";
                audioStatus.dataset.state = "stopped";
            }
        }
        activeOscillators.clear();
    }

    return { start, playCountdown, stopAll };
}

const countdownSound = createCountdownSound();

function renderNotificationResults(notifications, outcomeUnknown = false) {
    notificationList.replaceChildren();
    notificationList.hidden = true;
    notificationResults.hidden = false;

    if (outcomeUnknown) {
        notificationSummary.textContent =
            "UNKNOWN — the event or notifications may already have been processed. " +
            "Retrying uses the same event identifier.";
        locationSummary.textContent =
            "Location outcome unknown; the event may already include a location.";
        return;
    }

    if (notifications.length === 0) {
        notificationSummary.textContent =
            "The server returned no notification records for this event.";
        return;
    }

    const counts = {};
    notifications.forEach((notification) => {
        const status = Object.prototype.hasOwnProperty.call(
            notificationStatusDetails,
            notification.delivery_status
        )
            ? notification.delivery_status
            : "unknown";
        counts[status] = (counts[status] || 0) + 1;

        const item = document.createElement("li");
        const statusLabel = document.createElement("span");
        statusLabel.textContent = notificationStatusDetails[status];
        statusLabel.dataset.state = status;
        const details = document.createElement("span");
        const detailParts = [
            notification.notification_type || "Notification",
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
        item.append(statusLabel, details);
        notificationList.appendChild(item);
    });

    notificationSummary.textContent =
        "Server-reported status counts: " +
        Object.entries(counts)
            .map(([status, count]) => `${count} ${status}`)
            .join(", ") +
        ".";
    notificationList.hidden = false;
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

function createHistoryEvent(event) {
    const article = document.createElement("article");
    article.className = "emergency-history-event";
    article.dataset.eventId = String(event.event_id);

    const header = document.createElement("header");
    header.className = "emergency-history-event-header";
    const eventHeading = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = "Test-mode emergency";
    const timestamp = document.createElement("p");
    timestamp.textContent = `${event.created_at || "Time unavailable"} UTC`;
    eventHeading.append(title, timestamp);

    const locationStatus = document.createElement("span");
    locationStatus.className = "history-location-status";
    const location = isValidEventLocation(event.location)
        ? event.location
        : { source: "unavailable" };
    const locationLabels = {
        fresh: "Fresh location",
        saved: "Saved last-known location (not live)",
        unavailable: "Location unavailable",
    };
    locationStatus.textContent = locationLabels[location.source];
    if (
        location.source !== "unavailable" &&
        typeof location.timestamp === "string"
    ) {
        const captured = document.createElement("small");
        captured.className = "history-location-captured";
        captured.textContent = `Captured at ${location.timestamp}`;
        locationStatus.appendChild(captured);
    }
    header.append(eventHeading, locationStatus);
    article.appendChild(header);

    if (event.notifications.length === 0) {
        const noNotifications = document.createElement("p");
        noNotifications.className = "history-no-notifications";
        noNotifications.textContent =
            "No notification records were created for this event.";
        article.appendChild(noNotifications);
        return article;
    }

    const notificationList = document.createElement("ul");
    notificationList.className = "history-notification-list";
    event.notifications.forEach((notification) => {
        const status = Object.prototype.hasOwnProperty.call(
            notificationStatusDetails,
            notification.delivery_status
        )
            ? notification.delivery_status
            : "unknown";
        const item = document.createElement("li");
        item.className = "history-notification";
        const recipient = document.createElement("div");
        recipient.className = "history-notification-recipient";
        const recipientLabel = document.createElement("strong");
        const type = notification.notification_type || "Notification";
        recipientLabel.textContent =
            `${type.charAt(0).toUpperCase()}${type.slice(1)} · ` +
            `${notification.masked_phone_number || "Phone unavailable"}`;
        const provider = document.createElement("span");
        provider.textContent =
            `Provider: ${notification.provider_name || "not submitted"}`;
        recipient.append(recipientLabel, provider);

        const statusLabel = document.createElement("span");
        statusLabel.className = "history-status";
        statusLabel.dataset.state = status;
        statusLabel.textContent = notificationStatusDetails[status];
        item.append(recipient, statusLabel);
        notificationList.appendChild(item);
    });
    article.appendChild(notificationList);
    return article;
}

function updateEmergencyHistory(event) {
    const eventId = String(event.event_id);
    const existing = Array.from(emergencyHistoryList.children).find(
        (item) => item.dataset.eventId === eventId
    );
    if (existing) {
        existing.remove();
    }
    emergencyHistoryList.prepend(createHistoryEvent(event));
    emergencyHistoryEmpty.hidden = true;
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

function stopCountdown() {
    if (countdownTimer !== null) {
        window.clearInterval(countdownTimer);
        countdownTimer = null;
    }
    countdownDeadline = null;
}

function stopCountdownAndSound() {
    stopCountdown();
    countdownSound.stopAll();
    countdownSoundSession = null;
}

function updateCountdown() {
    if (
        countdownDeadline === null ||
        !manualSosDialog.open ||
        requestInFlight
    ) {
        return;
    }
    const remaining = Math.max(
        0,
        Math.ceil((countdownDeadline - window.Date.now()) / 1000)
    );
    if (remaining !== countdownRemaining) {
        countdownRemaining = remaining;
        countdownOutput.textContent = String(remaining);
        if (remaining > 0 && countdownSoundSession !== null) {
            countdownSound.playCountdown(remaining, countdownSoundSession);
        }
    }
    if (remaining === 0) {
        stopCountdown();
        setStatus("Countdown expired · starting the Manual SOS request.", "loading");
        setDialogStatus(
            "Countdown expired. Starting the test-mode event and notification attempts.",
            "loading"
        );
        return submitManualSos();
    }
}

function startCountdown(soundSession) {
    stopCountdown();
    countdownRemaining = COUNTDOWN_SECONDS;
    countdownOutput.textContent = String(countdownRemaining);
    countdownSoundSession = soundSession;
    countdownDeadline = window.Date.now() + COUNTDOWN_SECONDS * 1000;
    countdownTimer = window.setInterval(updateCountdown, 250);
}

function openConfirmation() {
    if (requestInFlight) {
        setStatus("A Manual SOS request is already being recorded.", "duplicate");
        return;
    }

    if (!idempotencyKey) {
        try {
            idempotencyKey = createIdempotencyKey();
            eventDetails.textContent = "";
            notificationResults.hidden = true;
            notificationSummary.textContent = "";
            locationSummary.textContent = "";
            notificationList.replaceChildren();
        } catch (error) {
            setStatus(
                "A secure event identifier could not be created. No event was recorded.",
                "error"
            );
            return;
        }
    }

    if (manualSosDialog.open) {
        return;
    }

    dialogStatus.hidden = true;
    confirmButton.textContent = requestAttempted
        ? "Retry status check"
        : "Send Manual SOS now";
    const soundSession = countdownSound.start();
    manualSosDialog.showModal();
    startCountdown(soundSession);
    if (!requestAttempted) {
        setStatus(
            `Waiting for confirmation · automatic request in ${COUNTDOWN_SECONDS} seconds · TEST MODE ONLY.`,
            "pending"
        );
    }
}

function cancelConfirmation() {
    if (requestInFlight) {
        return;
    }

    stopCountdownAndSound();
    manualSosDialog.close();
    if (requestAttempted) {
        const message =
            "Outcome unknown. Reopen Manual SOS to retry the same event identifier.";
        setStatus(
            message,
            "unknown"
        );
        return;
    }

    idempotencyKey = null;
    setStatus("Cancelled · no emergency event was recorded.", "cancelled");
}

async function submitManualSos() {
    if (requestInFlight) {
        const message = "A Manual SOS request is already in progress; no second event was submitted.";
        setStatus(message, "duplicate");
        setDialogStatus(message, "loading");
        return;
    }
    if (!idempotencyKey) {
        setDialogStatus(
            "A secure event identifier is unavailable. Close this dialog and try again.",
            "error"
        );
        setStatus("Manual SOS could not be started.", "error");
        return;
    }

    requestInFlight = true;
    requestAttempted = true;
    stopCountdownAndSound();
    manualSosButton.disabled = true;
    confirmButton.disabled = true;
    cancelButton.disabled = true;
    setStatus(
        "Checking for a recent saved location; requesting fresh browser location only if needed…",
        "loading"
    );
    setDialogStatus(
        "A recent saved location may be reused as last-known; otherwise a fresh location is requested briefly.",
        "loading"
    );

    try {
        let locationAttempt = { location: null, reason: "unavailable" };
        try {
            locationAttempt =
                await window.SafeHerSosLocation.getLocationForSos({
                    savedLocationStatusEndpoint,
                    csrfToken,
                });
        } catch (error) {
            locationAttempt = { location: null, reason: "unavailable" };
        }
        setStatus("Sending the test-mode event request…", "loading");
        setDialogStatus("Recording the test-mode event for your account…", "loading");
        const response = await window.fetch(eventEndpoint, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Content-Type": "application/json",
                "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify({
                event_type: "test_mode_emergency",
                trigger_reason: "manual",
                idempotency_key: idempotencyKey,
                location: locationAttempt.location,
            }),
        });

        let result;
        try {
            result = await response.json();
        } catch (error) {
            throw new Error("The server returned an invalid event response.");
        }
        if (!response.ok) {
            throw new Error("The server rejected the event request.");
        }
        if (
            !result ||
            !Number.isInteger(result.event_id) ||
            result.event_type !== "test_mode_emergency" ||
            result.trigger_reason !== "manual" ||
            result.test_mode !== true ||
            typeof result.idempotent !== "boolean" ||
            !Array.isArray(result.notifications)
        ) {
            throw new Error("The server returned an invalid event response.");
        }

        manualSosDialog.close();
        eventDetails.textContent =
            `Event ID ${result.event_id} · created at ${result.created_at || "time unavailable"}`;
        renderNotificationResults(result.notifications);
        updateEmergencyHistory({
            event_id: result.event_id,
            created_at: result.created_at,
            location: result.location,
            notifications: result.notifications,
        });
        locationSummary.textContent = isValidEventLocation(result.location)
            ? window.SafeHerSosLocation.describeResolution(
                result.location,
                locationAttempt.reason
            )
            : "Location details were not returned by the server; attachment cannot be verified.";
        idempotencyKey = null;
        requestAttempted = false;
        if (result.idempotent) {
            const message =
                `Manual SOS test event TEST-${result.event_id} was already recorded. ` +
                "No duplicate event was created; current notification statuses are shown below.";
            setStatus(message, "duplicate");
        } else {
            const message =
                `Manual SOS test event TEST-${result.event_id} recorded. ` +
                "Server-reported notification statuses are shown below.";
            setStatus(message, "success");
        }
    } catch (error) {
        const message =
            "Outcome unknown. The event or notifications may already have been processed. " +
            "Retry to check the same event safely.";
        renderNotificationResults([], true);
        setStatus(message, "unknown");
        setDialogStatus(message, "unknown");
        confirmButton.textContent = "Retry status check";
    } finally {
        requestInFlight = false;
        manualSosButton.disabled = false;
        confirmButton.disabled = false;
        cancelButton.disabled = false;
    }
}

function handlePageExit() {
    stopCountdownAndSound();
    if (!requestInFlight && manualSosDialog.open) {
        manualSosDialog.close();
        if (!requestAttempted) {
            idempotencyKey = null;
        }
    }
}

manualSosButton.addEventListener("click", openConfirmation);
confirmButton.addEventListener("click", submitManualSos);
cancelButton.addEventListener("click", cancelConfirmation);
manualSosDialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    cancelConfirmation();
});
window.addEventListener("pagehide", handlePageExit);
window.addEventListener("beforeunload", handlePageExit);
