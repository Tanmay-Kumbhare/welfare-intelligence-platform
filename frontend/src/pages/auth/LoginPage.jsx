import { useState, useEffect } from "react";
import { useNavigate, Link, useLocation, useSearchParams } from "react-router-dom";
import { ShieldCheck } from "lucide-react";

import Button from "../../components/ui/Button";
import Input from "../../components/ui/Input";
import PasswordInput from "../../components/ui/PasswordInput";
import Card from "../../components/ui/Card";
import { extractApiErrorMessage } from "../../utils/apiError";
import { useLanguage } from "../../i18n/LanguageContext";
import { authService } from "../../services/api";
import { useAuth } from "../../context/AuthContext";
import { saveToken, saveUser, getToken, getUser, clearAuth } from "../../services/auth";

import { GoogleIcon, DigiLockerIcon } from "../../components/auth/AuthIcons";

export default function LoginPage() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const auth = useAuth();

  // /login?mode=admin is reached from the header's "Admin Login" entry.
  const adminMode = new URLSearchParams(location.search).get("mode") === "admin";
  const returnTo = searchParams.get("from") || "/";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [infoMessage, setInfoMessage] = useState("");
  const [loadingEmail, setLoadingEmail] = useState(false);
  const [loadingGoogle, setLoadingGoogle] = useState(false);
  const [loadingDigiLocker, setLoadingDigiLocker] = useState(false);

  // Only redirect when there is a verified active session (prevents ping-pong with stale localStorage)
  useEffect(() => {
    if (auth) {
      if (auth.isAuthenticated) {
        navigate(auth.isAdmin ? "/admin" : returnTo, { replace: true });
      }
      return;
    }
    const existing = getUser();
    if (getToken() && existing?.user_id) {
      navigate(existing?.roles?.includes("ADMIN") ? "/admin" : returnTo, { replace: true });
    }
  }, [auth, navigate, returnTo]);

  // Handle URL errors (e.g. from cancelled OAuth)
  useEffect(() => {
    const err = searchParams.get("error");
    if (err) {
      if (err === "access_denied") {
        setError("Sign in was cancelled.");
      } else {
        setError(searchParams.get("error_description") || "Authentication could not be completed.");
      }
    }
  }, [searchParams]);

  const anyLoading = loadingEmail || loadingGoogle || loadingDigiLocker;

  // 1. Email & Password Sign In
  const handleEmailSubmit = async (event) => {
    event.preventDefault();
    setError("");
    setInfoMessage("");
    setLoadingEmail(true);

    try {
      const response = await authService.login({ email, password });
      const { token, user_id, email: loggedInEmail, roles } = response.data;
      const effectiveRoles = roles || [];

      // Administrator sign-in is a UX hint only — the backend still decides.
      // A non-admin account that uses this form is signed out again with a
      // clear message rather than being silently dropped into the citizen area.
      if (adminMode && !effectiveRoles.includes("ADMIN")) {
        clearAuth();
        setError(
          "This account does not have administrator privileges. Use Citizen Login instead."
        );
        return;
      }

      if (auth) {
        auth.setAuthenticatedSession(token, {
          user_id,
          email: loggedInEmail,
          roles: effectiveRoles,
        });
      } else {
        saveToken(token);
        saveUser({ user_id, email: loggedInEmail, roles: effectiveRoles });
      }

      const params = new URLSearchParams(location.search);
      const from = params.get("from");

      if (effectiveRoles.includes("ADMIN")) {
        navigate("/admin", { replace: true });
      } else {
        navigate(from || returnTo || "/");
      }

      return;
    } catch (requestError) {
      setError(
        extractApiErrorMessage(
          requestError,
          "We could not sign you in. Please check your email and password."
        )
      );
    } finally {
      setLoadingEmail(false);
    }
  };

  // 2. Continue with Google
  const handleGoogleLogin = async () => {
    setError("");
    setInfoMessage("");
    setLoadingGoogle(true);

    try {
      sessionStorage.setItem("oauth_provider", "GOOGLE");
      sessionStorage.setItem("oauth_redirect_path", adminMode ? "/admin" : returnTo);
      sessionStorage.setItem("oauth_admin_mode", String(adminMode));

      const redirectPath = adminMode ? "/admin" : returnTo;
      const response = await authService.getGoogleAuthUrl(redirectPath);
      const { url, state, code_verifier } = response.data;

      sessionStorage.setItem("oauth_state", state);
      if (code_verifier) {
        sessionStorage.setItem("oauth_code_verifier", code_verifier);
      }

      window.location.href = url;
    } catch (requestError) {
      setLoadingGoogle(false);
      setError(
        extractApiErrorMessage(
          requestError,
          "Google sign-in is not configured yet. Please use email and password."
        )
      );
    }
  };

  // 3. Continue with DigiLocker
  const handleDigiLockerLogin = () => {
    setError("");
    setInfoMessage(
      "DigiLocker sign-in is currently in development. Please use Google or Email & Password to continue."
    );
  };

  const handleForgotPassword = (e) => {
    e.preventDefault();
    setInfoMessage(t("auth.forgot_password_msg"));
  };

  return (
    <div>
      <div className="mb-9 border-b border-line pb-7">
        <h1 className="text-[30px] mb-3 flex items-center gap-2">
          {adminMode && <ShieldCheck className="h-6 w-6 text-accent-ink" />}
          {adminMode ? t("auth.admin_sign_in") : t("auth.sign_in")}
        </h1>
        <p className="max-w-[56ch]">
          {adminMode ? t("auth.sign_in_admin_desc") : t("auth.sign_in_citizen_desc")}
        </p>
      </div>

      <div className="max-w-[440px] mx-auto">
        <Card className="p-6 sm:p-8">
          {error && (
            <div
              className="text-[13px] text-excl-ink bg-excl-tint border border-excl-tint rounded-sm px-3.5 py-2.5 mb-5"
              role="alert"
            >
              {error}
            </div>
          )}

          {infoMessage && (
            <div
              className="text-[13px] text-accent-ink bg-accent-tint border border-accent-tint rounded-sm px-3.5 py-2.5 mb-5"
              role="status"
            >
              {infoMessage}
            </div>
          )}

          {/* Social / OAuth Options */}
          <div className="space-y-3">
            <button
              type="button"
              onClick={handleGoogleLogin}
              disabled={anyLoading}
              className="w-full flex items-center justify-center gap-3 py-2.5 px-4 border border-line rounded-sm bg-white hover:bg-paper text-sm font-medium text-ink transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              <GoogleIcon />
              <span>
                {loadingGoogle ? t("auth.connecting_google") : t("auth.continue_google")}
              </span>
            </button>

            <button
              type="button"
              onClick={handleDigiLockerLogin}
              disabled={anyLoading}
              className="w-full flex items-center justify-center gap-3 py-2.5 px-4 border border-line rounded-sm bg-white hover:bg-paper text-sm font-medium text-ink transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              <DigiLockerIcon />
              <span>
                {loadingDigiLocker ? t("auth.connecting_digilocker") : t("auth.continue_digilocker")}
              </span>
            </button>
          </div>

          {/* Divider */}
          <div className="relative my-6 flex items-center justify-center">
            <div className="border-t border-line w-full" />
            <span className="bg-paper-raised px-3 text-xs uppercase font-medium tracking-wider text-ink-soft absolute">
              {t("auth.or")}
            </span>
          </div>

          {/* Email & Password Form */}
          <form onSubmit={handleEmailSubmit} noValidate className="space-y-5">
            <Input
              id="login-email"
              label={t("auth.email")}
              type="email"
              required
              translate="no"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              autoComplete="email"
              disabled={anyLoading}
            />

            <div>
              <PasswordInput
                id="login-password"
                label={t("auth.password")}
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete="current-password"
                disabled={anyLoading}
              />
              <div className="flex justify-end mt-1.5">
                <button
                  type="button"
                  onClick={handleForgotPassword}
                  className="text-xs text-ink-soft hover:text-ink transition-colors"
                >
                  {t("auth.forgot_password")}
                </button>
              </div>
            </div>

            <div className="flex flex-col-reverse sm:flex-row sm:items-center sm:justify-between gap-3 pt-2">
              {adminMode ? (
                <Link to="/login" className="text-sm text-ink-soft hover:text-ink">
                  {t("nav.citizen_login")}
                </Link>
              ) : (
                <Link to="/register" className="text-sm text-ink-soft hover:text-ink">
                  {t("auth.no_account")}
                </Link>
              )}

              <Button type="submit" disabled={anyLoading || !email || !password} className="w-full sm:w-auto">
                {loadingEmail
                  ? t("auth.signing_in")
                  : adminMode
                    ? t("auth.sign_in_admin_btn")
                    : t("auth.sign_in")}
              </Button>
            </div>
          </form>
        </Card>

        <p className="mt-8 text-center text-xs text-ink-soft">
          {adminMode ? t("auth.admin_note") : t("auth.demo_note")}
        </p>
        {adminMode && <p className="mt-3 text-center text-sm text-ink-soft">Need administrator access? <Link to="/request-admin-access" className="text-accent-ink underline">Submit a request for review</Link>.</p>}
      </div>
    </div>
  );
}
