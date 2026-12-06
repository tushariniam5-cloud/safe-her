(function () {
    const MAX_WAIT_MS = 3000;
    const BROWSER_TIMEOUT_MS = 2500;
    const SAVED_LOCATION_STATUS_TIMEOUT_MS = 1000;
    const LOCATION_FAILURES = Object.freeze({
        permission_denied: "browser location permission was denied",
        timeout: "the browser location request timed out",
        unavailable: "a fresh browser location was unavailable",
    });

    function failureReason(error) {
        if (error && error.code === 1) {
            return "permission_denied";
        }
        if (error && error.code === 3) {
            return "timeout";
        }
        return "unavailable";
    }

    function getFreshLocation() {
        if (
            !navigator.geolocation ||
            window.isSecureContext === false
        ) {
            return Promise.resolve({
                location: null,
                reason: "unavailable",
            });
        }

        return new Promise((resolve) => {
            let settled = false;
            const timer = window.setTimeout(() => {
                finish(null, "timeout");
            }, MAX_WAIT_MS);

            function finish(location, reason) {
                if (settled) {
                    return;
                }
                settled = true;
                window.clearTimeout(timer);
                resolve({ location, reason });
            }

            try {
                navigator.geolocation.getCurrentPosition(
                    (position) => {
                        const coordinates = position && position.coords;
                        const latitude = coordinates && coordinates.latitude;
                        const longitude = coordinates && coordinates.longitude;
                        const timestamp = position && position.timestamp;
                        const capturedAt = new Date(timestamp);
                        if (
                            !Number.isFinite(latitude) ||
                            !Number.isFinite(longitude) ||
                            !Number.isFinite(timestamp) ||
                            timestamp <= 0 ||
                            latitude < -90 ||
                            latitude > 90 ||
                            longitude < -180 ||
                            longitude > 180 ||
                            Number.isNaN(capturedAt.getTime())
                        ) {
                            finish(null, "unavailable");
                            return;
                        }
                        finish(
                            {
                                latitude,
                                longitude,
                                captured_at: capturedAt.toISOString(),
                            },
                            null
                        );
                    },
                    (error) => finish(null, failureReason(error)),
                    {
                        enableHighAccuracy: true,
                        maximumAge: 0,
                        timeout: BROWSER_TIMEOUT_MS,
                    }
                );
            } catch (error) {
                finish(null, "unavailable");
            }
        });
    }

    async function getLocationForSos(options = {}) {
        if (typeof options.savedLocationStatusEndpoint === "string") {
            const controller = typeof window.AbortController === "function"
                ? new window.AbortController()
                : null;
            const requestOptions = {
                method: "GET",
                credentials: "same-origin",
                headers: {
                    "X-CSRF-Token": options.csrfToken || "",
                },
            };
            if (controller) {
                requestOptions.signal = controller.signal;
            }

            let statusTimer;
            let statusTimedOut = false;
            const statusRequest = (async () => {
                const response = await window.fetch(
                    options.savedLocationStatusEndpoint,
                    requestOptions
                );
                if (!response.ok) {
                    throw new Error(
                        "Saved location status could not be checked."
                    );
                }
                const status = await response.json();
                if (
                    !status ||
                    typeof status.fresh !== "boolean" ||
                    !(
                        status.timestamp === null ||
                        (
                            typeof status.timestamp === "string" &&
                            Number.isFinite(Date.parse(status.timestamp))
                        )
                    )
                ) {
                    throw new Error(
                        "Saved location status response was invalid."
                    );
                }
                return status;
            })();
            const statusTimeout = new Promise((resolve) => {
                statusTimer = window.setTimeout(() => {
                    statusTimedOut = true;
                    if (controller) {
                        controller.abort();
                    }
                    resolve(null);
                }, SAVED_LOCATION_STATUS_TIMEOUT_MS);
            });

            try {
                const status = await Promise.race([
                    statusRequest,
                    statusTimeout,
                ]);
                if (statusTimedOut || status === null) {
                    throw new Error(
                        "Saved location status check timed out."
                    );
                }
                if (status.fresh && typeof status.timestamp === "string") {
                    return {
                        location: null,
                        reason: "saved_location_reused",
                    };
                }
            } catch (error) {
                if (
                    window.console &&
                    typeof window.console.warn === "function"
                ) {
                    window.console.warn(
                        "Could not check the saved SOS location; requesting a fresh browser location."
                    );
                }
            } finally {
                if (statusTimer !== undefined) {
                    window.clearTimeout(statusTimer);
                }
            }
        }
        return getFreshLocation();
    }

    function describeResolution(location, reason) {
        const failure = location && location.source === "fresh"
            ? ""
            : LOCATION_FAILURES[reason]
            ? `Fresh location unavailable because ${LOCATION_FAILURES[reason]}. `
            : "";
        if (
            location &&
            (location.source === "fresh" || location.source === "saved") &&
            Number.isFinite(location.latitude) &&
            Number.isFinite(location.longitude) &&
            typeof location.timestamp === "string"
        ) {
            const label = location.source === "fresh"
                ? "Fresh browser location"
                : "Saved last-known location (not live)";
            return `${failure}${label} attached: ` +
                `${location.latitude.toFixed(6)}, ${location.longitude.toFixed(6)} ` +
                `(captured at ${location.timestamp}).`;
        }
        return `${failure}No fresh or saved coordinates were available. ` +
            "The event was recorded without location.";
    }

    window.SafeHerSosLocation = Object.freeze({
        getFreshLocation,
        getLocationForSos,
        describeResolution,
    });
})();
