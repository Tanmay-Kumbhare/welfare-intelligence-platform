import { Outlet, useLocation } from "react-router-dom";
import AccessibilityToolbar from "./AccessibilityToolbar";
import Header from "./Header";
import LatestUpdatesBar from "./LatestUpdatesBar";
import Footer from "./Footer";

export default function Layout() {
  const { pathname } = useLocation();
  const showUpdatesBar = pathname === "/";

  return (
    <div className="min-h-screen flex flex-col bg-paper overflow-x-clip">
      <AccessibilityToolbar />
      <Header />
      {showUpdatesBar && <LatestUpdatesBar />}
      <main id="main-content" tabIndex={-1} className="flex-1 w-full max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-7 sm:py-9 pb-24 sm:pb-16 focus:outline-none">
        <Outlet />
      </main>
      <Footer />
    </div>
  );
}
