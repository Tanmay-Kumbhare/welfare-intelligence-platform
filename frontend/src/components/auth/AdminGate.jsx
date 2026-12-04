import { useEffect, useState } from "react";
import Button from "../ui/Button";
import { ErrorState, LoadingState } from "../ui/StatusStates";
import { useAuth } from "../../context/AuthContext";
import { authService } from "../../services/api";
import { clearAuth, getToken, getUser, mergeUserWithMe, saveUser } from "../../services/auth";

/**
 * UX gate for the /admin route subtree. The real security boundary is the
 * backend require_admin dependency (403 for citizens) — this gate validates the
 * active session token (never trusting stale localStorage roles alone) and
 * renders a friendly "not authorized" state when access is absent.
 *
 * Usage: wrap the admin layout component with it (<AdminGate><AdminLayout/>
 * </AdminGate>). When authorized it renders `children` — NOT <Outlet/> —
 * so the layout markup itself is preserved.
 */
export default function AdminGate({ children }) {
  const auth = useAuth();
  const [fallbackStatus, setFallbackStatus] = useState("checking"); // checking | admin | unauthenticated | forbidden

  useEffect(() => {
    if (auth) return;
    let cancelled = false;
    const token = getToken();
    if (!token) {
      if (getUser()) clearAuth();
      setFallbackStatus("unauthenticated");
      return;
    }

    authService
      .me()
      .then((response) => {
        if (cancelled) return;
        const merged = mergeUserWithMe(response.data, getUser());
        saveUser(merged);
        setFallbackStatus(merged?.roles?.includes("ADMIN") ? "admin" : "forbidden");
      })
      .catch((err) => {
        if (cancelled) return;
        const code = err?.response?.status;
        if (code === 401 || code === 403) {
          clearAuth();
          setFallbackStatus("unauthenticated");
        } else {
          setFallbackStatus("forbidden");
        }
      });

    return () => {
      cancelled = true;
    };
  }, [auth]);

  let status;
  if (auth) {
    if (auth.status === "checking") status = "checking";
    else if (auth.status === "guest" || auth.status === "error") status = "unauthenticated";
    else if (auth.isAdmin) status = "admin";
    else status = "forbidden";
  } else {
    status = fallbackStatus;
  }

  if (status === "checking") {
    return <LoadingState label="Checking your access..." />;
  }

  if (status === "unauthenticated") {
    return (
      <ErrorState
        title="Sign in required"
        message="Please sign in with an administrator account to access the Admin Console."
        action={<Button to="/login?mode=admin" variant="primary">Admin Sign In</Button>}
      />
    );
  }

  if (status === "forbidden") {
    return (
      <ErrorState
        title="Not authorized"
        message="This area is restricted to platform administrators. If you believe you should have access, ask an existing admin to grant your account the ADMIN role."
        action={<Button to="/" variant="secondary">Back to home</Button>}
      />
    );
  }

  return children;
}
