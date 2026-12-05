import { NavLink, useNavigate } from "react-router-dom";
import { useEffect, useRef, useState } from "react";
import { User, LogOut, HelpCircle, ShieldCheck } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { getUser, clearAuth } from "../../services/auth";
import { authService } from "../../services/api";
import { useLanguage } from "../../i18n/LanguageContext";
import LanguageSelector from "./LanguageSelector";

const PRIMARY_LINKS = [
  { to: "/", key: "nav.home", label: "Home", end: true },
  { to: "/dashboard", key: "nav.dashboard", label: "Dashboard" },
  { to: "/schemes", key: "nav.schemes", label: "Schemes" },
  { to: "/explore", key: "nav.explore", label: "Explore" },
  { to: "/check-eligibility", key: "nav.check_eligibility", label: "Check Eligibility" },
  { to: "/documents", key: "nav.documents", label: "Documents" },
  { to: "/profile", key: "nav.profile", label: "My Profile" },
];

function navClasses({ isActive }) {
  return `font-sans text-sm px-3 py-2 border-b-2 transition-colors ${
    isActive
      ? "text-ink border-accent font-medium"
      : "text-ink-soft border-transparent hover:text-ink"
  }`;
}

function UserMenu({ user, onLogout, t }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const rootRef = useRef(null);

  // Close on outside click or Escape.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event) => {
      if (rootRef.current && !rootRef.current.contains(event.target)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const handleLogout = async () => {
    setOpen(false);
    await onLogout();
    navigate("/login");
  };

  return (
    <div className="relative" ref={rootRef}>
      <button
        type="button"
        className="flex items-center justify-center h-9 w-9 rounded-full bg-accent-tint text-accent-ink hover:bg-accent hover:text-white transition-colors"
        aria-label={t("nav.account_menu")}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <User className="h-4.5 w-4.5" />
      </button>
      {open && (
        <div className="absolute right-0 mt-2 w-52 bg-paper-raised border border-line rounded-sm shadow-md z-20">
          <div className="border-b border-line py-2 px-3">
            <p className="text-xs text-ink-soft truncate notranslate" translate="no" title={user?.email}>
              {user?.email}
            </p>
          </div>
          <NavLink
            to="/profile"
            className="block px-3 py-2 text-sm text-ink hover:bg-accent-tint"
            onClick={() => setOpen(false)}
          >
            {t("nav.profile")}
          </NavLink>
          <button
            type="button"
            className="w-full text-left px-3 py-2 text-sm text-excl-ink hover:bg-excl-tint"
            onClick={handleLogout}
          >
            <LogOut className="h-4 w-4 inline mr-2" /> {t("nav.sign_out")}
          </button>
        </div>
      )}
    </div>
  );
}

export default function Header() {
  const { t } = useLanguage();
  const auth = useAuth();
  const [fallbackUser, setFallbackUser] = useState(getUser);
  const [loggingOut, setLoggingOut] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
  const loginRef = useRef(null);

  // Close the login dropdown on outside click or Escape.
  useEffect(() => {
    if (!loginOpen) return;
    const onPointerDown = (event) => {
      if (loginRef.current && !loginRef.current.contains(event.target)) {
        setLoginOpen(false);
      }
    };
    const onKeyDown = (event) => {
      if (event.key === "Escape") setLoginOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [loginOpen]);

  useEffect(() => {
    if (auth) return;
    const handleAuthChange = () => {
      setFallbackUser(getUser());
    };
    window.addEventListener("auth-change", handleAuthChange);
    window.addEventListener("storage", handleAuthChange);
    return () => {
      window.removeEventListener("auth-change", handleAuthChange);
      window.removeEventListener("storage", handleAuthChange);
    };
  }, [auth]);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      if (auth) {
        await auth.logout();
      } else {
        await authService.logout().catch(() => {});
        clearAuth();
      }
    } finally {
      setLoggingOut(false);
    }
  };

  const user = auth ? auth.user : fallbackUser;
  const isChecking = Boolean(auth?.isChecking);
  const isAdmin = auth ? auth.isAdmin : Boolean(user?.roles?.includes("ADMIN"));

  return (
    <header className="bg-paper-raised border-b-[3px] border-accent">
      <div className="max-w-[1040px] mx-auto px-5 sm:px-7 py-4 flex items-center justify-between gap-6 flex-wrap">
        <NavLink to="/" className="flex items-center" aria-label="VidyaSetu Home">
          <img
            src="/vidyasetu-logo.svg"
            alt="VidyaSetu - Welfare Intelligence Platform"
            className="h-10 w-auto object-contain"
          />
        </NavLink>

        <div className="flex items-center gap-3 flex-wrap">
          <nav aria-label="Site pages" className="flex items-center gap-1 flex-wrap">
            {PRIMARY_LINKS.map((link) => (
              <NavLink key={link.to} to={link.to} end={link.end} className={navClasses}>
                {t(link.key, link.label)}
              </NavLink>
            ))}
            {isAdmin && (
              <NavLink
                to="/admin"
                className={navClasses}
                title={t("nav.admin")}
              >
                <ShieldCheck className="h-4 w-4 inline mr-1 -mt-0.5" />
                {t("nav.admin")}
              </NavLink>
            )}
            <NavLink
              to="/help"
              className="flex items-center gap-1 font-sans text-sm px-3 py-2 text-ink-soft hover:text-ink"
            >
              <HelpCircle className="h-4 w-4" />
              {t("nav.help")}
            </NavLink>
          </nav>

          <LanguageSelector variant="citizen" />

          {user && <UserMenu user={user} onLogout={handleLogout} t={t} />}

          {!user && !isChecking && (
            <div className="flex items-center gap-2">
              <div className="relative" ref={loginRef}>
                <button
                  type="button"
                  className="font-sans text-sm px-4 py-2 rounded-sm bg-accent text-white hover:bg-accent-ink transition-colors font-medium"
                  aria-expanded={loginOpen}
                  aria-haspopup="menu"
                  onClick={() => setLoginOpen((v) => !v)}
                >
                  {t("nav.login")} ▾
                </button>
                {loginOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 mt-2 w-56 bg-paper-raised border border-line rounded-sm shadow-md z-20"
                  >
                    <NavLink
                      to="/login"
                      role="menuitem"
                      className="block px-4 py-3 text-sm text-ink hover:bg-accent-tint"
                      onClick={() => setLoginOpen(false)}
                    >
                      {t("nav.citizen_login")}
                      <span className="block text-xs text-ink-soft mt-0.5">
                        {t("nav.citizen_login_desc")}
                      </span>
                    </NavLink>
                    <NavLink
                      to="/login?mode=admin"
                      role="menuitem"
                      className="block px-4 py-3 text-sm text-ink hover:bg-accent-tint border-t border-line"
                      onClick={() => setLoginOpen(false)}
                    >
                      <ShieldCheck className="h-4 w-4 inline mr-1.5 -mt-0.5" />
                      {t("nav.admin_login")}
                      <span className="block text-xs text-ink-soft mt-0.5">
                        {t("nav.admin_login_desc")}
                      </span>
                    </NavLink>
                  </div>
                )}
              </div>
              <NavLink
                to="/register"
                className="font-sans text-sm px-4 py-2 rounded-sm border border-accent text-accent-ink hover:bg-accent-tint transition-colors font-medium"
              >
                {t("nav.register")}
              </NavLink>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
