import { useNavigate } from "react-router-dom";
import {
  Layers,
  ArrowRight,
} from "lucide-react";
import { StudentSvg, BookSvg, CropSvg, SeniorSvg, PwdSvg } from "./icons/BrandIcons";
import { useLanguage } from "../i18n/LanguageContext";
import { countSchemesByCitizenType, countSchemesByLens } from "../utils/schemeInsights";

const CATEGORIES = [
  {
    id: "college-student",
    titleKey: "home.cat.college_student",
    descKey: "home.cat.college_student_desc",
    title: "College Student",
    description: "Higher education, scholarships & course assistance",
    image: "/College Students.webp",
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
    image: "/School Student Image_1.webp",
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
    image: "/Farmers.webp",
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
    image: "/pensioners.webp",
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
    image: "/Divyang_new.webp",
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
    image: "/others images.webp",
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
              className="group relative overflow-hidden rounded-xl border border-line shadow-[0_1px_3px_rgba(15,30,54,0.08)] bg-ink text-white cursor-pointer transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent aspect-[16/10] flex flex-col justify-end p-5"
            >
              {/* Background Image with lazy loading */}
              <img
                src={cat.image}
                alt={catTitle}
                loading="lazy"
                className="absolute inset-0 h-full w-full object-cover object-center group-hover:scale-105 transition-transform duration-300 ease-out"
              />

              {/* Bottom gradient overlay for text readability while keeping illustrations bright */}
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
