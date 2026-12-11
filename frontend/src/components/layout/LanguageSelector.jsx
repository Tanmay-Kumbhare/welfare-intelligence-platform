import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Globe } from "lucide-react";
import { useLanguage } from "../../i18n/LanguageContext";

export default function LanguageSelector({ variant = "citizen", className = "" }) {
  const {
    language,
    languageMeta,
    supportedLanguages,
    setLanguage,
    t,
    translating,
  } = useLanguage();
  const [open, setOpen] = useState(false);
  const rootRef = useRef(null);

  const changeLanguage = (nextLanguage) => {
    if (nextLanguage === language) return;
    setLanguage(nextLanguage);
    // Language is persisted before reloading, so the app and browser speech
    // features initialize from one consistent locale after navigation.
    window.location.reload();
  };

  const isAdmin = variant === "admin";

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

  if (isAdmin) {
    return (
      <div
        className={`inline-flex items-center gap-1.5 notranslate ${className}`}
        translate="no"
      >
        <Globe className="h-4 w-4 shrink-0 text-[#9a5512]" aria-hidden="true" />
        <label htmlFor={`language-selector-${variant}`} className="sr-only">
          {t("lang.label")}
        </label>
        <select
          id={`language-selector-${variant}`}
          aria-label={t("lang.select_aria")}
          value={language}
          onChange={(event) => changeLanguage(event.target.value)}
          className="font-sans text-xs sm:text-sm rounded-md border px-2.5 py-1.5 cursor-pointer transition-colors bg-[#fffefa] text-[#0f1e36] border-[#e5e0d5] hover:border-[#b4691e] focus-visible:outline-2 focus-visible:outline-[#b4691e]"
        >
          {supportedLanguages.map((lang) => (
            <option
              key={lang.code}
              value={lang.code}
              lang={lang.code}
              dir={lang.dir}
              className="text-ink bg-white"
            >
              {lang.nativeName}
              {lang.code !== "en" ? ` (${lang.name})` : ""}
            </option>
          ))}
        </select>
        {translating && (
          <span role="status" className="text-[11px] text-[#475569]">
            {t("lang.translating")}
          </span>
        )}
      </div>
    );
  }

  return (
    <div
      ref={rootRef}
      className={`relative inline-flex items-center gap-1.5 notranslate ${className}`}
      translate="no"
    >
      {/* Accessible native select kept synchronized for assistive tech & automated tests */}
      <label htmlFor={`language-selector-${variant}`} className="sr-only">
        {t("lang.label")}
      </label>
      <select
        id={`language-selector-${variant}`}
        aria-label={t("lang.select_aria")}
        value={language}
        onChange={(event) => changeLanguage(event.target.value)}
        className="sr-only"
      >
        {supportedLanguages.map((lang) => (
          <option key={lang.code} value={lang.code} lang={lang.code} dir={lang.dir}>
            {lang.nativeName}
            {lang.code !== "en" ? ` (${lang.name})` : ""}
          </option>
        ))}
      </select>

      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={`${t("lang.label")}: ${languageMeta.nativeName}`}
        className="inline-flex items-center gap-1.5 rounded-sm border border-line bg-paper-raised px-2.5 py-1.5 text-xs sm:text-sm font-medium text-ink hover:border-accent transition-colors whitespace-nowrap"
      >
        <Globe className="h-4 w-4 text-accent-ink shrink-0" aria-hidden="true" />
        <span>{languageMeta.nativeName}</span>
        <ChevronDown
          className={`h-3.5 w-3.5 text-ink-soft transition-transform ${open ? "rotate-180" : ""}`}
          aria-hidden="true"
        />
      </button>

      {translating && (
        <span role="status" className="text-[11px] text-ink-soft whitespace-nowrap">
          {t("lang.translating")}
        </span>
      )}

      {open && (
        <div
          role="listbox"
          aria-label={t("lang.select_aria")}
          className="fixed inset-x-3 top-16 sm:absolute sm:inset-x-auto sm:end-0 sm:top-full sm:mt-2 sm:w-[420px] rounded-md border border-line bg-paper-raised p-3 shadow-lg z-40"
        >
          <div className="flex items-center justify-between border-b border-line pb-2 mb-2.5">
            <span className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
              {t("lang.label")}
            </span>
            <span className="text-[11px] text-ink-soft">{supportedLanguages.length} languages</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 max-h-[60vh] overflow-y-auto">
            {supportedLanguages.map((lang) => {
              const selected = lang.code === language;
              return (
                <button
                  key={lang.code}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  lang={lang.code}
                  dir={lang.dir}
                  onClick={() => {
                    changeLanguage(lang.code);
                    setOpen(false);
                  }}
                  className={`flex items-center justify-between gap-2 rounded-sm border px-2.5 py-2 text-start transition-colors ${
                    selected
                      ? "border-accent bg-accent-tint text-accent-ink font-semibold"
                      : "border-line bg-surface-soft text-ink hover:border-accent/60 hover:bg-accent-tint/40"
                  }`}
                >
                  <span className="min-w-0">
                    <span className="block text-sm leading-tight truncate">
                      {lang.nativeName}
                    </span>
                    <span className="block text-[11px] text-ink-soft truncate">
                      {lang.name}
                    </span>
                  </span>
                  {selected && (
                    <Check className="h-3.5 w-3.5 shrink-0 text-accent-ink" aria-hidden="true" />
                  )}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
