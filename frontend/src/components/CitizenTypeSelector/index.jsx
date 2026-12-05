import { useNavigate } from "react-router-dom";
import {
  GraduationCap,
  Tractor,
  Users,
  HardHat,
  Venus,
  Accessibility,
  Trees,
  Home as HomeIcon,
  User,
} from "lucide-react";
import { useLanguage } from "../../i18n/LanguageContext";
import { countSchemesByCitizenType, countSchemesByLens } from "../../utils/schemeInsights";

const CITIZEN_TYPES = [
  { kind: "profile", value: "STUDENT", labelKey: "ctype.student", blurbKey: "ctype.student_blurb", label: "Student", icon: GraduationCap, blurb: "Education & course-based schemes" },
  { kind: "profile", value: "FARMER", labelKey: "ctype.farmer", blurbKey: "ctype.farmer_blurb", label: "Farmer", icon: Tractor, blurb: "Land holding & agriculture schemes" },
  { kind: "profile", value: "SENIOR", labelKey: "ctype.senior", blurbKey: "ctype.senior_blurb", label: "Senior Citizen", icon: Users, blurb: "Age & pension-based schemes" },
  { kind: "lens", value: "employment_status", labelKey: "ctype.worker", blurbKey: "ctype.worker_blurb", label: "Worker / Labour", icon: HardHat, blurb: "Schemes that consider employment status" },
  { kind: "lens", value: "gender", labelKey: "ctype.women", blurbKey: "ctype.women_blurb", label: "Women", icon: Venus, blurb: "Schemes that consider gender" },
  { kind: "lens", value: "disability_status", labelKey: "ctype.pwd", blurbKey: "ctype.pwd_blurb", label: "PwD", icon: Accessibility, blurb: "Schemes that consider disability status" },
  { kind: "lens", value: "social_category", labelKey: "ctype.tribal", blurbKey: "ctype.tribal_blurb", label: "Tribal / Indigenous", icon: Trees, blurb: "Schemes that consider social category" },
  { kind: "lens", value: "area_type", labelKey: "ctype.rural", blurbKey: "ctype.rural_blurb", label: "Rural Household", icon: HomeIcon, blurb: "Schemes that consider area type" },
  { kind: "profile", value: "GENERAL", labelKey: "ctype.general", blurbKey: "ctype.general_blurb", label: "General Citizen", icon: User, blurb: "Income & category-based schemes" },
];

export default function CitizenTypeSelector({ schemesWithRules }) {
  const { t } = useLanguage();
  const navigate = useNavigate();

  const handleSelect = (type) => {
    if (type.kind === "profile") {
      navigate(`/check-eligibility?citizenType=${type.value}`);
    } else {
      navigate(`/explore?lens=${type.value}`);
    }
  };

  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
      {CITIZEN_TYPES.map((type) => {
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
            className="text-left bg-paper-raised border border-line p-4 hover:border-accent transition-colors focus-visible:outline-none group"
          >
            <Icon className="h-5 w-5 text-accent-ink mb-2" />
            <h3 className="text-sm mb-1">{t(type.labelKey, type.label)}</h3>
            <p className="text-xs text-ink-soft mb-0 leading-snug">{t(type.blurbKey, type.blurb)}</p>
            {schemesWithRules && (
              <p className="text-xs mt-2 mb-0 font-mono text-ink-soft">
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
