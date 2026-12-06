const getLocationButton = document.querySelector("#get-location-button");
const locationStatus = document.querySelector("#location-status");
const currentLocationResult = document.querySelector("#current-location-result");
const saveLocationButton = document.querySelector("#save-location-button");
const landmarkDisplay = document.querySelector("#landmark-display");
const landmarkForm = document.querySelector("#landmark-form");
const landmarkInput = document.querySelector("#landmark");
const editLandmarkButton = document.querySelector("#edit-landmark-button");
const cancelLandmarkEditButton = document.querySelector("#cancel-landmark-edit");

if (landmarkDisplay && landmarkForm && landmarkInput) {
    const savedLandmark = landmarkForm.dataset.savedValue;

    if (editLandmarkButton && cancelLandmarkEditButton) {
        editLandmarkButton.addEventListener("click", () => {
            landmarkInput.value = savedLandmark;
            landmarkDisplay.hidden = true;
            landmarkForm.hidden = false;
            cancelLandmarkEditButton.hidden = false;
            landmarkInput.focus();
        });

        cancelLandmarkEditButton.addEventListener("click", () => {
            landmarkInput.value = savedLandmark;
            landmarkForm.hidden = true;
            landmarkDisplay.hidden = false;
            cancelLandmarkEditButton.hidden = true;
        });
    }
}

function setLocationStatus(message, state) {
    locationStatus.textContent = message;
    locationStatus.dataset.state = state;
}

function showLocationError(error) {
    if (error.code === 1) {
        setLocationStatus(
            "Location permission was denied. Allow location access in your browser settings, then try again.",
            "error"
        );
    } else if (error.code === 2) {
        setLocationStatus(
            "Location is unavailable. Check that device location services are enabled and try again.",
            "error"
        );
    } else if (error.code === 3) {
        setLocationStatus(
            "The location request timed out. Check your signal and device location services, then try again.",
            "error"
        );
    } else {
        setLocationStatus(
            "The browser could not obtain a location. Check location permissions and try again.",
            "error"
        );
    }
    getLocationButton.disabled = false;
}

function showCurrentLocation(position) {
    const { latitude, longitude, accuracy } = position.coords;
    const timestamp = position.timestamp;
    if (
        !Number.isFinite(latitude) ||
        !Number.isFinite(longitude) ||
        !Number.isFinite(accuracy) ||
        !Number.isFinite(timestamp) ||
        timestamp <= 0 ||
        latitude < -90 ||
        latitude > 90 ||
        longitude < -180 ||
        longitude > 180 ||
        accuracy < 0
    ) {
        setLocationStatus(
            "The browser returned invalid location data. No location was saved.",
            "error"
        );
        getLocationButton.disabled = false;
        return;
    }

    const capturedAt = new Date(timestamp);
    if (Number.isNaN(capturedAt.getTime())) {
        setLocationStatus(
            "The browser returned an invalid location time. No location was saved.",
            "error"
        );
        getLocationButton.disabled = false;
        return;
    }

    document.querySelector("#current-latitude").textContent = latitude.toFixed(6);
    document.querySelector("#current-longitude").textContent = longitude.toFixed(6);
    document.querySelector("#current-accuracy").textContent =
        `${accuracy.toFixed(1)} metres`;
    document.querySelector("#current-time").textContent =
        capturedAt.toLocaleString();
    document.querySelector("#location-latitude-input").value = String(latitude);
    document.querySelector("#location-longitude-input").value = String(longitude);
    document.querySelector("#location-accuracy-input").value = String(accuracy);
    document.querySelector("#location-timestamp-input").value =
        capturedAt.toISOString();

    const mapLink = document.querySelector("#current-map-link");
    mapLink.href =
        `https://www.openstreetmap.org/?mlat=${latitude}&mlon=${longitude}` +
        `#map=16/${latitude}/${longitude}`;

    currentLocationResult.hidden = false;
    saveLocationButton.disabled = false;
    getLocationButton.disabled = false;
    setLocationStatus(
        "Permission was granted for this request. A one-time browser reading was obtained; ongoing tracking is off.",
        "success"
    );
}

if (!navigator.geolocation) {
    getLocationButton.disabled = true;
    setLocationStatus(
        window.isSecureContext
            ? "This browser does not support geolocation. No location was requested."
            : "Location is unavailable because this page is not in a secure context. Use HTTPS or localhost.",
        "error"
    );
} else {
    getLocationButton.addEventListener("click", () => {
        currentLocationResult.hidden = true;
        saveLocationButton.disabled = true;
        getLocationButton.disabled = true;
        setLocationStatus("Requesting a one-time location from your browser…", "pending");

        try {
            navigator.geolocation.getCurrentPosition(
                showCurrentLocation,
                showLocationError,
                {
                    enableHighAccuracy: true,
                    maximumAge: 0,
                    timeout: 15000,
                }
            );
        } catch (error) {
            setLocationStatus(
                error && error.name === "SecurityError"
                    ? "The browser blocked location access. Use HTTPS or localhost and check browser permissions."
                    : "The browser could not start a location request. Check browser permissions and try again.",
                "error"
            );
            getLocationButton.disabled = false;
        }
    });
}
