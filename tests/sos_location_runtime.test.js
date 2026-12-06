import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";

const script = readFileSync(
    new URL("../app/static/js/sos_location.js", import.meta.url),
    "utf8"
);

function createHarness(geolocation, isSecureContext = true, fetchImpl = null) {
    const timers = new Map();
    const timerDelays = new Map();
    let nextTimerId = 0;
    const window = {
        isSecureContext,
        async fetch(...args) {
            if (fetchImpl) {
                return fetchImpl(...args);
            }
            return {
                ok: true,
                async json() {
                    return { timestamp: null, fresh: false };
                },
            };
        },
        setTimeout(callback, delay) {
            const id = ++nextTimerId;
            timers.set(id, callback);
            timerDelays.set(id, delay);
            return id;
        },
        clearTimeout(id) {
            timers.delete(id);
            timerDelays.delete(id);
        },
    };
    runInNewContext(script, {
        window,
        navigator: geolocation ? { geolocation } : {},
    });
    return {
        helper: window.SafeHerSosLocation,
        timers,
        timerDelays,
    };
}

function assertJsonEqual(actual, expected) {
    assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected);
}

test("SOS location helper returns a validated fresh browser reading", async () => {
    const capturedAt = Date.now();
    const { helper } = createHarness({
        getCurrentPosition(success, error, options) {
            assert.equal(options.maximumAge, 0);
            assert.equal(options.timeout, 2500);
            success({
                coords: { latitude: 51.5074, longitude: -0.1278 },
                timestamp: capturedAt,
            });
        },
    });

    const result = await helper.getFreshLocation();

    assertJsonEqual(result, {
        location: {
            latitude: 51.5074,
            longitude: -0.1278,
            captured_at: new Date(capturedAt).toISOString(),
        },
        reason: null,
    });
});

test("SOS location flow skips GPS when the authenticated status is recent", async () => {
    let locationRequested = false;
    let statusRequest;
    const savedTimestamp = new Date(Date.now() - 17_000).toISOString();
    const { helper } = createHarness(
        {
            getCurrentPosition() {
                locationRequested = true;
            },
        },
        true,
        async (url, options) => {
            statusRequest = { url, options };
            return {
                ok: true,
                async json() {
                    return { timestamp: savedTimestamp, fresh: true };
                },
            };
        }
    );

    assertJsonEqual(
        await helper.getLocationForSos({
            savedLocationStatusEndpoint: "/api/v1/location/status",
            csrfToken: "location-csrf-token",
        }),
        { location: null, reason: "saved_location_reused" }
    );
    assert.equal(locationRequested, false);
    assert.equal(statusRequest.url, "/api/v1/location/status");
    assert.equal(statusRequest.options.method, "GET");
    assert.equal(statusRequest.options.credentials, "same-origin");
    assert.equal(
        statusRequest.options.headers["X-CSRF-Token"],
        "location-csrf-token"
    );
});

test("SOS location flow requests GPS for stale and missing saved locations", async () => {
    for (const status of [
        { timestamp: "2020-01-01T00:00:00.000Z", fresh: false },
        { timestamp: null, fresh: false },
    ]) {
        let locationRequested = false;
        const { helper } = createHarness(
            {
                getCurrentPosition(success, error) {
                    locationRequested = true;
                    error({ code: 3 });
                },
            },
            true,
            async () => ({
                ok: true,
                async json() {
                    return status;
                },
            })
        );

        assertJsonEqual(
            await helper.getLocationForSos({
                savedLocationStatusEndpoint: "/api/v1/location/status",
            }),
            { location: null, reason: "timeout" }
        );
        assert.equal(locationRequested, true);
    }
});

test("SOS location flow falls back to fresh GPS if saved status is unavailable", async () => {
    let locationRequested = false;
    const { helper } = createHarness(
        {
            getCurrentPosition(success) {
                locationRequested = true;
                success({
                    coords: { latitude: 51.5074, longitude: -0.1278 },
                    timestamp: Date.now(),
                });
            },
        },
        true,
        async () => {
            throw new Error("status endpoint unavailable");
        }
    );

    const result = await helper.getLocationForSos({
        savedLocationStatusEndpoint: "/api/v1/location/status",
    });

    assert.equal(locationRequested, true);
    assert.equal(result.location.latitude, 51.5074);
    assert.equal(result.reason, null);
});

test("SOS location flow falls back to fresh GPS when saved status times out", async () => {
    let locationRequested = false;
    const { helper, timers, timerDelays } = createHarness(
        {
            getCurrentPosition(success) {
                locationRequested = true;
                success({
                    coords: { latitude: 51.5074, longitude: -0.1278 },
                    timestamp: Date.now(),
                });
            },
        },
        true,
        () => new Promise(() => {})
    );

    const resultPromise = helper.getLocationForSos({
        savedLocationStatusEndpoint: "/api/v1/location/status",
    });
    const statusTimerId = [...timerDelays].find(
        ([, delay]) => delay === 1000
    )[0];
    timers.get(statusTimerId)();

    const result = await resultPromise;
    assert.equal(locationRequested, true);
    assert.equal(result.location.latitude, 51.5074);
    assert.equal(result.reason, null);
});

test("SOS location flow ignores a late saved-status response after timeout", async () => {
    let resolveStatus;
    let locationRequested = false;
    const { helper, timers, timerDelays } = createHarness(
        {
            getCurrentPosition(success) {
                locationRequested = true;
                success({
                    coords: { latitude: 51.5074, longitude: -0.1278 },
                    timestamp: Date.now(),
                });
            },
        },
        true,
        () => new Promise((resolve) => {
            resolveStatus = resolve;
        })
    );

    const resultPromise = helper.getLocationForSos({
        savedLocationStatusEndpoint: "/api/v1/location/status",
    });
    const statusTimerId = [...timerDelays].find(
        ([, delay]) => delay === 1000
    )[0];
    timers.get(statusTimerId)();

    const result = await resultPromise;
    resolveStatus({
        ok: true,
        async json() {
            return {
                timestamp: new Date().toISOString(),
                fresh: true,
            };
        },
    });
    await Promise.resolve();
    await Promise.resolve();

    assert.equal(locationRequested, true);
    assert.equal(result.location.latitude, 51.5074);
    assert.equal(result.reason, null);
});

test("SOS location flow falls back to fresh GPS for unusable saved status", async () => {
    let locationRequested = false;
    const { helper } = createHarness(
        {
            getCurrentPosition(success) {
                locationRequested = true;
                success({
                    coords: { latitude: 51.5074, longitude: -0.1278 },
                    timestamp: Date.now(),
                });
            },
        },
        true,
        async () => ({
            ok: true,
            async json() {
                return { timestamp: "not-a-timestamp", fresh: true };
            },
        })
    );

    const result = await helper.getLocationForSos({
        savedLocationStatusEndpoint: "/api/v1/location/status",
    });

    assert.equal(locationRequested, true);
    assert.equal(result.location.latitude, 51.5074);
    assert.equal(result.reason, null);
});

test("SOS location helper handles denied, unavailable, and timed-out readings", async () => {
    for (const [errorCode, expectedReason] of [
        [1, "permission_denied"],
        [2, "unavailable"],
        [3, "timeout"],
    ]) {
        const { helper } = createHarness({
            getCurrentPosition(success, error) {
                error({ code: errorCode });
            },
        });

        assertJsonEqual(await helper.getFreshLocation(), {
            location: null,
            reason: expectedReason,
        });
    }
});

test("SOS location helper proceeds after its hard timeout if the browser never responds", async () => {
    const { helper, timers } = createHarness({
        getCurrentPosition() {},
    });

    const resultPromise = helper.getFreshLocation();
    assert.equal(timers.size, 1);
    const [expireWait] = timers.values();
    expireWait();

    assertJsonEqual(await resultPromise, {
        location: null,
        reason: "timeout",
    });
    assert.equal(timers.size, 0);
});

test("SOS location helper avoids browser location outside a secure context", async () => {
    let locationRequested = false;
    const { helper } = createHarness(
        {
            getCurrentPosition() {
                locationRequested = true;
            },
        },
        false
    );

    assertJsonEqual(await helper.getFreshLocation(), {
        location: null,
        reason: "unavailable",
    });
    assert.equal(locationRequested, false);
});

test("saved and unavailable location summaries never imply a live reading", () => {
    const { helper } = createHarness(null);

    const savedMessage = helper.describeResolution(
        {
            latitude: 51.5074,
            longitude: -0.1278,
            timestamp: "2026-12-02T10:00:00.000Z",
            source: "saved",
        },
        "permission_denied"
    );
    const unavailableMessage = helper.describeResolution(
        {
            latitude: null,
            longitude: null,
            timestamp: null,
            source: "unavailable",
        },
        "timeout"
    );

    assert.match(savedMessage, /permission was denied/);
    assert.match(savedMessage, /Saved last-known location \(not live\)/);
    assert.match(unavailableMessage, /request timed out/);
    assert.match(unavailableMessage, /recorded without location/);
});
