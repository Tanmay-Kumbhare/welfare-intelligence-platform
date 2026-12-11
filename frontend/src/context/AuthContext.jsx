import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { authService, invalidateClientCache } from "../services/api";
import {
  AUTH_CHANGE_EVENT,
  AUTH_CLEARED_EVENT,
  clearAuth,
  getToken,
  getUser,
  hasActiveSession,
  mergeUserWithMe,
  saveToken,
  saveUser,
} from "../services/auth";
import { clearStoredCitizenId, setStoredCitizenId } from "../utils/citizenStorage";

/**
 * Authoritative single-source frontend auth context.
 *
 * States:
 * - "checking": token exists and initial session verification is in flight
 * - "authenticated": token verified against `/auth/me` (or freshly issued by login/register/OAuth)
 * - "guest": no valid session
 * - "error": transient backend/network failure while verifying a present token
 */
const AuthContext = createContext(null);

function hasHydratedCitizen(user) {
  return Boolean(user && Object.prototype.hasOwnProperty.call(user, "citizen_id"));
}

function purgeOrphanedStorageIfMissingToken() {
  if (hasActiveSession()) return false;
  if (getUser()) {
    clearAuth();
  } else {
    clearStoredCitizenId();
  }
  return true;
}

export function AuthProvider({ children }) {
  const initialSession = hasActiveSession();
  const initialToken = getToken();
  const [authState, setAuthState] = useState(() => {
    if (!initialSession) {
      purgeOrphanedStorageIfMissingToken();
      return { status: "guest", user: null, error: null };
    }
    return { status: "checking", user: null, error: null };
  });

  const activeTokenRef = useRef(initialToken);
  const verifySeqRef = useRef(0);
  const inFlightVerifyRef = useRef(null);
  const authStateRef = useRef(authState);
  authStateRef.current = authState;

  const verifySession = useCallback(async ({ force = false, throwOnTransientError = false } = {}) => {
    if (!hasActiveSession()) {
      verifySeqRef.current += 1;
      inFlightVerifyRef.current = null;
      activeTokenRef.current = null;
      purgeOrphanedStorageIfMissingToken();
      setAuthState({ status: "guest", user: null, error: null });
      return null;
    }
    const token = getToken();

    if (!force && inFlightVerifyRef.current) {
      return inFlightVerifyRef.current;
    }

    if (force) {
      invalidateClientCache("/auth/me");
    }

    const seq = ++verifySeqRef.current;
    const tokenAtStart = token;
    activeTokenRef.current = tokenAtStart;

    setAuthState((prev) =>
      prev.status === "authenticated" && !force
        ? prev
        : { status: "checking", user: force ? prev.user : null, error: null }
    );

    const request = authService
      .me()
      .then((response) => {
        if (!hasActiveSession() || getToken() !== tokenAtStart || seq !== verifySeqRef.current) {
          return null;
        }
        const merged = mergeUserWithMe(response.data, getUser());
        saveUser(merged);
        if (merged?.citizen_id) {
          setStoredCitizenId(merged.citizen_id);
        } else {
          clearStoredCitizenId();
        }
        setAuthState({ status: "authenticated", user: merged, error: null });
        return merged;
      })
      .catch((err) => {
        if (!hasActiveSession() || getToken() !== tokenAtStart || seq !== verifySeqRef.current) {
          return null;
        }
        const code = err?.response?.status;
        if (code === 401 || code === 403) {
          inFlightVerifyRef.current = null;
          activeTokenRef.current = null;
          clearAuth();
          setAuthState({ status: "guest", user: null, error: null });
          return null;
        }
        setAuthState({ status: "error", user: null, error: err });
        if (throwOnTransientError) {
          throw err;
        }
        return null;
      })
      .finally(() => {
        if (inFlightVerifyRef.current === request) {
          inFlightVerifyRef.current = null;
        }
      });

    inFlightVerifyRef.current = request;
    return request;
  }, []);

  const resolveCurrentUser = useCallback(async () => {
    const current = authStateRef.current;
    if (current.status === "authenticated" && hasHydratedCitizen(current.user)) {
      return current.user;
    }
    if (!hasActiveSession()) {
      return null;
    }
    if (current.status === "error" && current.error) {
      throw current.error;
    }
    return verifySession({ throwOnTransientError: true });
  }, [verifySession]);

  // Verify existing session (in-memory token or HttpOnly cookie) once on mount
  useEffect(() => {
    if (hasActiveSession()) {
      verifySession();
    }
  }, [verifySession]);

  // Synchronize auth transitions across in-app events and cross-tab storage
  useEffect(() => {
    const handleCleared = () => {
      verifySeqRef.current += 1;
      inFlightVerifyRef.current = null;
      activeTokenRef.current = null;
      setAuthState({ status: "guest", user: null, error: null });
    };

    const handleAuthChange = () => {
      const currentToken = getToken();
      const storedUser = getUser();

      if (!hasActiveSession()) {
        handleCleared();
        return;
      }

      if (currentToken !== activeTokenRef.current) {
        activeTokenRef.current = currentToken;
        inFlightVerifyRef.current = null;
        if (storedUser?.user_id) {
          setAuthState({ status: "authenticated", user: storedUser, error: null });
          if (!hasHydratedCitizen(storedUser)) {
            verifySession();
          }
        } else {
          verifySession({ force: true });
        }
        return;
      }

      if (storedUser?.user_id) {
        setAuthState((prev) =>
          prev.status === "authenticated" &&
          JSON.stringify(prev.user) === JSON.stringify(storedUser)
            ? prev
            : { status: "authenticated", user: storedUser, error: null }
        );
      }
    };

    const handleStorage = (event) => {
      if (
        event.key &&
        event.key !== "vidyasetu.auth_token" &&
        event.key !== "vidyasetu.session_active" &&
        event.key !== "vidyasetu.auth_user"
      ) {
        return;
      }
      const currentToken = getToken();
      if (!hasActiveSession()) {
        handleCleared();
        return;
      }
      if (currentToken !== activeTokenRef.current || event.key === "vidyasetu.session_active") {
        activeTokenRef.current = null;
        verifySession({ force: true });
      }
    };

    window.addEventListener(AUTH_CLEARED_EVENT, handleCleared);
    window.addEventListener(AUTH_CHANGE_EVENT, handleAuthChange);
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener(AUTH_CLEARED_EVENT, handleCleared);
      window.removeEventListener(AUTH_CHANGE_EVENT, handleAuthChange);
      window.removeEventListener("storage", handleStorage);
    };
  }, [verifySession]);

  const setAuthenticatedSession = useCallback((token, user) => {
    verifySeqRef.current += 1;
    inFlightVerifyRef.current = null;
    if (token) {
      saveToken(token);
      activeTokenRef.current = token;
    }
    const normalized = user
      ? {
          ...user,
          roles: Array.isArray(user.roles) ? user.roles : [],
        }
      : null;
    saveUser(normalized);
    if (normalized) {
      setAuthState({ status: "authenticated", user: normalized, error: null });
    }
  }, []);

  const patchUser = useCallback((patch) => {
    setAuthState((prev) => {
      const current = prev.user || getUser();
      if (!current) return prev;
      const next = { ...current, ...patch };
      saveUser(next);
      return { ...prev, user: next };
    });
  }, []);

  const logout = useCallback(async () => {
    verifySeqRef.current += 1;
    inFlightVerifyRef.current = null;
    activeTokenRef.current = null;
    try {
      if (hasActiveSession()) {
        await authService.logout().catch(() => {});
      }
    } finally {
      clearAuth();
      setAuthState({ status: "guest", user: null, error: null });
    }
  }, []);

  const value = useMemo(
    () => ({
      status: authState.status,
      user: authState.user,
      error: authState.error,
      isChecking: authState.status === "checking",
      isAuthenticated: authState.status === "authenticated",
      isAdmin: Boolean(
        authState.status === "authenticated" && authState.user?.roles?.includes("ADMIN")
      ),
      refreshSession: verifySession,
      resolveCurrentUser,
      setAuthenticatedSession,
      patchUser,
      logout,
    }),
    [authState, verifySession, resolveCurrentUser, setAuthenticatedSession, patchUser, logout]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/**
 * Returns shared AuthContext when rendered inside `<AuthProvider>`, or `null`
 * when a component is mounted standalone (e.g. isolated unit tests).
 */
export function useAuth() {
  return useContext(AuthContext);
}
