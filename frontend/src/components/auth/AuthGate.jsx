import { useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import Button from "../ui/Button";
import { ErrorState, LoadingState } from "../ui/StatusStates";
import { useAuth } from "../../context/AuthContext";
import { authService } from "../../services/api";
import { clearAuth, getToken, getUser, mergeUserWithMe, saveUser } from "../../services/auth";
import { useLanguage } from "../../i18n/LanguageContext";

export default function AuthGate({ children, allowPublic = false }) {
  const { t } = useLanguage();
  const location = useLocation();
  const auth = useAuth();

  // Standalone fallback state (only used when rendered without <AuthProvider>)
  const [fallbackStatus, setFallbackStatus] = useState("checking");

  useEffect(() => {
    if (auth) return;
    let cancelled = false;
    const token = getToken();
    if (!token) {
      if (getUser()) clearAuth();
      setFallbackStatus("guest");
      return;
    }

    authService
      .me()
      .then((response) => {
        if (cancelled) return;
        const merged = mergeUserWithMe(response.data, getUser());
        saveUser(merged);
        setFallbackStatus("authenticated");
      })
      .catch((err) => {
        if (cancelled) return;
        const code = err?.response?.status;
        if (code === 401 || code === 403) {
          clearAuth();
          setFallbackStatus("guest");
        } else {
          setFallbackStatus("error");
        }
      });

    return () => {
      cancelled = true;
    };
  }, [auth]);

  const status = auth ? auth.status : fallbackStatus;

  if (status === "checking") {
    return <LoadingState label={t("auth.loading_account")} />;
  }

  if (status === "error") {
    if (allowPublic) return children;
    return (
      <ErrorState
        title="Unable to verify session"
        message="We could not verify your session right now. Please try again."
        onRetry={auth ? () => auth.refreshSession({ force: true }) : undefined}
        action={<Button to="/login" variant="secondary">Sign in</Button>}
      />
    );
  }

  if (!allowPublic && status === "guest") {
    // Save the page the user tried to reach so we can redirect back after login.
    const from = location.pathname + location.search;
    return <Navigate to={`/login?from=${encodeURIComponent(from)}`} replace />;
  }

  return children;
}
