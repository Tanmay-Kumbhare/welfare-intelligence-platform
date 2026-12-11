import { clearStoredCitizenId, setStoredCitizenId } from "../utils/citizenStorage";

// Auth store using HttpOnly server cookies for persistence across page
// reloads + volatile in-memory token state only (never persists raw bearer
// tokens to localStorage where scripts could read them).

const LEGACY_TOKEN_KEY = "vidyasetu.auth_token";
const SESSION_HINT_KEY = "vidyasetu.session_active";
const USER_KEY = "vidyasetu.auth_user";
const OCR_DRAFT_KEY = "vidyasetu.ocr_autofill_draft";
export const AUTH_CHANGE_EVENT = "auth-change";
export const AUTH_CLEARED_EVENT = "auth-cleared";

function dispatchAuthEvent(name) {
  if (typeof window === "undefined") return;
  try {
    window.dispatchEvent(new Event(name));
  } catch {
    // ignore in restricted environments
  }
}

let inMemoryToken = null;

function purgeLegacyLocalToken() {
  try {
    window.localStorage.removeItem(LEGACY_TOKEN_KEY);
  } catch {
    // ignore storage failures in private browsing etc.
  }
}

export function hasActiveSession() {
  if (inMemoryToken) return true;
  try {
    return window.localStorage.getItem(SESSION_HINT_KEY) === "1";
  } catch {
    return false;
  }
}

export function getToken() {
  purgeLegacyLocalToken();
  return inMemoryToken;
}

export function saveToken(token) {
  inMemoryToken = token || null;
  purgeLegacyLocalToken();
  try {
    if (token) {
      window.localStorage.setItem(SESSION_HINT_KEY, "1");
    } else {
      window.localStorage.removeItem(SESSION_HINT_KEY);
    }
  } catch {
    // ignore storage failures
  }
}

export function clearToken() {
  inMemoryToken = null;
  purgeLegacyLocalToken();
  try {
    window.localStorage.removeItem(SESSION_HINT_KEY);
  } catch {
    // ignore storage failures
  }
}

export function getUser() {
  try {
    const raw = window.localStorage.getItem(USER_KEY);
    if (!raw) return null;
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function areUsersEqual(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  return JSON.stringify(a) === JSON.stringify(b);
}

/**
 * Merge a `/auth/me` payload with existing stored auth metadata (preserving
 * `roles` when `/auth/me` omits them, while trusting `meData.roles` whenever
 * provided by the backend).
 */
export function mergeUserWithMe(meData, fallbackUser = null) {
  if (!meData) return fallbackUser || null;
  const base = fallbackUser || {};
  const resolvedRoles = Array.isArray(meData.roles)
    ? meData.roles
    : Array.isArray(base.roles)
      ? base.roles
      : [];

  return {
    ...base,
    user_id: meData.user_id ?? base.user_id ?? null,
    email: meData.email ?? base.email ?? "",
    full_name: meData.full_name ?? base.full_name ?? null,
    citizen_id:
      meData.citizen_id !== undefined ? meData.citizen_id : (base.citizen_id ?? null),
    citizen_name:
      meData.citizen_name !== undefined ? meData.citizen_name : (base.citizen_name ?? null),
    roles: resolvedRoles,
  };
}

export function saveUser(user) {
  try {
    const prev = getUser();
    if (user) {
      if (areUsersEqual(prev, user)) {
        return;
      }
      window.localStorage.setItem(USER_KEY, JSON.stringify(user));
      if (user.citizen_id) {
        setStoredCitizenId(user.citizen_id);
      }
    } else {
      if (!prev) return;
      window.localStorage.removeItem(USER_KEY);
    }
    dispatchAuthEvent(AUTH_CHANGE_EVENT);
  } catch {
    // ignore
  }
}

export function clearUser() {
  try {
    window.localStorage.removeItem(USER_KEY);
    dispatchAuthEvent(AUTH_CHANGE_EVENT);
  } catch {
    // no-op
  }
}

export function clearAuth() {
  clearToken();
  try {
    window.localStorage.removeItem(USER_KEY);
    window.localStorage.removeItem(OCR_DRAFT_KEY);
  } catch {
    // no-op
  }
  clearStoredCitizenId();
  dispatchAuthEvent(AUTH_CLEARED_EVENT);
  dispatchAuthEvent(AUTH_CHANGE_EVENT);
}

// Attach in-memory token if present in this tab; otherwise the browser relies on
// the HttpOnly vidyasetu_session cookie automatically via withCredentials: true.
export function attachAuthHeaders(config) {
  const token = getToken();
  if (!token) return config;
  const headers = config.headers || {};
  headers["Authorization"] = `Bearer ${token}`;
  return { ...config, headers };
}
