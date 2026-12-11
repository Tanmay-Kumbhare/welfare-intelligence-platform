import { useEffect, useRef, useState } from "react";
import { Accessibility, Check, Contrast, SlidersHorizontal, X, RotateCcw, Volume2 } from "lucide-react";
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
const TOGGLES = [
  ["spacing", "Text spacing"], ["lineHeight", "Line height"],
  ["dyslexia", "Dyslexia friendly"], ["adhd", "Focus mode"],
  ["saturation", "Low saturation"], ["dark", "Dark mode"],
  ["invert", "Invert colors"], ["links", "Highlight links"],
  ["cursor", "Large cursor"], ["pauseMotion", "Pause animations"],
  ["hideImages", "Hide images"],
];
const DEFAULT_PREFS = { fontStep: 0, highContrast: false, toggles: {} };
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
    return DEFAULT_PREFS;
  }
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_PREFS;
    const parsed = JSON.parse(raw);
    const step = Number(parsed?.fontStep);
    const clamped =
      Number.isInteger(step) && step >= MIN_STEP && step <= MAX_STEP ? step : 0;
    return {
      fontStep: clamped,
      highContrast: Boolean(parsed?.highContrast),
      toggles: parsed?.toggles && typeof parsed.toggles === "object" ? parsed.toggles : {},
    };
  } catch {
    return DEFAULT_PREFS;
  }
}

function applyDocumentPreferences(fontStep, highContrast, toggles) {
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
  for (const [name] of TOGGLES) {
    if (toggles[name]) root.setAttribute(`data-a11y-${name}`, "true");
    else root.removeAttribute(`data-a11y-${name}`);
  }
}

export default function AccessibilityToolbar() {
  const { t } = useLanguage();
  const [prefs, setPrefs] = useState(readStoredPreferences);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [readingMode, setReadingMode] = useState(false);
  const [speechNotice, setSpeechNotice] = useState("");
  const popoverRef = useRef(null);

  useEffect(() => {
    applyDocumentPreferences(prefs.fontStep, prefs.highContrast, prefs.toggles);
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      // Ignore storage quota errors in restricted browser contexts.
    }
    if (prefs.fontStep === 0 || typeof window === "undefined") return undefined;
    const onResize = () => applyDocumentPreferences(prefs.fontStep, prefs.highContrast, prefs.toggles);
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

  useEffect(() => {
    const shortcut = (event) => {
      if (event.ctrlKey && event.key === "F2") {
        event.preventDefault(); setExpanded((open) => !open);
      }
    };
    document.addEventListener("keydown", shortcut);
    return () => document.removeEventListener("keydown", shortcut);
  }, []);

  useEffect(() => {
    if (expanded) document.documentElement.setAttribute("data-a11y-panel-open", "true");
    else document.documentElement.removeAttribute("data-a11y-panel-open");
    return () => document.documentElement.removeAttribute("data-a11y-panel-open");
  }, [expanded]);

  useEffect(() => {
    if (!readingMode) return undefined;
    window.dispatchEvent(new CustomEvent("a11y-prepare-voice"));
    const readSelection = () => {
      const selected = window.getSelection()?.toString().trim();
      if (!selected) return;
      setSpeechNotice("Preparing voice…");
      window.dispatchEvent(new CustomEvent("a11y-read-selection", { detail: { text: selected } }));
    };
    const updateStatus = (event) => setSpeechNotice(event.detail?.status || "");
    document.addEventListener("mouseup", readSelection);
    document.addEventListener("keyup", readSelection);
    window.addEventListener("a11y-speech-status", updateStatus);
    return () => {
      document.removeEventListener("mouseup", readSelection);
      document.removeEventListener("keyup", readSelection);
      window.removeEventListener("a11y-speech-status", updateStatus);
      window.dispatchEvent(new CustomEvent("a11y-stop-reading"));
    };
  }, [readingMode]);

  const increaseFont = () =>
    setPrefs((prev) => ({ ...prev, fontStep: Math.min(MAX_STEP, prev.fontStep + 1) }));
  const resetFont = () =>
    setPrefs((prev) => ({ ...prev, fontStep: 0 }));
  const decreaseFont = () =>
    setPrefs((prev) => ({ ...prev, fontStep: Math.max(MIN_STEP, prev.fontStep - 1) }));
  const toggleContrast = () =>
    setPrefs((prev) => ({ ...prev, highContrast: !prev.highContrast }));
  const toggleOption = (key) => setPrefs((prev) => ({
    ...prev, toggles: { ...prev.toggles, [key]: !prev.toggles?.[key] },
  }));
  const resetAll = () => setPrefs(DEFAULT_PREFS);
  const stopReadingMode = () => {
    setReadingMode(false);
    window.dispatchEvent(new CustomEvent("a11y-stop-reading"));
    setSpeechNotice("");
  };

  const btnBase =
    "inline-flex items-center justify-center rounded-sm px-2 py-0.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-amber-300 disabled:opacity-45 disabled:cursor-not-allowed";
  const cardClass = (active) => `min-h-20 rounded-xl border p-3 text-center transition-colors ${active ? "border-2 border-[#B4691E] bg-[#F3EFE6] text-[#7A3E00] shadow-md ring-1 ring-[#E8B77A]" : "border-transparent bg-white text-ink shadow-sm hover:ring-2 hover:ring-accent"}`;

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
      className="bg-[#0F1E36] text-white border-b border-white/15 text-xs relative z-40"
    >
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-1 flex items-center justify-between gap-2 min-h-[32px]">
        <a
          href="#main-content"
          className="hidden lg:inline-flex items-center text-xs text-white/95 hover:text-white underline-offset-2 hover:underline focus:bg-accent focus:text-white focus:px-2 focus:py-0.5 focus:rounded-sm focus-visible:outline-2 focus-visible:outline-white"
        >
          {t("a11y.skip_to_content", "Skip to main content")}
        </a>

        {/* Desktop & Tablet inline controls */}
        <div className="hidden sm:flex items-center gap-1.5 ms-auto">
          {controls}
          <button type="button" onClick={() => setExpanded(true)} className="inline-flex items-center gap-1.5 rounded px-2 py-1 text-xs sm:text-sm font-medium text-white hover:bg-white/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white" aria-label="Open accessibility options" title="Accessibility options (Ctrl+F2)"><Accessibility className="h-4 w-4" aria-hidden="true" /><span>Accessibility</span></button>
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
      {expanded && <div className="fixed inset-0 z-[100] bg-black/40" onMouseDown={(e) => { if (e.target === e.currentTarget) setExpanded(false); }}>
        <section role="dialog" aria-modal="true" aria-labelledby="a11y-title" className="absolute inset-y-0 right-0 flex w-full max-w-[560px] flex-col overflow-y-auto bg-paper text-ink shadow-2xl sm:border-l sm:border-line">
          <div className="sticky top-0 z-10 flex items-center justify-between bg-[#0F1E36] px-5 py-4 text-white"><div><h2 id="a11y-title" className="m-0 text-xl text-white">Accessibility options</h2><span className="text-xs text-white/80">Shortcut: Ctrl+F2</span></div><button type="button" onClick={() => setExpanded(false)} aria-label="Close accessibility options" className="rounded p-2 hover:bg-white/15"><X aria-hidden="true" /></button></div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 p-4 sm:p-5">
            {[[-2, "Smaller text"], [-1, "Default text"], [1, "Bigger text"]].map(([step, label]) => <button key={step} type="button" onClick={() => setPrefs((p) => ({ ...p, fontStep: step }))} aria-pressed={prefs.fontStep === step} className={cardClass(prefs.fontStep === step)}><span className="block text-xl font-semibold">{step < 0 ? "A−" : step > 0 ? "A+" : "A"}</span>{label}</button>)}
            {TOGGLES.map(([key, label]) => { const active = Boolean(prefs.toggles?.[key]); return <button key={key} type="button" onClick={() => toggleOption(key)} aria-pressed={active} className={cardClass(active)}><span aria-hidden="true" className={`mb-1 flex justify-center ${active ? "text-emerald-700" : "text-ink-soft"}`}>{active ? <Check size={22} strokeWidth={3} /> : <span className="text-xl">◉</span>}</span>{label}</button>; })}
            <button type="button" onClick={toggleContrast} aria-pressed={prefs.highContrast} className={cardClass(prefs.highContrast)}>{prefs.highContrast ? <Check className="mx-auto mb-1 text-emerald-700" aria-hidden="true" /> : <Contrast className="mx-auto mb-1" aria-hidden="true" />}High contrast</button>
            <button type="button" aria-pressed={readingMode} onClick={() => { setReadingMode(true); setExpanded(false); }} className={cardClass(readingMode)}>{readingMode ? <Check className="mx-auto mb-1 text-emerald-700" aria-hidden="true" /> : <Volume2 className="mx-auto mb-1" aria-hidden="true" />}Read selected text</button>
          </div>
          <div className="sticky bottom-0 mt-auto bg-white p-4"><button type="button" onClick={resetAll} className="flex w-full items-center justify-center gap-2 rounded-lg bg-accent-tint px-4 py-3 text-accent-ink"><RotateCcw size={18} aria-hidden="true" />Reset all settings</button></div>
        </section>
      </div>}
      {readingMode && <div role="status" aria-live="polite" className="fixed bottom-4 left-4 z-[90] flex items-center gap-3 rounded-lg border border-line bg-paper-raised px-4 py-3 text-sm text-ink shadow-xl">
        <Volume2 size={18} className="shrink-0 text-accent-ink" aria-hidden="true" />
        <span>{speechNotice || "Select text to read aloud"}</span>
        <button type="button" onClick={stopReadingMode} className="rounded bg-accent px-3 py-1.5 font-medium text-white hover:bg-accent-ink">Stop</button>
      </div>}
    </div>
  );
}
