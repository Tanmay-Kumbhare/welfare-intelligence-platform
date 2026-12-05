import { Globe } from "lucide-react";
import { useLanguage } from "../../i18n/LanguageContext";

export default function LanguageSelector({ variant = "citizen", className = "" }) {
  const { language, supportedLanguages, setLanguage, t, translating } = useLanguage();

  const isAdmin = variant === "admin";

  return (
    <div
      className={`inline-flex items-center gap-1.5 notranslate ${className}`}
      translate="no"
    >
      <Globe
        className={`h-4 w-4 shrink-0 ${
          isAdmin ? "text-white/80" : "text-ink-soft"
        }`}
        aria-hidden="true"
      />
      <label htmlFor={`language-selector-${variant}`} className="sr-only">
        {t("lang.label")}
      </label>
      <select
        id={`language-selector-${variant}`}
        aria-label={t("lang.select_aria")}
        value={language}
        onChange={(event) => setLanguage(event.target.value)}
        className={`font-sans text-xs sm:text-sm rounded-sm border px-2 py-1.5 cursor-pointer transition-colors focus-visible:outline-2 focus-visible:outline-accent ${
          isAdmin
            ? "bg-ink text-white border-white/25 hover:border-white/50"
            : "bg-paper-raised text-ink border-line hover:border-accent"
        }`}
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
        <span
          role="status"
          className={`text-[11px] ${isAdmin ? "text-white/70" : "text-ink-soft"}`}
        >
          {t("lang.translating")}
        </span>
      )}
    </div>
  );
}
