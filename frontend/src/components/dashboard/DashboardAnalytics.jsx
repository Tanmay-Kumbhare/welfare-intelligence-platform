import { useMemo, useState } from "react";
import { BarChart3, PieChart } from "lucide-react";
import Card from "../ui/Card";
import Button from "../ui/Button";
import { useLanguage } from "../../i18n/LanguageContext";
import { categoryLabel } from "../../utils/ruleFormat";

function buildAnalyticsData(recommendations) {
  if (!recommendations) {
    return {
      total: 0,
      eligibleCount: 0,
      insufficientCount: 0,
      ineligibleCount: 0,
      categories: [],
    };
  }

  const rawEligible = recommendations.eligible_schemes || [];
  const rawInfoNeeded = recommendations.information_needed_schemes || [];
  const rawIneligible = recommendations.ineligible_schemes || [];

  const seenIds = new Set();
  const items = [];
  for (const item of [...rawEligible, ...rawInfoNeeded, ...rawIneligible]) {
    const id = item?.scheme?.scheme_id;
    if (id && !seenIds.has(id)) {
      seenIds.add(id);
      items.push(item);
    }
  }

  let eligibleCount = 0;
  let insufficientCount = 0;
  let ineligibleCount = 0;
  const catMap = new Map();

  for (const item of items) {
    const status = (
      item.eligibility_status ||
      (item.eligibility_result ? "ELIGIBLE" : "NOT_ELIGIBLE")
    ).toUpperCase();
    const cat = item.scheme?.scheme_category || "OTHER";
    if (!catMap.has(cat)) {
      catMap.set(cat, {
        category: cat,
        eligible: 0,
        insufficient: 0,
        ineligible: 0,
        total: 0,
      });
    }
    const bucket = catMap.get(cat);
    bucket.total += 1;

    if (status === "ELIGIBLE") {
      eligibleCount += 1;
      bucket.eligible += 1;
    } else if (status === "INSUFFICIENT_INFORMATION") {
      insufficientCount += 1;
      bucket.insufficient += 1;
    } else {
      ineligibleCount += 1;
      bucket.ineligible += 1;
    }
  }

  if (items.length === 0) {
    eligibleCount = recommendations.eligible_count ?? 0;
    insufficientCount = recommendations.information_needed_count ?? 0;
    ineligibleCount = recommendations.ineligible_count ?? 0;
  }

  const total = eligibleCount + insufficientCount + ineligibleCount;
  const categories = Array.from(catMap.values()).sort(
    (a, b) => b.total - a.total || a.category.localeCompare(b.category)
  );

  return {
    total,
    eligibleCount,
    insufficientCount,
    ineligibleCount,
    categories,
  };
}

export default function DashboardAnalytics({ recommendations, citizenId }) {
  const { t } = useLanguage();
  const [activeSlice, setActiveSlice] = useState(null);
  const [activeCategory, setActiveCategory] = useState(null);

  const analytics = useMemo(
    () => buildAnalyticsData(recommendations),
    [recommendations]
  );

  const hasData = analytics.total > 0;

  if (!hasData) {
    return (
      <Card className="mb-6">
        <div className="flex items-center gap-3 mb-2">
          <PieChart className="h-5 w-5 text-accent-ink" aria-hidden="true" />
          <h2 className="text-xl font-medium m-0">
            {t("dash.analytics_title", "Eligibility Analytics")}
          </h2>
        </div>
        <p className="text-sm text-ink-soft mb-4">
          {t(
            "dash.analytics_empty",
            "Complete an eligibility check to see your scheme breakdown and category insights."
          )}
        </p>
        <Button to="/check-eligibility" variant="primary" size="sm">
          {t("nav.check_eligibility", "Check Eligibility")}
        </Button>
      </Card>
    );
  }

  const slices = [
    {
      key: "eligible",
      label: t("dash.chart_eligible", "Eligible"),
      count: analytics.eligibleCount,
      pct: Math.round((analytics.eligibleCount / analytics.total) * 100),
      color: "#16A34A",
      dotClass: "bg-[#16A34A]",
      textClass: "text-[#166534]",
    },
    {
      key: "insufficient",
      label: t("dash.chart_insufficient", "Insufficient Information"),
      count: analytics.insufficientCount,
      pct: Math.round((analytics.insufficientCount / analytics.total) * 100),
      color: "#D97706",
      dotClass: "bg-[#D97706]",
      textClass: "text-[#9A5512]",
    },
    {
      key: "ineligible",
      label: t("dash.chart_ineligible", "Not Eligible"),
      count: analytics.ineligibleCount,
      pct: Math.round((analytics.ineligibleCount / analytics.total) * 100),
      color: "#CBD5E1",
      dotClass: "bg-[#CBD5E1]",
      textClass: "text-ink-soft",
    },
  ];

  // SVG Donut geometry
  const radius = 64;
  const circumference = 2 * Math.PI * radius;
  let cumulativeOffset = 0;
  const donutSegments = slices
    .filter((s) => s.count > 0)
    .map((slice) => {
      const length = (slice.count / analytics.total) * circumference;
      const dashOffset = -cumulativeOffset;
      cumulativeOffset += length;
      return { ...slice, length, dashOffset };
    });

  const hoveredSlice = slices.find((s) => s.key === activeSlice) || null;
  const maxCategoryTotal = analytics.categories.reduce(
    (max, c) => Math.max(max, c.total),
    1
  );

  return (
    <section
      aria-label={t("dash.analytics_title", "Eligibility Analytics")}
      className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-6"
    >
      {/* Donut Chart Card */}
      <Card className="flex flex-col">
        <div className="flex items-center justify-between gap-2 mb-4">
          <div className="flex items-center gap-2.5">
            <PieChart className="h-5 w-5 text-accent-ink" aria-hidden="true" />
            <h2 className="text-xl font-medium m-0">
              {t("dash.analytics_status_title", "Eligibility Breakdown")}
            </h2>
          </div>
          <span className="text-xs font-mono text-ink-soft">
            {t("dash.analytics_total", "{count} evaluated", {
              count: analytics.total,
            })}
          </span>
        </div>

        <div className="flex flex-col sm:flex-row items-center gap-6 flex-1">
          {/* Interactive SVG Donut */}
          <div className="relative shrink-0 w-[172px] h-[172px] flex items-center justify-center">
            <svg
              viewBox="0 0 180 180"
              className="w-full h-full -rotate-90"
              role="img"
              aria-label={t("dash.analytics_status_title", "Eligibility Breakdown")}
            >
              <circle
                cx="90"
                cy="90"
                r={radius}
                fill="none"
                stroke="var(--color-line)"
                strokeWidth="22"
                opacity="0.35"
              />
              {donutSegments.map((seg) => {
                const isSelected = activeSlice === seg.key;
                return (
                  <circle
                    key={seg.key}
                    cx="90"
                    cy="90"
                    r={radius}
                    fill="none"
                    stroke={seg.color}
                    strokeWidth={isSelected ? "26" : "22"}
                    strokeDasharray={`${seg.length} ${circumference - seg.length}`}
                    strokeDashoffset={seg.dashOffset}
                    tabIndex={0}
                    role="button"
                    aria-label={`${seg.label}: ${seg.count} (${seg.pct}%)`}
                    onMouseEnter={() => setActiveSlice(seg.key)}
                    onMouseLeave={() => setActiveSlice(null)}
                    onFocus={() => setActiveSlice(seg.key)}
                    onBlur={() => setActiveSlice(null)}
                    className="cursor-pointer transition-all duration-150 focus:outline-none"
                  />
                );
              })}
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center text-center pointer-events-none px-4">
              <span className="text-base font-semibold text-ink tabular-nums leading-snug">
                {hoveredSlice
                  ? `${hoveredSlice.pct}%`
                  : `${analytics.total} ${t("dash.analytics_schemes_label", "Schemes")}`}
              </span>
              {hoveredSlice && (
                <span className="text-[11px] text-ink-soft leading-tight mt-0.5 line-clamp-2">
                  {hoveredSlice.label}
                </span>
              )}
            </div>
          </div>

          {/* Legend & Interactive Tooltip Summary */}
          <div className="flex-1 w-full min-w-0 space-y-2.5">
            {slices.map((slice) => {
              const isSelected = activeSlice === slice.key;
              return (
                <button
                  key={slice.key}
                  type="button"
                  onMouseEnter={() => setActiveSlice(slice.key)}
                  onMouseLeave={() => setActiveSlice(null)}
                  onFocus={() => setActiveSlice(slice.key)}
                  onBlur={() => setActiveSlice(null)}
                  className={`w-full flex items-center justify-between gap-2 px-3 py-2 rounded-sm border text-start transition-colors ${
                    isSelected
                      ? "bg-surface-soft border-accent"
                      : "bg-paper-raised border-line/70 hover:border-line"
                  }`}
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <span
                      className={`h-2.5 w-2.5 rounded-full shrink-0 ${slice.dotClass}`}
                      aria-hidden="true"
                    />
                    <span className="text-sm text-ink truncate">{slice.label}</span>
                  </span>
                  <span className={`text-sm font-mono font-semibold shrink-0 tabular-nums ${slice.textClass}`}>
                    {slice.count} ({slice.pct}%)
                  </span>
                </button>
              );
            })}
            {citizenId && (
              <div className="pt-1 text-end">
                <Button to={`/results/${citizenId}`} variant="ghost" size="sm">
                  {t("dash.view_all_results", "View all results")}
                </Button>
              </div>
            )}
          </div>
        </div>
      </Card>

      {/* Category Horizontal Bar Chart Card */}
      <Card className="flex flex-col">
        <div className="flex items-center justify-between gap-2 mb-4">
          <div className="flex items-center gap-2.5">
            <BarChart3 className="h-5 w-5 text-accent-ink" aria-hidden="true" />
            <h2 className="text-xl font-medium m-0">
              {t("dash.analytics_category_title", "Schemes by Category")}
            </h2>
          </div>
          {activeCategory && (
            <span className="text-xs text-ink-soft font-mono">
              {activeCategory.eligible}/{activeCategory.total}{" "}
              {t("dash.chart_eligible", "Eligible")}
            </span>
          )}
        </div>

        {analytics.categories.length === 0 ? (
          <p className="text-sm text-ink-soft flex-1">
            {t(
              "dash.analytics_no_categories",
              "Category distribution will appear once individual scheme evaluations are available."
            )}
          </p>
        ) : (
          <div className="space-y-3 flex-1">
            {analytics.categories.map((cat) => {
              const catName = categoryLabel(cat.category, t);
              const rowWidthPct = Math.max(
                12,
                Math.round((cat.total / maxCategoryTotal) * 100)
              );
              const eligPct = (cat.eligible / cat.total) * 100;
              const infoPct = (cat.insufficient / cat.total) * 100;
              const ineligPct = (cat.ineligible / cat.total) * 100;
              const tooltip = `${catName}: ${cat.eligible} ${t("dash.chart_eligible", "Eligible")}, ${cat.insufficient} ${t("dash.chart_insufficient", "Insufficient Information")}, ${cat.ineligible} ${t("dash.chart_ineligible", "Not Eligible")}`;

              return (
                <div
                  key={cat.category}
                  tabIndex={0}
                  title={tooltip}
                  aria-label={tooltip}
                  onMouseEnter={() => setActiveCategory(cat)}
                  onMouseLeave={() => setActiveCategory(null)}
                  onFocus={() => setActiveCategory(cat)}
                  onBlur={() => setActiveCategory(null)}
                  className="group rounded-sm p-1 -m-1 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                >
                  <div className="flex items-center justify-between gap-2 text-xs mb-1">
                    <span className="font-medium text-ink truncate">{catName}</span>
                    <span className="font-mono text-ink-soft shrink-0 tabular-nums">
                      {cat.eligible}/{cat.total}
                    </span>
                  </div>
                  <div className="w-full h-3 bg-surface-soft border border-line/60 rounded-full overflow-hidden">
                    <div
                      className="h-full flex overflow-hidden rounded-full transition-all duration-300"
                      style={{ width: `${rowWidthPct}%` }}
                    >
                      {cat.eligible > 0 && (
                        <div
                          className="h-full bg-[#16A34A]"
                          style={{ width: `${eligPct}%` }}
                        />
                      )}
                      {cat.insufficient > 0 && (
                        <div
                          className="h-full bg-[#D97706]"
                          style={{ width: `${infoPct}%` }}
                        />
                      )}
                      {cat.ineligible > 0 && (
                        <div
                          className="h-full bg-[#CBD5E1]"
                          style={{ width: `${ineligPct}%` }}
                        />
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </section>
  );
}
