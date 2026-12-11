import { useNavigate } from "react-router-dom";
import {
  Layers,
  ArrowRight,
} from "lucide-react";
import { StudentSvg, BookSvg, CropSvg, SeniorSvg, PwdSvg } from "./icons/BrandIcons";
import { useLanguage } from "../i18n/LanguageContext";
import { countSchemesByCitizenType, countSchemesByLens } from "../utils/schemeInsights";
import { getIllustration } from "../utils/schemeArtwork";

const CATEGORIES = [
  {
    id: "college-student",
    titleKey: "home.cat.college_student",
    descKey: "home.cat.college_student_desc",
    title: "College Student",
    description: "Higher education, scholarships & course assistance",
    image: getIllustration("education_students_group_lineup.png"),
    imageScale: "scale-[0.72]",
    background: "linear-gradient(145deg, #48c1df 0%, #1697bb 54%, #08749b 100%)",
    icon: StudentSvg,
    targetUrl: "/explore?discovery=STUDENT",
    filterKind: "persona",
    filterValue: "STUDENT",
  },
  {
    id: "school-student",
    titleKey: "home.cat.school_student",
    descKey: "home.cat.school_student_desc",
    title: "School Student",
    description: "School education, stipends & student welfare",
    image: getIllustration("education_school_students_walking.png"),
    imageScale: "scale-[0.78]",
    background: "linear-gradient(160deg, #edf4f8 0%, #d6e0e8 54%, #a7b8c8 100%)",
    icon: BookSvg,
    targetUrl: "/explore?discovery=STUDENT",
    filterKind: "persona",
    filterValue: "STUDENT",
  },
  {
    id: "farmer",
    titleKey: "home.cat.farmer",
    descKey: "home.cat.farmer_desc",
    title: "Farmer",
    description: "Agriculture, crop insurance & landholding support",
    image: getIllustration("agriculture_farmer_sickle_harvest.png"),
    imageScale: "scale-[0.72]",
    background: "linear-gradient(155deg, #1d5635 0%, #174b39 58%, #0d3c3b 100%)",
    icon: CropSvg,
    targetUrl: "/explore?discovery=FARMER",
    filterKind: "persona",
    filterValue: "FARMER",
  },
  {
    id: "pensioner",
    titleKey: "home.cat.pensioner",
    descKey: "home.cat.pensioner_desc",
    title: "Senior Citizen / Pensioner",
    description: "Old age pension, financial security & assistance",
    image: getIllustration("senior_citizens_active_group_walking.png"),
    imageScale: "scale-[0.78]",
    background: "linear-gradient(160deg, #f2f0e9 0%, #dedfdc 52%, #b8c2c8 100%)",
    icon: SeniorSvg,
    targetUrl: "/explore?discovery=SENIOR",
    filterKind: "persona",
    filterValue: "SENIOR",
  },
  {
    id: "divyang",
    titleKey: "home.cat.divyang",
    descKey: "home.cat.divyang_desc",
    title: "Divyang / PwD",
    description: "Disability assistance, aid & inclusive welfare",
    image: getIllustration("disabilities_diverse_people_lineup.png"),
    imageScale: "scale-[0.72]",
    background: "linear-gradient(160deg, #eaf1f7 0%, #d2dce7 56%, #9cabbc 100%)",
    icon: PwdSvg,
    targetUrl: "/explore?discovery=disability_status",
    filterKind: "lens",
    filterValue: "disability_status",
  },
  {
    id: "other",
    titleKey: "home.cat.other",
    descKey: "home.cat.other_desc",
    title: "Other Citizen Schemes",
    description: "General welfare, employment, health & family support",
    image: getIllustration("civic_finance_housing_icons_banner.png"),
    imageScale: "scale-[0.78]",
    background: "linear-gradient(160deg, #f6f6f3 0%, #e4e8e9 55%, #bcc9d3 100%)",
    icon: Layers,
    targetUrl: "/explore?discovery=GENERAL",
    filterKind: "persona",
    filterValue: "GENERAL",
  },
];

export default function CategoryCardSection({ schemes, schemesWithRules }) {
  const { t } = useLanguage();
  const navigate = useNavigate();

  const getSchemeCount = (cat) => {
    if (!schemesWithRules || schemesWithRules.length === 0) {
      if (schemes && schemes.length > 0) {
        if (cat.filterKind === "persona") {
          const direct = schemes.filter(
            (s) => s.target_persona === cat.filterValue || s.scheme_category === cat.filterValue
          ).length;
          return direct > 0 ? direct : null;
        }
      }
      return null;
    }

    if (cat.filterKind === "persona") {
      const count = countSchemesByCitizenType(schemesWithRules, cat.filterValue);
      return count > 0 ? count : null;
    }
    if (cat.filterKind === "lens") {
      const count = countSchemesByLens(schemesWithRules, cat.filterValue);
      return count > 0 ? count : null;
    }
    return null;
  };

  return (
    <section className="mb-12">
      <div className="flex items-baseline justify-between gap-4 mb-4 flex-wrap">
        <div>
          <h2 className="text-2xl font-semibold text-ink tracking-tight mb-1">
            {t("home.cat_title")}
          </h2>
          <p className="text-sm text-ink-soft max-w-[65ch]">
            {t("home.cat_subtitle")}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {CATEGORIES.map((cat) => {
          const Icon = cat.icon;
          const count = getSchemeCount(cat);
          const catTitle = t(cat.titleKey, cat.title);
          const catDesc = t(cat.descKey, cat.description);

          return (
            <div
              key={cat.id}
              role="button"
              tabIndex={0}
              onClick={() => navigate(cat.targetUrl)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  navigate(cat.targetUrl);
                }
              }}
              style={{ background: cat.background }}
              className="group relative overflow-hidden rounded-xl border border-line shadow-[0_1px_3px_rgba(15,30,54,0.08)] text-white cursor-pointer transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent aspect-[16/10] flex flex-col justify-end p-5"
            >
              {/* Full-card artwork, positioned per illustration, with the reference navy fade. */}
              <img
                src={cat.image}
                alt=""
                aria-hidden="true"
                loading="lazy"
                className={`absolute inset-0 h-full w-full object-contain object-center transition-transform duration-300 ease-out ${cat.imageScale}`}
              />
              <div
                className="absolute inset-0 bg-gradient-to-t from-[#0B2C52]/95 via-[#0B2C52]/45 via-45% to-transparent"
                aria-hidden="true"
              />

              {/* Content overlay */}
              <div className="relative z-10">
                <div className="flex items-center justify-between gap-2 mb-2">
                  <div className="inline-flex items-center justify-center h-9 w-9 rounded-full bg-white/95 text-[#0B2C52] shadow-sm border border-white/60">
                    <Icon className="h-5 w-5" />
                  </div>
                  {count !== null && (
                    <span className="text-xs font-mono font-medium px-2 py-0.5 rounded bg-black/50 text-amber-200 border border-amber-400/30 backdrop-blur-sm">
                      {t("home.cat_schemes_count", { count: String(count).padStart(2, "0") })}
                    </span>
                  )}
                </div>

                <h3 className="text-lg font-semibold text-white mb-1 group-hover:text-amber-200 transition-colors flex items-center justify-between">
                  <span>{catTitle}</span>
                  <ArrowRight className="h-4 w-4 opacity-0 -translate-x-1 group-hover:opacity-100 group-hover:translate-x-0 transition-all text-amber-300" />
                </h3>

                <p className="text-xs text-slate-200 line-clamp-2 leading-relaxed opacity-90 mb-0">
                  {catDesc}
                </p>
              </div>
            </div>
          );
        })}
        </div>
    </section>
  );
}
