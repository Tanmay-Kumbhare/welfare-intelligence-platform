import { useNavigate } from "react-router-dom";
import {
  Users,
  HardHat,
  Venus,
  Trees,
  Home as HomeIcon,
  User,
  ArrowRight,
} from "lucide-react";
import { StudentSvg, CropSvg, SeniorSvg, PwdSvg } from "../icons/BrandIcons";
import { useLanguage } from "../../i18n/LanguageContext";
import { countSchemesByCitizenType, countSchemesByLens } from "../../utils/schemeInsights";

const CITIZEN_TYPES = [
  { kind: "profile", value: "STUDENT", labelKey: "ctype.student", blurbKey: "ctype.student_blurb", label: "Student", icon: StudentSvg, blurb: "Education & course-based schemes" },
  { kind: "profile", value: "FARMER", labelKey: "ctype.farmer", blurbKey: "ctype.farmer_blurb", label: "Farmer", icon: CropSvg, blurb: "Land holding & agriculture schemes" },
  { kind: "profile", value: "SENIOR", labelKey: "ctype.senior", blurbKey: "ctype.senior_blurb", label: "Senior Citizen", icon: SeniorSvg, blurb: "Age & pension-based schemes" },
  { kind: "lens", value: "employment_status", labelKey: "ctype.worker", blurbKey: "ctype.worker_blurb", label: "Worker / Labour", icon: HardHat, blurb: "Schemes that consider employment status" },
  { kind: "lens", value: "gender", labelKey: "ctype.women", blurbKey: "ctype.women_blurb", label: "Women", icon: Venus, blurb: "Schemes that consider gender" },
  { kind: "lens", value: "disability_status", labelKey: "ctype.pwd", blurbKey: "ctype.pwd_blurb", label: "PwD", icon: PwdSvg, blurb: "Schemes that consider disability status" },
  { kind: "lens", value: "social_category", labelKey: "ctype.tribal", blurbKey: "ctype.tribal_blurb", label: "Tribal / Indigenous", icon: Trees, blurb: "Schemes that consider social category" },
  { kind: "lens", value: "area_type", labelKey: "ctype.rural", blurbKey: "ctype.rural_blurb", label: "Rural Household", icon: HomeIcon, blurb: "Schemes that consider area type" },
  { kind: "profile", value: "GENERAL", labelKey: "ctype.general", blurbKey: "ctype.general_blurb", label: "General Citizen", icon: User, blurb: "Income & category-based schemes" },
];

export default function CitizenTypeSelector({ schemesWithRules, lensesOnly = false }) {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const visibleTypes = lensesOnly
    ? CITIZEN_TYPES.filter((type) => type.kind === "lens")
    : CITIZEN_TYPES;

  const handleSelect = (type) => {
    if (type.kind === "profile") {
      navigate(`/check-eligibility?citizenType=${type.value}`);
    } else {
      navigate(`/explore?lens=${type.value}`);
    }
  };

  return (
    <div className={lensesOnly ? "grid grid-cols-2 lg:grid-cols-4 gap-3" : "grid grid-cols-2 sm:grid-cols-3 gap-3"}>
      {visibleTypes.map((type) => {
        const Icon = type.icon;
        const count = schemesWithRules
          ? type.kind === "profile"
            ? countSchemesByCitizenType(schemesWithRules, type.value)
            : countSchemesByLens(schemesWithRules, type.value)
          : null;

        return (
          <button
            key={type.value}
            onClick={() => handleSelect(type)}
            className="text-start bg-paper-raised border border-line rounded-xl p-4 shadow-[0_1px_3px_rgba(15,30,54,0.04)] hover:border-[#B4691E] hover:-translate-y-0.5 hover:shadow-sm transition-all focus-visible:outline-none group flex flex-col"
          >
            <div className="flex items-center justify-between gap-2 mb-2">
              <span className="inline-flex items-center justify-center h-9 w-9 rounded-lg bg-[#0B2C52]/8 text-[#0B2C52] overflow-hidden">
                {type.value === "gender" ? (
                  <img
                    src="/womens-spotlight.webp"
                    alt=""
                    aria-hidden="true"
                    loading="lazy"
                    className="h-9 w-9 object-cover object-top"
                  />
                ) : (
                  <Icon className="h-5 w-5" />
                )}
              </span>
              <ArrowRight
                className="h-4 w-4 text-ink-soft opacity-60 group-hover:opacity-100 group-hover:text-[#B4691E] group-hover:translate-x-0.5 rtl:rotate-180 transition-all"
                aria-hidden="true"
              />
            </div>
            <h3 className="text-sm mb-1">{t(type.labelKey, type.label)}</h3>
            <p className="text-xs text-ink-soft mb-0 leading-snug flex-1">{t(type.blurbKey, type.blurb)}</p>
            {schemesWithRules && (
              <p className="text-xs mt-2 mb-0 font-mono tabular-nums text-ink-soft">
                {count > 0
                  ? t(
                      count === 1 ? "home.rule_matched_singular" : "home.rule_matched_plural",
                      { count }
                    )
                  : t("home.no_matching_rules")}
              </p>
            )}
          </button>
        );
      })}
    </div>
  );
}
