import { useEffect, useRef, useState } from "react";
import { Contrast, SlidersHorizontal } from "lucide-react";
import { useLanguage } from "../../i18n/LanguageContext";

const STORAGE_KEY = "vidyasetu.a11y";
const MIN_STEP = -2;
const MAX_STEP = 2;
const STEP_TO_PERCENT = {
  "-2": 87.5,
  "-1": 93.75,
  "0": 100,
  "1": 109.375,
  "2": 118.75,
};

function getDesktopBaseMultiplier() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return 1;
  }
  if (window.matchMedia("(min-width: 1320px)").matches) return 1.25;
  if (window.matchMedia("(min-width: 1280px)").matches) return 1.1875;
  if (window.matchMedia("(min-width: 1024px)").matches) return 1.0625;
  return 1;
}

function readStoredPreferences() {
  if (typeof window === "undefined") {
    return { fontStep: 0, highContrast: false };
  }
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { fontStep: 0, highContrast: false };
    const parsed = JSON.parse(raw);
    const step = Number(parsed?.fontStep);
    const clamped =
      Number.isInteger(step) && step >= MIN_STEP && step <= MAX_STEP ? step : 0;
    return {
      fontStep: clamped,
      highContrast: Boolean(parsed?.highContrast),
    };
  } catch {
    return { fontStep: 0, highContrast: false };
  }
}

function applyDocumentPreferences(fontStep, highContrast) {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  if (fontStep === 0) {
    root.style.removeProperty("font-size");
  } else {
    const pct = STEP_TO_PERCENT[String(fontStep)] ?? 100;
    const scaled = Number((pct * getDesktopBaseMultiplier()).toFixed(5));
    root.style.fontSize = `${scaled}%`;
  }
  if (highContrast) {
    root.setAttribute("data-contrast", "high");
  } else {
    root.removeAttribute("data-contrast");
  }
}

export default function AccessibilityToolbar() {
  const { t } = useLanguage();
  const [prefs, setPrefs] = useState(readStoredPreferences);
  const [mobileOpen, setMobileOpen] = useState(false);
  const popoverRef = useRef(null);

  useEffect(() => {
    applyDocumentPreferences(prefs.fontStep, prefs.highContrast);
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      // Ignore storage quota errors in restricted browser contexts.
    }
    if (prefs.fontStep === 0 || typeof window === "undefined") return undefined;
    const onResize = () => applyDocumentPreferences(prefs.fontStep, prefs.highContrast);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [prefs]);

  useEffect(() => {
    if (!mobileOpen) return;
    const handlePointerDown = (e) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target)) {
        setMobileOpen(false);
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [mobileOpen]);

  const increaseFont = () =>
    setPrefs((prev) => ({ ...prev, fontStep: Math.min(MAX_STEP, prev.fontStep + 1) }));
  const resetFont = () =>
    setPrefs((prev) => ({ ...prev, fontStep: 0 }));
  const decreaseFont = () =>
    setPrefs((prev) => ({ ...prev, fontStep: Math.max(MIN_STEP, prev.fontStep - 1) }));
  const toggleContrast = () =>
    setPrefs((prev) => ({ ...prev, highContrast: !prev.highContrast }));

  const btnBase =
    "inline-flex items-center justify-center rounded-sm px-2 py-0.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-amber-300 disabled:opacity-45 disabled:cursor-not-allowed";

  const controls = (
    <>
      <div
        role="group"
        aria-label={t("a11y.text_size", "Text size")}
        className="inline-flex items-center gap-1"
      >
        <button
          type="button"
          onClick={increaseFont}
          disabled={prefs.fontStep >= MAX_STEP}
          aria-label={t("a11y.increase_font", "Increase text size")}
          title={t("a11y.increase_font", "Increase text size")}
          aria-pressed={prefs.fontStep > 0}
          className={`${btnBase} ${
            prefs.fontStep > 0
              ? "bg-white text-ink font-semibold"
              : "text-white hover:bg-white/15"
          }`}
        >
          A+
        </button>
        <button
          type="button"
          onClick={resetFont}
          aria-label={t("a11y.reset_font", "Reset text size")}
          title={t("a11y.reset_font", "Reset text size")}
          aria-pressed={prefs.fontStep === 0}
          className={`${btnBase} ${
            prefs.fontStep === 0
              ? "bg-white text-ink font-semibold"
              : "text-white hover:bg-white/15"
          }`}
        >
          A
        </button>
        <button
          type="button"
          onClick={decreaseFont}
          disabled={prefs.fontStep <= MIN_STEP}
          aria-label={t("a11y.decrease_font", "Decrease text size")}
          title={t("a11y.decrease_font", "Decrease text size")}
          aria-pressed={prefs.fontStep < 0}
          className={`${btnBase} ${
            prefs.fontStep < 0
              ? "bg-white text-ink font-semibold"
              : "text-white hover:bg-white/15"
          }`}
        >
          A−
        </button>
      </div>

      <span className="h-3.5 w-px bg-white/25 mx-1" aria-hidden="true" />

      <button
        type="button"
        onClick={toggleContrast}
        aria-pressed={prefs.highContrast}
        aria-label={t("a11y.high_contrast_toggle", "Toggle high contrast mode")}
        title={t("a11y.high_contrast_toggle", "Toggle high contrast mode")}
        className={`${btnBase} gap-1.5 border ${
          prefs.highContrast
            ? "bg-amber-300 text-ink border-white font-semibold"
            : "bg-transparent text-white border-white/40 hover:bg-white/15"
        }`}
      >
        <Contrast className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>{t("a11y.high_contrast", "High contrast")}</span>
      </button>
    </>
  );

  return (
    <div
      role="region"
      aria-label={t("a11y.toolbar_label", "Accessibility controls")}
      className="bg-ink text-white border-b border-white/15 text-xs relative z-40"
    >
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-1 flex items-center justify-between gap-2 min-h-[32px]">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only sm:not-sr-only inline-flex items-center text-xs text-white/90 hover:text-white underline-offset-2 hover:underline focus:bg-accent focus:text-white focus:px-2 focus:py-0.5 focus:rounded-sm focus-visible:outline-2 focus-visible:outline-amber-300"
        >
          {t("a11y.skip_to_content", "Skip to main content")}
        </a>

        {/* Desktop & Tablet inline controls */}
        <div className="hidden sm:flex items-center gap-1.5 ms-auto">
          {controls}
        </div>

        {/* Mobile compact popover trigger */}
        <div className="sm:hidden relative ms-auto" ref={popoverRef}>
          <button
            type="button"
            onClick={() => setMobileOpen((prev) => !prev)}
            aria-expanded={mobileOpen}
            aria-label={t("a11y.menu_label", "Accessibility")}
            className="inline-flex items-center gap-1.5 rounded-sm border border-white/30 px-2 py-0.5 text-xs font-medium text-white hover:bg-white/15 focus-visible:outline-2 focus-visible:outline-amber-300"
          >
            <SlidersHorizontal className="h-3 w-3" aria-hidden="true" />
            <span>{t("a11y.menu_label", "Accessibility")}</span>
          </button>

          {mobileOpen && (
            <div className="absolute end-0 mt-1.5 w-max max-w-[calc(100vw-2rem)] rounded-sm bg-ink border border-white/25 p-2 shadow-lg z-50 flex flex-wrap items-center gap-1.5">
              {controls}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
