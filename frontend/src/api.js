// frontend/src/api.js
export async function apiFetch(endpoint, options = {}, state) {
  const headers = {
    "Content-Type": "application/json",
    "X-Role": state?.role || "MANAGER",
    ...options.headers,
  };
  
  if (state?.role === "TECHNICIAN" && state?.technicianId) {
    headers["X-Technician-Id"] = state.technicianId;
  }

  const response = await fetch(`/api/v1${endpoint}`, { ...options, headers });
  
  if (!response.ok) {
    const err = await response.json().catch(() => ({}));
    throw new Error(err.detail || `Error HTTP ${response.status}`);
  }
  
  return response.status === 204 ? null : response.json();
}