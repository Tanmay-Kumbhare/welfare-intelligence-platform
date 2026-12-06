import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ChevronLeft, ChevronRight, Megaphone, Pause, Play } from "lucide-react";
import { getActiveAnnouncements } from "../../data/announcements";
import { useLanguage } from "../../i18n/LanguageContext";

const ROTATION_INTERVAL_MS = 6500;

function prefersReducedMotion() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export default function LatestUpdatesBar({ items }) {
  const { t } = useLanguage();
  const announcements = getActiveAnnouncements(items);
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(prefersReducedMotion);
  const [manualLive, setManualLive] = useState(false);

  const count = announcements.length;
  const safeIndex = count > 0 ? index % count : 0;

  useEffect(() => {
    if (count <= 1 || paused || prefersReducedMotion()) return undefined;
    const timer = window.setInterval(() => {
      setManualLive(false);
      setIndex((prev) => (prev + 1) % count);
    }, ROTATION_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [count, paused]);

  if (count === 0) {
    return null;
  }

  const current = announcements[safeIndex];
  const message = current.textKey ? t(current.textKey, current.text) : current.text;
  const linkLabel = current.linkLabelKey
    ? t(current.linkLabelKey, current.linkLabel)
    : current.linkLabel;

  const handlePrev = () => {
    setManualLive(true);
    setIndex((prev) => (prev - 1 + count) % count);
  };

  const handleNext = () => {
    setManualLive(true);
    setIndex((prev) => (prev + 1) % count);
  };

  const controlBtnClass =
    "inline-flex items-center justify-center h-6 w-6 rounded-md text-white opacity-75 hover:opacity-100 hover:bg-white/15 transition-all focus-visible:outline-2 focus-visible:outline-amber-300";

  return (
    <section
      aria-label={t("updates.region_label", "Latest updates and announcements")}
      className="bg-ink text-white border-b border-ink/80"
    >
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 flex items-center gap-2 sm:gap-3 min-h-[34px]">
        {/* Amber Latest Updates pill badge */}
        <div className="inline-flex items-center gap-1.5 bg-accent text-white text-xs font-semibold px-2.5 sm:px-3 py-1 rounded-e-full shrink-0 -ms-4 sm:-ms-6 lg:-ms-8 ps-4 sm:ps-6 lg:ps-8">
          <Megaphone className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="whitespace-nowrap">{t("updates.label", "Latest Updates")}</span>
        </div>

        {/* Announcement message */}
        <div
          className="flex-1 min-w-0 py-1.5 flex items-center gap-2 text-xs sm:text-[13px] text-white/95"
          aria-live={manualLive ? "polite" : "off"}
        >
          <span className="truncate">{message}</span>
          {current.to && linkLabel && (
            <Link
              to={current.to}
              className="shrink-0 font-semibold text-amber-300 hover:text-amber-200 underline underline-offset-2 whitespace-nowrap"
            >
              {linkLabel}
            </Link>
          )}
          {!current.to && current.href && linkLabel && (
            <a
              href={current.href}
              target="_blank"
              rel="noreferrer"
              className="shrink-0 font-semibold text-amber-300 hover:text-amber-200 underline underline-offset-2 whitespace-nowrap"
            >
              {linkLabel}
            </a>
          )}
        </div>

        {/* Rotation controls */}
        {count > 1 && (
          <div className="flex items-center gap-0.5 shrink-0">
            <span className="hidden md:inline text-[11px] text-white/75 tabular-nums me-1">
              {safeIndex + 1}/{count}
            </span>
            <button
              type="button"
              onClick={handlePrev}
              aria-label={t("updates.prev", "Previous update")}
              title={t("updates.prev", "Previous update")}
              className={controlBtnClass}
            >
              <ChevronLeft className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => setPaused((p) => !p)}
              aria-pressed={paused}
              aria-label={
                paused
                  ? t("updates.resume", "Resume updates")
                  : t("updates.pause", "Pause updates")
              }
              title={
                paused
                  ? t("updates.resume", "Resume updates")
                  : t("updates.pause", "Pause updates")
              }
              className={controlBtnClass}
            >
              {paused ? (
                <Play className="h-3 w-3" aria-hidden="true" />
              ) : (
                <Pause className="h-3 w-3" aria-hidden="true" />
              )}
            </button>
            <button
              type="button"
              onClick={handleNext}
              aria-label={t("updates.next", "Next update")}
              title={t("updates.next", "Next update")}
              className={controlBtnClass}
            >
              <ChevronRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
