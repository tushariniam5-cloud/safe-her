(function () {
    function createMotionDetector(options = {}) {
        const impactThreshold = Number(options.impactThreshold || 20);
        const cooldownMs = Number(options.cooldownMs || 8000);
        let lastDetectionAt = -Infinity;

        return {
            process(sample, timestamp) {
                if (
                    !sample ||
                    !Number.isFinite(sample.x) ||
                    !Number.isFinite(sample.y) ||
                    !Number.isFinite(sample.z)
                ) {
                    return false;
                }
                const magnitude = Math.hypot(sample.x, sample.y, sample.z);
                if (
                    magnitude < impactThreshold ||
                    timestamp - lastDetectionAt < cooldownMs
                ) {
                    return false;
                }
                lastDetectionAt = timestamp;
                return true;
            },
            reset() {
                lastDetectionAt = -Infinity;
            },
        };
    }

    window.SafeHerFallDetection = Object.freeze({ createMotionDetector });

    const fallPage = document.querySelector("#fall-page");
    const startButton = document.querySelector("#fall-start");
    const stopButton = document.querySelector("#fall-stop");
    const manualButton = document.querySelector("#fall-manual-assistance");
    const impactThreshold = document.querySelector("#fall-impact-threshold");
    const impactOutput = document.querySelector("#fall-impact-output");
    const countdownSetting = document.querySelector("#fall-countdown-setting");
    const statusOutput = document.querySelector("#fall-status");
    const sensorDetails = document.querySelector("#fall-sensor-details");
    const audioToggle = document.querySelector("#fall-audio-toggle");
    const dialogAudioToggle = document.querySelector("#fall-dialog-audio-toggle");
    const audioStatus = document.querySelector("#fall-audio-status");
    const confirmation = document.querySelector("#fall-confirmation");
    const confirmationSource = document.querySelector("#fall-confirmation-source");
    const confirmationCopy = document.querySelector("#fall-confirmation-copy");
    const countdownOutput = document.querySelector("#fall-countdown");
    const confirmButton = document.querySelector("#fall-confirm");
    const cancelButton = document.querySelector("#fall-cancel");
    const historyList = document.querySelector("#fall-history-list");
    const historyEmpty = document.querySelector("#fall-history-empty");
    const toast = document.querySelector("#fall-toast");
    const confirmationEndpoint = fallPage.dataset.confirmationEndpoint;
    const csrfToken = fallPage.dataset.csrfToken;

    let monitoring = false;
    let observedMotion = false;
    let sensorTimeout = null;
    let countdownTimer = null;
    let toastTimer = null;
    let remainingSeconds = 0;
    let confirmationOrigin = null;
    let confirmationKey = null;
    let confirmationReturnFocus = null;
    let savingConfirmation = false;
    let detector = createMotionDetector();

    function setStatus(message, state) {
        statusOutput.textContent = message;
        statusOutput.dataset.state = state;
    }

    function showToast(message, state = "success") {
        if (toastTimer !== null) {
            window.clearTimeout(toastTimer);
        }
        toast.textContent = message;
        toast.dataset.state = state;
        toast.hidden = false;
        toastTimer = window.setTimeout(() => {
            toast.hidden = true;
            toastTimer = null;
        }, 7000);
    }

    function readCountdownSeconds() {
        const seconds = Number(countdownSetting.value);
        if (!Number.isInteger(seconds) || seconds < 5 || seconds > 30) {
            countdownSetting.setCustomValidity("Choose a countdown from 5 to 30 seconds.");
            countdownSetting.reportValidity();
            return null;
        }
        countdownSetting.setCustomValidity("");
        return seconds;
    }

    function createConfirmationKey() {
        const cryptoApi = window.crypto;
        if (!cryptoApi) {
            throw new Error("Secure random values are unavailable.");
        }
        if (typeof cryptoApi.randomUUID === "function") {
            return cryptoApi.randomUUID();
        }
        if (typeof cryptoApi.getRandomValues !== "function") {
            throw new Error("Secure random values are unavailable.");
        }
        const bytes = new Uint8Array(16);
        cryptoApi.getRandomValues(bytes);
        bytes[6] = (bytes[6] & 0x0f) | 0x40;
        bytes[8] = (bytes[8] & 0x3f) | 0x80;
        return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    }

    function formatTimestamp(utcTimestamp) {
        const normalized = utcTimestamp.replace(" ", "T") + "Z";
        const date = new Date(normalized);
        if (Number.isNaN(date.getTime())) {
            throw new Error("The server returned an invalid confirmation time.");
        }
        return date.toLocaleString();
    }

    function appendHistoryRecord(record) {
        const item = document.createElement("li");
        item.className = "fall-history-record";

        const heading = document.createElement("div");
        heading.className = "fall-history-record-heading";
        const trigger = document.createElement("strong");
        trigger.textContent =
            `${record.trigger_type === "manual" ? "Manual" : "Sensor"} confirmation`;
        const localOnly = document.createElement("span");
        localOnly.className = "fall-history-local";
        localOnly.textContent = "LOCAL ONLY";
        heading.append(trigger, localOnly);

        const time = document.createElement("time");
        time.dateTime = record.created_at_iso;
        time.textContent = `${record.created_at} UTC`;

        const details = document.createElement("p");
        details.textContent =
            `Confirmation: ${record.confirmation_status} · Delivery: ${record.delivery_status.replace("_", " ")}`;

        item.append(heading, time, details);
        historyList.insertBefore(item, historyList.firstChild);
        historyEmpty.hidden = true;
    }

    function clearCountdown() {
        if (countdownTimer !== null) {
            window.clearInterval(countdownTimer);
            countdownTimer = null;
        }
    }

    function removeMotionListener() {
        if (monitoring) {
            window.removeEventListener("devicemotion", handleMotion);
        }
        monitoring = false;
        startButton.disabled = false;
        stopButton.disabled = true;
        if (sensorTimeout !== null) {
            window.clearTimeout(sensorTimeout);
            sensorTimeout = null;
        }
    }

    function stopMonitoring(message, state = "idle") {
        const wasMonitoring = monitoring;
        removeMotionListener();
        if (wasMonitoring && message) {
            setStatus(message, state);
        }
    }

    function closeConfirmation() {
        clearCountdown();
        countdownSound.stopAll();
        confirmation.removeEventListener("keydown", handleConfirmationKeydown);
        confirmation.hidden = true;
        confirmationOrigin = null;
        confirmationKey = null;
        if (confirmationReturnFocus) {
            confirmationReturnFocus.focus();
            confirmationReturnFocus = null;
        }
    }

    function handleConfirmationKeydown(event) {
        if (event.key === "Escape" && !savingConfirmation) {
            event.preventDefault();
            cancelConfirmation();
            return;
        }
        if (event.key === "Tab") {
            event.preventDefault();
            const focusable = [confirmButton, cancelButton, dialogAudioToggle];
            const currentIndex = focusable.indexOf(document.activeElement);
            const nextIndex =
                currentIndex === -1
                    ? 0
                    : (currentIndex + (event.shiftKey ? -1 : 1) + focusable.length) %
                      focusable.length;
            focusable[nextIndex].focus();
        }
    }

    function showConfirmation(origin, audioReady = null) {
        if (!confirmation.hidden || savingConfirmation) {
            return;
        }
        const seconds = readCountdownSeconds();
        if (seconds === null) {
            return;
        }
        try {
            confirmationKey = createConfirmationKey();
        } catch (error) {
            stopMonitoring();
            setStatus(
                "A secure confirmation identifier could not be created. No history was recorded.",
                "error"
            );
            showToast(
                "Unable to open confirmation because a secure identifier is unavailable.",
                "error"
            );
            return;
        }

        stopMonitoring();
        confirmationOrigin = origin;
        confirmationReturnFocus = origin === "manual" ? manualButton : startButton;
        confirmationSource.textContent =
            origin === "manual"
                ? "MANUAL ASSISTANCE REQUEST"
                : "SENSOR-DETECTED POSSIBLE IMPACT";
        confirmationCopy.textContent =
            origin === "manual"
                ? "You opened this prompt yourself. Confirming saves a local-only entry in your private history."
                : "A sudden motion reading crossed your selected threshold. This may be ordinary movement, not a fall.";
        remainingSeconds = seconds;
        countdownOutput.textContent = String(remainingSeconds);
        confirmation.hidden = false;
        confirmButton.disabled = false;
        cancelButton.disabled = false;
        confirmation.addEventListener("keydown", handleConfirmationKeydown);
        confirmButton.focus();
        setStatus(
            origin === "manual"
                ? "Manual assistance confirmation is open · nothing has been sent."
                : "Possible impact detected · awaiting your choice.",
            origin === "manual" ? "manual" : "detected"
        );
        const promptKey = confirmationKey;
        const audioPreparation = audioReady || countdownSound.prepare();
        countdownSound.playAlert(promptKey, audioPreparation);
        return Promise.resolve(audioPreparation).then(() => {
            if (confirmation.hidden || confirmationKey !== promptKey) {
                return;
            }
            countdownTimer = window.setInterval(() => {
                remainingSeconds -= 1;
                countdownOutput.textContent = String(remainingSeconds);
                countdownSound.playCountdown(remainingSeconds);
                if (remainingSeconds <= 0) {
                    closeConfirmation();
                    setStatus(
                        "Countdown ended · no history entry or emergency alert was created.",
                        "cancelled"
                    );
                }
            }, 1000);
        });
    }

    function cancelConfirmation() {
        if (savingConfirmation || !confirmationOrigin) {
            return;
        }
        closeConfirmation();
        setStatus(
            "Alert cancelled · no history entry or emergency notification was created.",
            "cancelled"
        );
    }

    async function confirmAssistance() {
        if (savingConfirmation || !confirmationOrigin || !confirmationKey) {
            return;
        }
        const triggerType = confirmationOrigin;
        const key = confirmationKey;
        savingConfirmation = true;
        clearCountdown();
        countdownSound.stopAll();
        confirmButton.disabled = true;
        cancelButton.disabled = true;
        confirmationCopy.textContent = "Saving your explicit confirmation to private local-only history…";
        setStatus("Saving confirmed request to your private history…", "loading");

        try {
            const response = await window.fetch(confirmationEndpoint, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRF-Token": csrfToken,
                },
                body: JSON.stringify({
                    confirmation_key: key,
                    trigger_type: triggerType,
                }),
            });
            let result;
            try {
                result = await response.json();
            } catch (error) {
                throw new Error("The server returned an invalid history response.");
            }
            if (
                !response.ok ||
                !result ||
                !Number.isInteger(result.id) ||
                result.trigger_type !== triggerType ||
                result.confirmation_status !== "confirmed" ||
                result.delivery_status !== "local_only" ||
                typeof result.created_at !== "string" ||
                typeof result.created_at_iso !== "string" ||
                typeof result.created !== "boolean"
            ) {
                throw new Error("The confirmation could not be verified in history.");
            }

            const dateTime = formatTimestamp(result.created_at);
            appendHistoryRecord(result);
            closeConfirmation();
            const label =
                triggerType === "manual"
                    ? "Manual assistance confirmation recorded locally."
                    : "Possible fall confirmation recorded locally.";
            showToast(`${label} ${dateTime}`);
            setStatus(
                `${label} No emergency alert was sent.`,
                "confirmed"
            );
        } catch (error) {
            confirmationCopy.textContent =
                "Your confirmation was not verified. Retry to safely check the same local-only history entry, or cancel.";
            setStatus(
                "Could not verify the confirmation in history. No emergency alert was sent.",
                "error"
            );
            showToast(
                "Confirmation could not be verified in local history. No emergency alert was sent.",
                "error"
            );
            confirmButton.disabled = false;
            cancelButton.disabled = false;
        } finally {
            savingConfirmation = false;
        }
    }

    function handleMotion(event) {
        const acceleration =
            event.acceleration &&
            [event.acceleration.x, event.acceleration.y, event.acceleration.z].every(
                Number.isFinite
            )
                ? event.acceleration
                : event.accelerationIncludingGravity;
        if (
            !acceleration ||
            ![acceleration.x, acceleration.y, acceleration.z].every(Number.isFinite)
        ) {
            return;
        }
        if (!observedMotion) {
            observedMotion = true;
            if (sensorTimeout !== null) {
                window.clearTimeout(sensorTimeout);
                sensorTimeout = null;
            }
            setStatus("Monitoring on this page · no fall is assumed from movement alone.", "listening");
        }
        if (detector.process(acceleration, Number(event.timeStamp) || Date.now())) {
            showConfirmation("sensor");
        }
    }

    function handlePageHide() {
        if (monitoring) {
            stopMonitoring("Monitoring stopped because you left this page.", "idle");
        }
        if (!confirmation.hidden && !savingConfirmation) {
            closeConfirmation();
        } else {
            countdownSound.stopAll();
        }
    }

    function handleVisibilityChange() {
        if (document.hidden) {
            if (monitoring) {
                stopMonitoring(
                    "Monitoring stopped because this page is no longer visible.",
                    "idle"
                );
            }
            if (!confirmation.hidden && !savingConfirmation) {
                closeConfirmation();
                setStatus(
                    "Confirmation closed because the page is no longer visible. No history entry was created.",
                    "cancelled"
                );
            } else {
                countdownSound.stopAll();
            }
        }
    }

    async function startMonitoring() {
        if (monitoring || !confirmation.hidden) {
            return;
        }
        const threshold = Number(impactThreshold.value);
        if (!Number.isFinite(threshold) || threshold < 12 || threshold > 40) {
            setStatus("Choose an impact threshold from 12 to 40 m/s².", "error");
            impactThreshold.focus();
            return;
        }
        if (readCountdownSeconds() === null) {
            return;
        }
        const MotionEvent = window.DeviceMotionEvent;
        if (!MotionEvent) {
            setStatus("Motion sensing is unavailable in this browser.", "unavailable");
            sensorDetails.textContent =
                "This browser does not expose the DeviceMotion API. You can still use the manual option.";
            return;
        }
        if (window.isSecureContext === false) {
            setStatus("Motion access needs a secure context (HTTPS or localhost).", "unavailable");
            return;
        }

        const audioReady = countdownSound.prepare();
        if (typeof MotionEvent.requestPermission === "function") {
            try {
                const permission = await MotionEvent.requestPermission();
                if (permission !== "granted") {
                    setStatus("Motion permission was denied. No sensor data is being read.", "denied");
                    return;
                }
            } catch (error) {
                setStatus("Motion permission could not be requested. Check your browser settings.", "denied");
                return;
            }
        }
        await audioReady;

        detector = createMotionDetector({ impactThreshold: threshold });
        observedMotion = false;
        monitoring = true;
        startButton.disabled = true;
        stopButton.disabled = false;
        window.addEventListener("devicemotion", handleMotion);
        setStatus("Waiting for motion sensor readings…", "listening");
        sensorTimeout = window.setTimeout(() => {
            if (monitoring && !observedMotion) {
                stopMonitoring(
                    "No motion readings received · sensor may be unavailable or blocked.",
                    "unavailable"
                );
            }
        }, 4000);
    }

    const countdownSound = (() => {
        let audioContext = null;
        let muted = false;
        const activeOscillators = new Set();
        const pendingTimers = new Set();

        function setAudioStatus(message, state) {
            audioStatus.textContent = message;
            audioStatus.dataset.state = state;
        }

        function prepare() {
            if (muted) {
                return Promise.resolve(false);
            }
            const AudioContextConstructor =
                window.AudioContext || window.webkitAudioContext;
            if (!AudioContextConstructor) {
                setAudioStatus(
                    "Audio playback is not supported here. The visual countdown still works.",
                    "unavailable"
                );
                return Promise.resolve(false);
            }
            try {
                if (!audioContext || audioContext.state === "closed") {
                    audioContext = new AudioContextConstructor();
                }
                const resumed =
                    audioContext.state !== "running"
                        ? audioContext.resume()
                        : Promise.resolve();
                return Promise.resolve(resumed)
                    .then(() => {
                        if (audioContext.state !== "running") {
                            setAudioStatus(
                                "Browser audio is unavailable or blocked. The visual countdown still works.",
                                "unavailable"
                            );
                            return false;
                        }
                        setAudioStatus("Countdown sound is ready.", "ready");
                        return true;
                    })
                    .catch(() => {
                        setAudioStatus(
                            "Browser audio is blocked. Use the visual countdown and confirmation buttons.",
                            "unavailable"
                        );
                        return false;
                    });
            } catch (error) {
                setAudioStatus(
                    "Browser audio is unavailable. The visual countdown still works.",
                    "unavailable"
                );
                return Promise.resolve(false);
            }
        }

        function playTone(frequency, duration, volume, promptKey = confirmationKey) {
            if (
                muted ||
                !promptKey ||
                promptKey !== confirmationKey ||
                confirmation.hidden
            ) {
                return;
            }
            if (!audioContext || audioContext.state !== "running") {
                prepare().then((ready) => {
                    if (
                        ready &&
                        !muted &&
                        promptKey === confirmationKey &&
                        !confirmation.hidden
                    ) {
                        playTone(frequency, duration, volume, promptKey);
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
                setAudioStatus(
                    "Countdown sound could not play. The visual countdown still works.",
                    "unavailable"
                );
            }
        }

        function playAlert(promptKey, audioReady = prepare()) {
            return Promise.resolve(audioReady).then((ready) => {
                if (
                    !ready ||
                    muted ||
                    promptKey !== confirmationKey ||
                    confirmation.hidden
                ) {
                    return;
                }
                playTone(620, 0.13, 0.18, promptKey);
                const timer = window.setTimeout(() => {
                    pendingTimers.delete(timer);
                    if (
                        !muted &&
                        promptKey === confirmationKey &&
                        !confirmation.hidden
                    ) {
                        playTone(880, 0.13, 0.2, promptKey);
                    }
                }, 180);
                pendingTimers.add(timer);
            });
        }

        function playCountdown(secondsRemaining) {
            if (muted || secondsRemaining <= 0) {
                return;
            }
            if (secondsRemaining > 5 && secondsRemaining % 3 !== 0) {
                return;
            }
            const finalThreeSeconds = secondsRemaining <= 3;
            const frequency = finalThreeSeconds ? 1050 : secondsRemaining <= 5 ? 820 : 620;
            const volume = finalThreeSeconds ? 0.28 : secondsRemaining <= 5 ? 0.19 : 0.12;
            playTone(
                frequency,
                finalThreeSeconds ? 0.2 : 0.12,
                volume,
                confirmationKey
            );
        }

        function stopAll() {
            for (const timer of pendingTimers) {
                window.clearTimeout(timer);
            }
            pendingTimers.clear();
            for (const oscillator of activeOscillators) {
                try {
                    oscillator.stop();
                    oscillator.disconnect();
                } catch (error) {
                    setAudioStatus("Countdown sound stopped.", "ready");
                }
            }
            activeOscillators.clear();
        }

        function setMuted(nextMuted) {
            muted = nextMuted;
            audioToggle.textContent = muted
                ? "Unmute countdown sounds"
                : "Mute countdown sounds";
            audioToggle.setAttribute("aria-pressed", String(muted));
            dialogAudioToggle.textContent = muted
                ? "Unmute countdown sounds"
                : "Mute countdown sounds";
            dialogAudioToggle.setAttribute("aria-pressed", String(muted));
            if (muted) {
                stopAll();
                setAudioStatus("Countdown sounds are muted.", "muted");
                return Promise.resolve();
            }
            const audioReady = prepare();
            return audioReady.then((ready) => {
                if (ready && confirmationKey && !confirmation.hidden) {
                    return playAlert(confirmationKey, Promise.resolve(ready));
                }
            });
        }

        return { prepare, playAlert, playCountdown, stopAll, isMuted: () => muted, setMuted };
    })();

    impactThreshold.addEventListener("input", () => {
        impactOutput.value = impactThreshold.value;
        impactOutput.textContent = impactThreshold.value;
        detector = createMotionDetector({
            impactThreshold: Number(impactThreshold.value),
        });
    });
    startButton.addEventListener("click", startMonitoring);
    stopButton.addEventListener("click", () => {
        stopMonitoring("Monitoring stopped · motion sensor is off.", "idle");
    });
    manualButton.addEventListener("click", () => {
        const audioReady = countdownSound.prepare();
        return showConfirmation("manual", audioReady);
    });
    audioToggle.addEventListener("click", () =>
        countdownSound.setMuted(!countdownSound.isMuted())
    );
    dialogAudioToggle.addEventListener("click", () =>
        countdownSound.setMuted(!countdownSound.isMuted())
    );
    confirmButton.addEventListener("click", confirmAssistance);
    cancelButton.addEventListener("click", cancelConfirmation);
    countdownSetting.addEventListener("change", readCountdownSeconds);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    window.addEventListener("pagehide", handlePageHide);
})();
