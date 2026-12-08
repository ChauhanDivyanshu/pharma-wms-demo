const test = require("node:test");
const assert = require("node:assert/strict");
const { evaluateBackendReadiness } = require("./backend-readiness.cjs");

const healthyResponse = {
  status: 200,
  body: JSON.stringify({
    service: "careform-wms",
    ok: true,
    status: "healthy",
    database: "connected",
  }),
};

test("accepts the healthy WMS readiness contract", () => {
  assert.equal(evaluateBackendReadiness(healthyResponse).ready, true);
});

test("rejects HTTP 200 with the old or incomplete response shape", () => {
  assert.equal(
    evaluateBackendReadiness({ status: 200, body: '{"ok":true,"database":"ready"}' }).ready,
    false,
  );
});

test("rejects an unrelated service on the backend port", () => {
  const result = evaluateBackendReadiness({
    status: 200,
    body: JSON.stringify({ ...JSON.parse(healthyResponse.body), service: "other-service" }),
  });
  assert.equal(result.ready, false);
  assert.match(result.reason, /identity/);
});

test("rejects a database that is not ready", () => {
  const result = evaluateBackendReadiness({
    status: 503,
    body: JSON.stringify({
      service: "careform-wms",
      ok: false,
      status: "not_ready",
      database: "unavailable",
    }),
  });
  assert.equal(result.ready, false);
  assert.match(result.reason, /HTTP 503/);
});

test("rejects invalid JSON and missing responses with safe diagnostics", () => {
  assert.match(
    evaluateBackendReadiness({ status: 200, body: "<html>service</html>" }).reason,
    /invalid health JSON/,
  );
  assert.match(evaluateBackendReadiness(null).reason, /No HTTP response/);
});
