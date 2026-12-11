import { Navigate, Outlet } from "react-router-dom";
import AuthGate from "./AuthGate";
import { useAuth } from "../../context/AuthContext";

/**
 * Layout route for authenticated pages. The outer Layout already renders
 * Header/Footer, so this route only enforces authentication — otherwise the
 * header would render twice (once from Layout, once from here).
 */
export default function AuthLayout() {
  const auth = useAuth();
  if (auth?.isAdmin) return <Navigate to="/admin" replace />;
  if (auth?.status === "authenticated" && !auth.user?.roles?.includes("CITIZEN")) {
    return <Navigate to="/login?mode=admin" replace />;
  }
  return (
    <AuthGate allowPublic={false}>
      <Outlet />
    </AuthGate>
  );
}
