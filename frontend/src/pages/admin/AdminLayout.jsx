import { NavLink, Outlet, Link as RouterLink, useLocation, useNavigate } from "react-router-dom";
import { Suspense, useEffect, useRef, useState } from "react";
import {
  Activity, BrainCircuit, BriefcaseBusiness, ChevronRight, ClipboardList,
  Database, ExternalLink, FileText, FlaskConical, History, Landmark, LayoutDashboard,
  ListChecks, LogOut, Menu, SearchCheck, ShieldCheck, Users, X,
} from "lucide-react";
import AdminGate from "../../components/auth/AdminGate";
import LazyRouteBoundary from "../../components/ui/LazyRouteBoundary";
import { LoadingState } from "../../components/ui/StatusStates";
import { useAuth } from "../../context/AuthContext";
import LanguageSelector from "../../components/layout/LanguageSelector";
import { useLanguage } from "../../i18n/LanguageContext";
import { getUser, clearAuth } from "../../services/auth";
import { authService } from "../../services/api";

const NAV_GROUPS = [
  { label: "Dashboard", links: [{ to: "/admin", label: "Overview", icon: LayoutDashboard, end: true }] },
  { label: "Management", links: [
    { to: "/admin/users", label: "Users", icon: Users },
    { to: "/admin/submissions", label: "Submissions", icon: FileText },
    { to: "/admin/schemes", label: "Schemes", icon: Landmark },
    { to: "/admin/publication", label: "Drafts and approvals", icon: ShieldCheck },
    { to: "/admin/rule-candidates", label: "Rule candidates", icon: ListChecks },
  ] },
  { label: "Scheme intelligence", links: [
    { to: "/admin/sources", label: "Sources", icon: FlaskConical },
    { to: "/admin/discovery", label: "Discovery review", icon: SearchCheck },
    { to: "/admin/intelligence", label: "Extraction review", icon: BrainCircuit },
    { to: "/admin/resources", label: "Resources", icon: Database },
  ] },
  { label: "Operations", links: [
    { to: "/admin/jobs", label: "Background jobs", icon: BriefcaseBusiness },
    { to: "/admin/ingestion-runs", label: "Ingestion history", icon: History },
    { to: "/admin/audit", label: "Audit logs", icon: ClipboardList },
    { to: "/admin/monitoring", label: "Source monitoring", icon: Activity },
  ] },
];

const ROUTE_TITLES = [
  ["/admin", "Overview"], ["/admin/users", "Users"], ["/admin/submissions", "Submissions"],
  ["/admin/schemes", "Schemes"], ["/admin/rule-candidates", "Rule candidates"],
  ["/admin/publication", "Drafts and approvals"], ["/admin/monitoring", "Source monitoring"],
  ["/admin/sources", "Sources"], ["/admin/discovery", "Discovery review"],
  ["/admin/intelligence", "Scheme intelligence"], ["/admin/resources", "Resources"],
  ["/admin/jobs", "Background jobs"], ["/admin/ingestion-runs", "Ingestion history"],
  ["/admin/audit", "Audit logs"], ["/admin/snapshots", "Source snapshots"],
];

function SidebarNav({ onNavigate, t }) {
  return <nav aria-label="Admin sections" className="space-y-6">
    {NAV_GROUPS.map((group) => <section key={group.label}>
      <h2 className="px-3 mb-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500">{group.label}</h2>
      <div className="space-y-1">{group.links.map(({ to, label, icon: Icon, end }) => <NavLink key={to} to={to} end={end}
        onClick={onNavigate} className={({ isActive }) => `group flex items-center gap-3 rounded-md border-l-2 px-3 py-2.5 text-[13px] transition-colors ${isActive ? "active border-[#b4691e] bg-[#f3efe6] text-[#102947] font-semibold" : "border-transparent text-slate-700 hover:bg-[#f8f6f0] hover:text-[#102947]"}`}>
        <Icon className="h-4 w-4 shrink-0" aria-hidden="true"/><span className="min-w-0 flex-1">{t(`admin.nav.${label.toLowerCase().replaceAll(" ", "_")}`, label)}</span><ChevronRight className="h-3.5 w-3.5 opacity-0 group-[.active]:opacity-100" aria-hidden="true"/>
      </NavLink>)}</div>
    </section>)}
  </nav>;
}

export default function AdminLayout() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const auth = useAuth();
  const user = auth ? auth.user : getUser();
  const [menuOpen, setMenuOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const menuRef = useRef(null);
  const pageTitle = [...ROUTE_TITLES].reverse().find(([path]) => location.pathname === path || location.pathname.startsWith(`${path}/`))?.[1] || "Admin console";

  useEffect(() => {
    if (!menuOpen && !mobileNavOpen) return undefined;
    const onPointerDown = (event) => {
      if (menuOpen && menuRef.current && !menuRef.current.contains(event.target)) setMenuOpen(false);
    };
    const onKeyDown = (event) => { if (event.key === "Escape") { setMenuOpen(false); setMobileNavOpen(false); } };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => { document.removeEventListener("mousedown", onPointerDown); document.removeEventListener("keydown", onKeyDown); };
  }, [menuOpen, mobileNavOpen]);

  const handleLogout = async () => {
    setMenuOpen(false);
    try { if (auth) await auth.logout(); else { await authService.logout().catch(() => {}); clearAuth(); } }
    finally { navigate("/login"); }
  };

  return <AdminGate>
    <div className="min-h-screen bg-[#f8f6f0] text-[#0f1e36]">
      <a href="#admin-main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100] focus:rounded focus:bg-white focus:px-4 focus:py-2">Skip to admin content</a>
      <header className="sticky top-0 z-40 border-b border-[#e5e0d5] bg-[#fffefa]/95 backdrop-blur">
        <div className="flex h-[66px] items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button type="button" onClick={() => setMobileNavOpen(true)} aria-label="Open admin navigation" className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-slate-200 text-[#102947] hover:bg-slate-50 lg:hidden"><Menu className="h-5 w-5"/></button>
            <RouterLink to="/admin" className="flex shrink-0 items-center gap-2" aria-label="VidyaSetu admin overview"><img src="/vidyasetu-logo.svg" alt="VidyaSetu" className="h-9 w-auto"/><span className="hidden border-l border-slate-200 pl-3 text-xs font-semibold text-[#102947] sm:inline">Admin console</span></RouterLink>
            <div className="hidden items-center gap-2 pl-3 text-xs text-slate-500 md:flex"><span aria-hidden="true">/</span><span>{pageTitle}</span></div>
          </div>
          <div className="flex items-center gap-2 sm:gap-4">
            <RouterLink to="/" className="hidden items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-[#102947] sm:inline-flex"><ExternalLink className="h-3.5 w-3.5"/>View citizen site</RouterLink>
            <LanguageSelector variant="admin"/>
            <div className="relative" ref={menuRef}>
              <button type="button" className="flex h-10 max-w-[210px] items-center gap-2 rounded-md px-2 text-sm hover:bg-slate-50" aria-label={t("nav.account_menu")} aria-expanded={menuOpen} onClick={() => setMenuOpen((v) => !v)}>
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#e9eff5] text-[#102947]"><ShieldCheck className="h-4 w-4"/></span><span className="hidden truncate text-xs font-medium text-slate-700 sm:block">{user?.email}</span>
              </button>
              {menuOpen && <div className="absolute right-0 top-12 z-50 w-60 overflow-hidden rounded-lg border border-slate-200 bg-white shadow-xl"><div className="border-b border-slate-100 px-4 py-3"><p className="truncate text-sm font-medium">{user?.email}</p><p className="mt-1 text-xs text-slate-500">Administrator</p></div><button type="button" className="w-full px-4 py-3 text-left text-sm text-rose-700 hover:bg-rose-50" onClick={handleLogout}><LogOut className="mr-2 inline h-4 w-4"/>Sign out</button></div>}
            </div>
          </div>
        </div>
      </header>
      <div className="mx-auto flex min-h-[calc(100vh-66px)] max-w-[1720px]">
        <aside className="sticky top-[66px] hidden h-[calc(100vh-66px)] w-[246px] shrink-0 overflow-y-auto border-r border-[#e5e0d5] bg-[#fffefa] px-3 py-6 lg:block"><SidebarNav t={t}/><div className="mt-8 rounded-lg border border-[#e5e0d5] bg-[#f8f6f0] p-3"><p className="flex items-center gap-2 text-xs font-semibold"><Activity className="h-4 w-4 text-emerald-700"/>Admin workspace</p><p className="mt-1 text-[11px] leading-4 text-slate-500">Changes remain subject to review and audit.</p></div></aside>
        <main id="admin-main" tabIndex={-1} className="min-w-0 flex-1 px-4 py-6 focus:outline-none sm:px-6 sm:py-8 xl:px-9">
          <LazyRouteBoundary><Suspense fallback={<LoadingState label="Loading admin section…"/>}><Outlet/></Suspense></LazyRouteBoundary>
        </main>
      </div>
      <footer className="border-t border-[#e5e0d5] bg-[#fffefa] px-5 py-3 text-xs text-slate-500 lg:pl-[270px]">VidyaSetu Administration · Welfare Intelligence Platform</footer>
      {mobileNavOpen && <div className="fixed inset-0 z-50 lg:hidden"><button type="button" aria-label="Close navigation" className="absolute inset-0 bg-slate-950/40" onClick={() => setMobileNavOpen(false)}/><aside className="relative h-full w-[min(310px,88vw)] overflow-y-auto bg-white px-4 py-5 shadow-2xl"><div className="mb-6 flex items-center justify-between"><RouterLink to="/admin" onClick={() => setMobileNavOpen(false)}><img src="/vidyasetu-logo.svg" alt="VidyaSetu" className="h-9 w-auto"/></RouterLink><button type="button" aria-label="Close navigation" onClick={() => setMobileNavOpen(false)} className="rounded p-2 hover:bg-slate-100"><X className="h-5 w-5"/></button></div><SidebarNav t={t} onNavigate={() => setMobileNavOpen(false)}/><RouterLink to="/" className="mt-6 flex items-center gap-2 border-t border-slate-200 pt-4 text-sm text-slate-600"><ExternalLink className="h-4 w-4"/>View citizen site</RouterLink></aside></div>}
    </div>
  </AdminGate>;
}
