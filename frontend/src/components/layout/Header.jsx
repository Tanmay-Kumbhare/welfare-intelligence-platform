import { NavLink, useNavigate } from "react-router-dom";
import { useEffect, useRef, useState } from "react";
import { User, LogOut, HelpCircle, ShieldCheck, Menu, X } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { getUser, clearAuth } from "../../services/auth";
import { authService } from "../../services/api";
import { useLanguage } from "../../i18n/LanguageContext";
import LanguageSelector from "./LanguageSelector";

const PRIMARY_LINKS = [
  { to: "/", key: "nav.home", label: "Home", end: true },
  { to: "/dashboard", key: "nav.dashboard", label: "Dashboard" },
  { to: "/explore", key: "nav.explore_schemes", label: "Explore Schemes" },
  { to: "/check-eligibility", key: "nav.check_eligibility", label: "Check Eligibility" },
  { to: "/documents", key: "nav.documents", label: "Documents" },
  { to: "/profile", key: "nav.profile", label: "My Profile" },
];

function navClasses({ isActive }) {
  return `font-sans text-[0.8125rem] px-2.5 py-1.5 border-b-2 transition-colors whitespace-nowrap ${
    isActive
      ? "text-[#0F1E36] border-[#B4691E] font-semibold"
      : "text-ink-soft border-transparent hover:text-[#0F1E36]"
  }`;
}

function mobileNavClasses({ isActive }) {
  return `flex items-center min-h-[44px] font-sans text-sm px-3 py-2 rounded-sm transition-colors ${
    isActive
      ? "bg-accent-tint text-accent-ink font-semibold"
      : "text-ink hover:bg-surface-soft"
  }`;
}

function UserMenu({ user, onLogout, t, isAdmin }) {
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
        <div className="absolute end-0 mt-2 w-52 bg-paper-raised border border-line rounded-sm shadow-md z-30">
          <div className="border-b border-line py-2 px-3">
            <p className="text-xs text-ink-soft truncate notranslate" translate="no" title={user?.email}>
              {user?.email}
            </p>
          </div>
          {isAdmin && <NavLink to="/admin" className="block px-3 py-2 text-sm text-ink hover:bg-accent-tint" onClick={() => setOpen(false)}>{t("nav.admin")}</NavLink>}
          {!isAdmin && <NavLink
            to="/profile"
            className="block px-3 py-2 text-sm text-ink hover:bg-accent-tint"
            onClick={() => setOpen(false)}
          >
            {t("nav.profile")}
          </NavLink>}
          <button
            type="button"
            className="w-full text-start px-3 py-2 text-sm text-excl-ink hover:bg-excl-tint"
            onClick={handleLogout}
          >
            <LogOut className="h-4 w-4 inline me-2" /> {t("nav.sign_out")}
          </button>
        </div>
      )}
    </div>
  );
}

export default function Header() {
  const { t, language } = useLanguage();
  // Several translated page labels are too long for the fixed desktop row.
  // Keep those locales in the same accessible menu used at tablet widths.
  const compactLocaleNavigation = ["kn", "ml", "or", "ta", "te"].includes(language);
  const auth = useAuth();
  const [fallbackUser, setFallbackUser] = useState(getUser);
  const [loggingOut, setLoggingOut] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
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
    <header className="bg-paper-raised border-b-[3px] border-accent sticky top-0 z-30">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-2.5 flex items-center justify-between gap-3">
        <NavLink to={isAdmin ? "/admin" : "/"} className="flex items-center shrink-0" aria-label="VidyaSetu Home">
          <img
            src="/vidyasetu-logo.svg"
            alt="VidyaSetu - Welfare Intelligence Platform"
            className="h-9 sm:h-10 w-auto object-contain"
          />
        </NavLink>

        {/* Desktop single-row navigation */}
        <nav
          aria-label="Site pages"
          className={`${compactLocaleNavigation ? "hidden" : "hidden lg:flex"} items-center gap-0.5 min-w-0`}
        >
          {!isAdmin && PRIMARY_LINKS.map((link) => (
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
              <ShieldCheck className="h-3.5 w-3.5 inline me-1 -mt-0.5" />
              {t("nav.admin")}
            </NavLink>
          )}
          {!isAdmin && <NavLink
            to="/help"
            className={({ isActive }) =>
              `flex items-center gap-1 font-sans text-[0.8125rem] px-2.5 py-1.5 border-b-2 transition-colors whitespace-nowrap ${
                isActive
                  ? "text-ink border-accent font-semibold"
                  : "text-ink-soft border-transparent hover:text-ink"
              }`
            }
          >
            <HelpCircle className="h-3.5 w-3.5" />
            {t("nav.help")}
          </NavLink>}
        </nav>

        {/* Right utility controls */}
        <div className="flex items-center gap-2 shrink-0">
          <LanguageSelector variant="citizen" />

          {user && <UserMenu user={user} onLogout={handleLogout} t={t} isAdmin={isAdmin} />}

          {!user && !isChecking && (
            <div className="hidden sm:flex items-center gap-2">
              <div className="relative" ref={loginRef}>
                <button
                  type="button"
                  className="font-sans text-xs sm:text-sm px-3.5 py-1.5 rounded-sm bg-accent text-white hover:bg-accent-ink transition-colors font-medium whitespace-nowrap"
                  aria-expanded={loginOpen}
                  aria-haspopup="menu"
                  onClick={() => setLoginOpen((v) => !v)}
                >
                  {t("nav.login")} ▾
                </button>
                {loginOpen && (
                  <div
                    role="menu"
                    className="absolute end-0 mt-2 w-56 bg-paper-raised border border-line rounded-sm shadow-md z-30"
                  >
          {!isAdmin && <NavLink
                      to="/login"
                      role="menuitem"
                      className="block px-4 py-3 text-sm text-ink hover:bg-accent-tint"
                      onClick={() => setLoginOpen(false)}
                    >
                      {t("nav.citizen_login")}
                      <span className="block text-xs text-ink-soft mt-0.5">
                        {t("nav.citizen_login_desc")}
                      </span>
          </NavLink>}
                    <NavLink
                      to="/login?mode=admin"
                      role="menuitem"
                      className="block px-4 py-3 text-sm text-ink hover:bg-accent-tint border-t border-line"
                      onClick={() => setLoginOpen(false)}
                    >
                      <ShieldCheck className="h-4 w-4 inline me-1.5 -mt-0.5" />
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
                className="font-sans text-xs sm:text-sm px-3 py-1.5 rounded-sm border border-accent text-accent-ink hover:bg-accent-tint transition-colors font-medium whitespace-nowrap"
              >
                {t("nav.register")}
              </NavLink>
            </div>
          )}

          {/* Mobile/tablet hamburger trigger */}
          <button
            type="button"
            onClick={() => setMobileMenuOpen((prev) => !prev)}
            aria-expanded={mobileMenuOpen}
            aria-label={mobileMenuOpen ? "Close menu" : "Open menu"}
            className={`${compactLocaleNavigation ? "" : "lg:hidden"} inline-flex items-center justify-center h-11 w-11 rounded-sm border border-line bg-paper-raised text-ink hover:border-accent`}
          >
            {mobileMenuOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {/* Collapsible mobile & tablet drawer */}
      {mobileMenuOpen && (
        <nav
          aria-label="Mobile navigation"
          className={`${compactLocaleNavigation ? "" : "lg:hidden"} border-t border-line bg-paper-raised px-4 py-3 space-y-1 shadow-sm`}
        >
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1">
            {!isAdmin && PRIMARY_LINKS.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                end={link.end}
                className={mobileNavClasses}
                onClick={() => setMobileMenuOpen(false)}
              >
                {t(link.key, link.label)}
              </NavLink>
            ))}
            {!isAdmin && <NavLink
              to="/help"
              className={mobileNavClasses}
              onClick={() => setMobileMenuOpen(false)}
            >
              {t("nav.help")}
            </NavLink>}
            {isAdmin && (
              <NavLink
                to="/admin"
                className={mobileNavClasses}
                onClick={() => setMobileMenuOpen(false)}
              >
                {t("nav.admin")}
              </NavLink>
            )}
          </div>

          {!user && !isChecking && (
            <div className="sm:hidden flex items-center gap-2 pt-2 mt-2 border-t border-line">
              <NavLink
                to="/login"
                className="flex-1 text-center font-sans text-xs px-3 py-2 rounded-sm bg-accent text-white font-medium"
                onClick={() => setMobileMenuOpen(false)}
              >
                {t("nav.login")}
              </NavLink>
              <NavLink
                to="/register"
                className="flex-1 text-center font-sans text-xs px-3 py-2 rounded-sm border border-accent text-accent-ink font-medium"
                onClick={() => setMobileMenuOpen(false)}
              >
                {t("nav.register")}
              </NavLink>
            </div>
          )}
        </nav>
      )}
    </header>
  );
}
