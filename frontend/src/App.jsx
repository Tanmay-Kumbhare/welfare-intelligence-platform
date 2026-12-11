import { lazy, Suspense } from "react";
import { BrowserRouter, Routes, Route, Navigate, useLocation } from "react-router-dom";
import { AuthProvider } from "./context/AuthContext";
import { LanguageProvider } from "./i18n/LanguageContext";
import Layout from "./components/layout/Layout";
import AccessibilityToolbar from "./components/layout/AccessibilityToolbar";
import AuthLayout from "./components/auth/AuthLayout";
import LazyRouteBoundary from "./components/ui/LazyRouteBoundary";
import { LoadingState } from "./components/ui/StatusStates";

// Route-level lazy loading: keep initial entry limited to shell + router + auth context.
// Citizen routes and admin portal are split into separate on-demand chunks.
const ChatWidget = lazy(() => import("./components/chat/ChatWidget"));
const HomePage = lazy(() => import("./pages/HomePage"));
const DashboardPage = lazy(() => import("./pages/DashboardPage"));
const CheckEligibilityPage = lazy(() => import("./pages/CheckEligibilityPage"));
const ProfilePage = lazy(() => import("./pages/ProfilePage"));
const LoginPage = lazy(() => import("./pages/auth/LoginPage"));
const RegisterPage = lazy(() => import("./pages/auth/RegisterPage"));
const AdminAccessRequestPage = lazy(() => import("./pages/auth/AdminAccessRequestPage"));
const OAuthCallbackPage = lazy(() => import("./pages/auth/OAuthCallbackPage"));
const ProfileCompletionGate = lazy(() => import("./pages/auth/ProfileCompletionGate"));
const NotFoundPage = lazy(() => import("./pages/NotFoundPage"));

const SchemeDetailPage = lazy(() => import("./pages/SchemeDetailPage"));
const ExplorePage = lazy(() => import("./pages/ExplorePage"));
const ResultsPage = lazy(() => import("./pages/ResultsPage"));
const WhyExcludedPage = lazy(() => import("./pages/WhyExcludedPage"));
const HelpPage = lazy(() => import("./pages/HelpPage"));
const DocumentsPage = lazy(() => import("./pages/DocumentsPage"));

const AdminLayout = lazy(() => import("./pages/admin/AdminLayout"));
const AdminOverviewPage = lazy(() => import("./pages/admin/AdminOverviewPage"));
const AdminUsersPage = lazy(() => import("./pages/admin/AdminUsersPage"));
const AdminSchemesPage = lazy(() => import("./pages/admin/AdminSchemesPage"));
const AdminSubmissionsPage = lazy(() => import("./pages/admin/AdminSubmissionsPage"));
const AdminSourcesPage = lazy(() => import("./pages/admin/AdminSourcesPage"));
const AdminSourceDetailPage = lazy(() => import("./pages/admin/AdminSourceDetailPage"));
const AdminResourcesPage = lazy(() => import("./pages/admin/AdminResourcesPage"));
const AdminResourceDetailPage = lazy(() => import("./pages/admin/AdminResourceDetailPage"));
const AdminIngestionRunsPage = lazy(() => import("./pages/admin/AdminIngestionRunsPage"));
const AdminIngestionRunDetailPage = lazy(
  () => import("./pages/admin/AdminIngestionRunDetailPage")
);
const AdminJobsPage = lazy(() => import("./pages/admin/AdminJobsPage"));
const AdminDiscoveryPage = lazy(() => import("./pages/admin/AdminDiscoveryPage"));
const AdminIntelligencePage = lazy(() => import("./pages/admin/AdminIntelligencePage"));
const AdminJobDetailPage = lazy(() => import("./pages/admin/AdminJobDetailPage"));
const AdminSnapshotPage = lazy(() => import("./pages/admin/AdminSnapshotPage"));
const AdminSchemeDetailPage = lazy(() => import("./pages/admin/AdminSchemeDetailPage"));
const AdminAuditPage = lazy(() => import("./pages/admin/AdminAuditPage"));
const AdminRuleCandidatesPage = lazy(() => import("./pages/admin/AdminRuleCandidatesPage"));
const AdminPublicationPage = lazy(() => import("./pages/admin/AdminPublicationPage"));
const AdminMonitoringPage = lazy(() => import("./pages/admin/AdminMonitoringPage"));

function RouteLoader() {
  return (
    <div className="min-h-[50vh] flex items-center justify-center">
      <LoadingState label="Loading page…" />
    </div>
  );
}

function SchemesRedirect() {
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  const next = new URLSearchParams();
  for (const [k, v] of params.entries()) {
    if (k === "search" && !params.has("q")) {
      next.set("q", v);
    } else {
      next.set(k, v);
    }
  }
  const qs = next.toString();
  return <Navigate to={qs ? `/explore?${qs}` : "/explore"} replace />;
}

function RouteAwareChatWidget() {
  const location = useLocation();
  // The assistant is citizen/profile oriented; keeping it off admin screens
  // prevents a fixed control from covering review actions and tables.
  return location.pathname.startsWith("/admin") ? null : <ChatWidget />;
}

function App() {
  return (
    <AuthProvider>
      <LanguageProvider>
        <BrowserRouter>
          <AccessibilityToolbar />
          <LazyRouteBoundary>
            <Suspense fallback={<RouteLoader />}>
              <Routes>
                {/* Citizen area: shared Layout with the citizen Header/Footer. */}
                <Route element={<Layout />}>
                  <Route path="/login" element={<LoginPage />} />
                  <Route path="/register" element={<RegisterPage />} />
                  <Route path="/request-admin-access" element={<AdminAccessRequestPage />} />
                  <Route path="/auth/callback" element={<OAuthCallbackPage />} />

              <Route path="/" element={<HomePage />} />

              <Route element={<AuthLayout />}>
                <Route path="/profile" element={<ProfilePage />} />
                <Route path="/documents" element={<DocumentsPage />} />
                <Route element={<ProfileCompletionGate />}>
                  <Route path="/dashboard" element={<DashboardPage />} />
                  <Route path="/schemes" element={<SchemesRedirect />} />
                  <Route path="/schemes/:id" element={<SchemeDetailPage />} />
                  <Route path="/explore" element={<ExplorePage />} />
                  <Route path="/help" element={<HelpPage />} />
                  <Route path="/results/:citizenId" element={<ResultsPage />} />
                  <Route path="/why-excluded/:citizenId/:schemeId" element={<WhyExcludedPage />} />
                </Route>
              </Route>

              <Route path="/check-eligibility" element={<CheckEligibilityPage />} />
            </Route>

          {/* Admin area: completely separate shell */}
          <Route path="/admin" element={<AdminLayout />}>
            <Route index element={<AdminOverviewPage />} />
            <Route path="users" element={<AdminUsersPage />} />
            <Route path="schemes" element={<AdminSchemesPage />} />
            <Route path="schemes/:id" element={<AdminSchemeDetailPage />} />
            <Route path="submissions" element={<AdminSubmissionsPage />} />
            <Route path="sources" element={<AdminSourcesPage />} />
            <Route path="sources/:id" element={<AdminSourceDetailPage />} />
            <Route path="resources" element={<AdminResourcesPage />} />
            <Route path="resources/:id" element={<AdminResourceDetailPage />} />
            <Route path="ingestion-runs" element={<AdminIngestionRunsPage />} />
            <Route path="ingestion-runs/:id" element={<AdminIngestionRunDetailPage />} />
            <Route path="jobs" element={<AdminJobsPage />} />
            <Route path="jobs/:id" element={<AdminJobDetailPage />} />
            <Route path="discovery" element={<AdminDiscoveryPage />} />
            <Route path="intelligence" element={<AdminIntelligencePage />} />
            <Route path="publication" element={<AdminPublicationPage />} />
            <Route path="monitoring" element={<AdminMonitoringPage />} />
            <Route path="snapshots/:id" element={<AdminSnapshotPage />} />
            <Route path="rule-candidates" element={<AdminRuleCandidatesPage />} />
            <Route path="audit" element={<AdminAuditPage />} />
          </Route>

          <Route path="*" element={<NotFoundPage />} />
              </Routes>
            </Suspense>
          </LazyRouteBoundary>
          <Suspense fallback={null}>
            <RouteAwareChatWidget />
          </Suspense>
        </BrowserRouter>
      </LanguageProvider>
    </AuthProvider>
  );
}

export default App;
