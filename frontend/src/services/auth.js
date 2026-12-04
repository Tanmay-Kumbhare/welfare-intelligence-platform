import { clearStoredCitizenId, setStoredCitizenId } from "../utils/citizenStorage";

// Lightweight auth store for the token-based frontend approach.
// This keeps auth state in memory + localStorage so the app can survive a
// refresh during development. Session verification is centralized in AuthContext.

const TOKEN_KEY = "vidyasetu.auth_token";
const USER_KEY = "vidyasetu.auth_user";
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

export function getToken() {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function saveToken(token) {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    // ignore storage failures in private browsing etc.
  }
}

export function clearToken() {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // no-op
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
  } catch {
    // no-op
  }
  clearStoredCitizenId();
  dispatchAuthEvent(AUTH_CLEARED_EVENT);
  dispatchAuthEvent(AUTH_CHANGE_EVENT);
}

// Attach the current token to outbound auth requests. Other services remain
// public (schemes, form catalogue) unless they are explicitly user-scoped.
export function attachAuthHeaders(config) {
  const token = getToken();
  if (!token) return config;
  const headers = config.headers || {};
  headers["Authorization"] = `Bearer ${token}`;
  return { ...config, headers };
}
