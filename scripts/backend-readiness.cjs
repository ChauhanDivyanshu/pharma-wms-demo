const SERVICE_ID = "careform-wms";

function evaluateBackendReadiness(response) {
  if (!response) {
    return { ready: false, reason: "No HTTP response from the backend." };
  }
  if (response.status !== 200) {
    return {
      ready: false,
      reason: `Backend returned HTTP ${response.status ?? "unknown"}.`,
    };
  }

  let health;
  try {
    health = JSON.parse(response.body);
  } catch {
    return { ready: false, reason: "Backend returned invalid health JSON." };
  }
  if (!health || typeof health !== "object" || Array.isArray(health)) {
    return { ready: false, reason: "Backend returned an unexpected health response." };
  }
  if (health.service !== SERVICE_ID) {
    return { ready: false, reason: "Unexpected service identity on the backend port." };
  }
  if (health.database !== "connected") {
    return {
      ready: false,
      reason: `Backend database is ${typeof health.database === "string" ? health.database : "not ready"}.`,
    };
  }
  if (health.ok !== true || health.status !== "healthy") {
    return { ready: false, reason: "Backend initialization is not complete." };
  }

  return { ready: true, reason: "Backend is healthy and its database is connected." };
}

module.exports = { SERVICE_ID, evaluateBackendReadiness };
