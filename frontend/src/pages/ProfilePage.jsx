import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import DocumentAutofillPanel, { fileToBase64 } from "../components/profile/DocumentAutofillPanel";
import {
  applyOcrFieldsToProfileDraft,
  getOcrAutofillDraft,
} from "../utils/ocrAutofillStorage";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import Input from "../components/ui/Input";
import Select from "../components/ui/Select";
import { EmptyState, ErrorState, LoadingState } from "../components/ui/StatusStates";
import { useAuth } from "../context/AuthContext";
import { authService, citizenService, documentService, formService } from "../services/api";
import { clearAuth } from "../services/auth";
import { extractApiErrorMessage } from "../utils/apiError";
import {
  AREA_TYPE_OPTIONS,
  CITIZEN_TYPE_OPTIONS,
  CURRENT_YEAR_OPTIONS,
  DISABILITY_STATUS_OPTIONS,
  DISABILITY_TYPE_OPTIONS,
  EDUCATION_LEVEL_OPTIONS,
  EMPLOYMENT_STATUS_OPTIONS,
  GENDER_OPTIONS,
  HSC_STREAM_OPTIONS,
  INCOME_SOURCE_OPTIONS,
  INDIAN_STATES,
  INDIAN_STATES_DISTRICTS,
  MARITAL_STATUS_OPTIONS,
  PG_DEGREE_OPTIONS,
  POVERTY_CATEGORY_OPTIONS,
  PROFILE_TYPE_OPTIONS,
  RESULT_STATUS_OPTIONS,
  SOCIAL_CATEGORIES,
  SSC_BOARD_OPTIONS,
  UG_DEGREE_OPTIONS,
  WIZARD_STEPS,
} from "../utils/profileData";
import {
  buildFullName,
  calculateAge,
  hasNoErrors,
  splitFullName,
  translateValidationError,
  validateDob,
  validateFirstName,
  validateIncome,
  validateLastName,
  validateMiddleName,
  validateMobile,
  validatePincode,
} from "../utils/profileValidation";
import { useLanguage } from "../i18n/LanguageContext";
import { valueLabel } from "../utils/ruleFormat";

const FORM_CODE = "GENERAL_CITIZEN_PROFILE";

const STEP_TITLE_KEYS = {
  1: "profile.step_basic",
  2: "profile.step_education",
  3: "profile.step_financial",
  4: "profile.step_social",
  5: "profile.step_location",
  6: "profile.step_specifics",
  7: "profile.step_review",
};

function Row({ label, value, notranslate = false }) {
  const { t } = useLanguage();
  return (
    <div className="flex flex-col sm:flex-row sm:justify-between gap-2 sm:gap-4 py-3.5 px-2 -mx-2 rounded-lg hover:bg-[#FAF8F3] transition-colors first:pt-1 last:pb-1">
      <dt className="text-xs font-medium text-ink-soft">{label}</dt>
      <dd className={`text-sm text-ink sm:text-end font-medium ${notranslate ? "notranslate" : ""}`} translate={notranslate ? "no" : undefined}>
        {value === null || value === undefined || value === "" ? (
          <span className="text-ink-soft/60 font-normal italic">{t("common.not_provided", "Not provided")}</span>
        ) : (
          String(value)
        )}
      </dd>
    </div>
  );
}

function Section({ title, onEdit, children }) {
  const { t } = useLanguage();
  return (
    <section>
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-lg font-semibold">{title}</h2>
        {onEdit && (
          <Button size="sm" variant="secondary" onClick={onEdit}>
            {t("common.edit", "Edit")}
          </Button>
        )}
      </div>
      <Card>
        <dl className="divide-y divide-line">{children}</dl>
      </Card>
    </section>
  );
}

// Map the backend's authoritative missing_fields onto wizard steps so a
// returning citizen resumes at the first incomplete step instead of step 1.
const MISSING_FIELD_STEP = {
  "Date of Birth": 1,
  Gender: 1,
  "Profile Type": 1,
  "Education Details": 2,
  "Annual Income": 3,
  "Social Category": 4,
  "State / Location": 5,
};

function resumeStep(missingFields = []) {
  for (const step of [1, 2, 3, 4, 5]) {
    if (missingFields.some((m) => MISSING_FIELD_STEP[m] === step)) return step;
  }
  return 1;
}

// Query config that skips the (~80-query) eligibility fact resync while the
// citizen is mid-wizard; the final submit always runs the full sync.
const SKIP_SYNC_CONFIG = { params: { skip_fact_sync: true } };

function formatEducationLevel(level) {
  const match = EDUCATION_LEVEL_OPTIONS.find((o) => o.value === level);
  return match ? match.label : level;
}

function formatOption(options, value, t) {
  if (!value) return t ? t("common.not_provided", "Not provided") : "Not provided";
  const match = options.find((o) => o.value === value);
  return match ? match.label : value;
}

function formatAnswer(value, t) {
  if (value === null || value === undefined || value === "") return t ? t("common.not_provided", "Not provided") : "Not provided";
  if (typeof value === "boolean") return value ? (t ? t("common.yes", "Yes") : "Yes") : (t ? t("common.no", "No") : "No");
  if (Array.isArray(value)) {
    return value
      .map((item) =>
        typeof item === "object" && item !== null
          ? [item.name, item.relationship].filter(Boolean).join(" · ") || "Item"
          : String(item)
      )
      .join(", ");
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function EducationRecordRows({ record, index, showHeading = false }) {
  const d = record.details || {};
  const degreeLabel = d.degree
    ? d.degree === "OTHER_UG" || d.degree === "OTHER_PG"
      ? d.other_degree || d.degree
      : formatOption([...UG_DEGREE_OPTIONS, ...PG_DEGREE_OPTIONS], d.degree)
    : null;
  const boardLabel = d.board
    ? d.board === "OTHER"
      ? d.other_board || d.board
      : formatOption(SSC_BOARD_OPTIONS, d.board)
    : null;
  const streamOrBranch =
    d.branch ||
    (d.stream
      ? d.stream === "OTHER"
        ? d.other_stream || d.stream
        : formatOption(HSC_STREAM_OPTIONS, d.stream)
      : null);

  return (
    <div className={showHeading && index > 0 ? "pt-4 mt-2 border-t-2 border-line" : ""}>
      {showHeading && (
        <p className="text-xs font-semibold uppercase tracking-wider text-accent-ink mb-2">
          Qualification {index + 1} — {formatEducationLevel(record.level)}
        </p>
      )}
      <div className="divide-y divide-line">
        <Row
          label="Qualification Level"
          value={`${formatEducationLevel(record.level)}${record.is_current ? " (Currently Pursuing)" : ""}`}
        />
        {degreeLabel && <Row label="Degree / Program" value={degreeLabel} />}
        {streamOrBranch && <Row label="Branch / Stream" value={streamOrBranch} />}
        {boardLabel && <Row label="Board" value={boardLabel} />}
        {d.university && <Row label="University" value={d.university} />}
        {d.institute && <Row label="School / College / Institute" value={d.institute} />}
        {d.current_year && (
          <Row label="Current Year" value={formatOption(CURRENT_YEAR_OPTIONS, d.current_year)} />
        )}
        {d.current_semester && <Row label="Current Semester" value={d.current_semester} />}
        {d.cgpa !== null && d.cgpa !== undefined && (
          <Row label="CGPA" value={`${d.cgpa} / ${d.cgpa_scale || 10}`} />
        )}
        {record.percentage !== null && record.percentage !== undefined && (
          <Row label="Percentage" value={`${record.percentage}%`} />
        )}
        {record.passing_year && <Row label="Passing Year" value={record.passing_year} />}
        {d.result_status && (
          <Row label="Result Status" value={formatOption(RESULT_STATUS_OPTIONS, d.result_status)} />
        )}
        {d.seat_number && <Row label="Seat / Roll Number" value={d.seat_number} />}
      </div>
    </div>
  );
}

function LocationRows({ loc, isReview = false }) {
  const emptyVal = isReview ? "Not provided" : null;
  const cur = loc?.current_address || {};
  return (
    <>
      <Row label="Address Line 1" value={loc?.address_line_1 || emptyVal} />
      {loc?.address_line_2 && <Row label="Address Line 2" value={loc.address_line_2} />}
      <Row label="Village / City / Taluka" value={loc?.village_city || emptyVal} />
      <Row label="District" value={loc?.district || emptyVal} />
      <Row label="State" value={loc?.state || emptyVal} />
      <Row label="PIN Code" value={loc?.pincode || emptyVal} />
      <Row label="Area Type" value={formatOption(AREA_TYPE_OPTIONS, loc?.area_type)} />
      {loc?.same_as_permanent !== false ? (
        <Row label="Current Address" value="Same as permanent address" />
      ) : (
        <>
          <Row label="Current Address Line 1" value={cur.address_line_1 || emptyVal} />
          {cur.address_line_2 && <Row label="Current Address Line 2" value={cur.address_line_2} />}
          <Row label="Current Village / City" value={cur.village_city || emptyVal} />
          <Row label="Current District" value={cur.district || emptyVal} />
          <Row label="Current State" value={cur.state || emptyVal} />
          <Row label="Current PIN Code" value={cur.pincode || emptyVal} />
        </>
      )}
    </>
  );
}

function initProfileState(citizen = {}, authenticatedEmail = "") {
  const { firstName, middleName, lastName } = splitFullName(citizen.full_name || "");
  const meta = citizen.demographic?.type_specific_metadata || {};
  const loc = citizen.location || {};
  const curAddr = loc.current_address || {};

  return {
    firstName,
    middleName,
    lastName,
    date_of_birth: citizen.date_of_birth || "",
    gender: citizen.gender || "",
    mobile_number: citizen.mobile_number || "",
    // Authenticated email takes precedence; immutable from citizen profile UI
    email_id: authenticatedEmail || citizen.email_id || "",
    citizen_type: citizen.citizen_type || "GENERAL",
    profile_types: Array.isArray(citizen.profile_types) ? citizen.profile_types : [],
    demographic: {
      education_level: citizen.demographic?.education_level || "",
      occupation: citizen.demographic?.occupation || "",
      other_occupation: meta.other_occupation || "",
      family_size: citizen.demographic?.family_size ?? null,
      marital_status: citizen.demographic?.marital_status || "",
      social_category: citizen.demographic?.social_category || "",
      other_social_category: meta.other_social_category || "",
      disability_status: citizen.demographic?.disability_status || "NONE",
      disability_type: meta.disability_type || "",
      disability_percentage: meta.disability_percentage || null,
      udid_number: meta.udid_number || "",
      student_hostel_status: meta.student_hostel_status || "",
      student_admission_quota: meta.student_admission_quota || "",
      farmer_category: meta.farmer_category || "",
      farmer_irrigation_type: meta.farmer_irrigation_type || "",
      farmer_crop_types: meta.farmer_crop_types || "",
      business_nature: meta.business_nature || "",
      business_msme_registered: meta.business_msme_registered || false,
      employee_sector: meta.employee_sector || "",
      ...(citizen.demographic || {}),
    },
    financial: {
      annual_income: citizen.financial?.annual_income ?? null,
      employment_status: citizen.financial?.employment_status || "",
      income_source: citizen.financial?.income_source || "",
      poverty_category: citizen.financial?.poverty_category || "",
      land_holding_size: citizen.financial?.land_holding_size ?? null,
      is_bpl_card_holder: Boolean(citizen.financial?.is_bpl_card_holder),
      is_income_tax_payer: Boolean(citizen.financial?.is_income_tax_payer),
      ...(citizen.financial || {}),
    },
    location: {
      address_line_1: loc.address_line_1 || "",
      address_line_2: loc.address_line_2 || "",
      state: loc.state || "Maharashtra",
      district: loc.district || "",
      village_city: loc.village_city || "",
      pincode: loc.pincode || "",
      area_type: loc.area_type || "URBAN",
      same_as_permanent: loc.same_as_permanent !== undefined ? loc.same_as_permanent : true,
      current_address: {
        address_line_1: curAddr.address_line_1 || "",
        address_line_2: curAddr.address_line_2 || "",
        state: curAddr.state || "Maharashtra",
        district: curAddr.district || "",
        village_city: curAddr.village_city || "",
        pincode: curAddr.pincode || "",
        area_type: curAddr.area_type || "URBAN",
      },
    },
  };
}

function applyExtractedPrefillToDraft(baseDraft, extProfile, savedCitizen = null) {
  if (!baseDraft || !extProfile || typeof extProfile !== "object") {
    return { nextDraft: baseDraft, filledCount: 0 };
  }
  const isEmpty = (v) => v === null || v === undefined || v === "";
  let filledCount = 0;

  const next = {
    ...baseDraft,
    demographic: { ...(baseDraft.demographic || {}) },
    financial: { ...(baseDraft.financial || {}) },
    location: {
      ...(baseDraft.location || {}),
      current_address: { ...(baseDraft.location?.current_address || {}) },
    },
  };

  if (isEmpty(next.firstName) && isEmpty(next.lastName) && extProfile.full_name) {
    const parts = splitFullName(extProfile.full_name);
    next.firstName = parts.firstName;
    next.middleName = parts.middleName;
    next.lastName = parts.lastName;
    if (parts.firstName) filledCount += 1;
  }
  if (isEmpty(next.date_of_birth) && extProfile.date_of_birth) {
    next.date_of_birth = extProfile.date_of_birth;
    filledCount += 1;
  }
  if (isEmpty(next.gender) && extProfile.gender) {
    next.gender = extProfile.gender;
    filledCount += 1;
  }
  if (next.citizen_type === "GENERAL" && extProfile.citizen_type) {
    next.citizen_type = extProfile.citizen_type;
    if (!next.profile_types?.includes(extProfile.citizen_type)) {
      next.profile_types = [...(next.profile_types || []), extProfile.citizen_type];
    }
    filledCount += 1;
  }

  // Demographic
  if (isEmpty(next.demographic.social_category) && extProfile.social_category) {
    next.demographic.social_category = extProfile.social_category;
    filledCount += 1;
  }
  if (isEmpty(next.demographic.education_level) && extProfile.education_level) {
    next.demographic.education_level = extProfile.education_level;
    filledCount += 1;
  }
  if (isEmpty(next.demographic.family_size) && extProfile.family_size != null) {
    next.demographic.family_size = extProfile.family_size;
    filledCount += 1;
  }
  if (
    (!next.demographic.disability_status || next.demographic.disability_status === "NONE") &&
    extProfile.disability_status
  ) {
    next.demographic.disability_status = extProfile.disability_status;
    filledCount += 1;
  }
  if (isEmpty(next.demographic.disability_type) && extProfile.disability_type) {
    next.demographic.disability_type = extProfile.disability_type;
    filledCount += 1;
  }
  if (isEmpty(next.demographic.disability_percentage) && extProfile.disability_percentage != null) {
    next.demographic.disability_percentage = extProfile.disability_percentage;
    filledCount += 1;
  }
  if (isEmpty(next.demographic.udid_number) && extProfile.udid_number) {
    next.demographic.udid_number = extProfile.udid_number;
    filledCount += 1;
  }

  // Financial
  if (isEmpty(next.financial.annual_income) && extProfile.annual_income != null) {
    next.financial.annual_income = extProfile.annual_income;
    filledCount += 1;
  }
  if (isEmpty(next.financial.poverty_category) && extProfile.poverty_category) {
    next.financial.poverty_category = extProfile.poverty_category;
    filledCount += 1;
  }
  if (!savedCitizen?.financial && extProfile.is_bpl_card_holder !== undefined && !next.financial.is_bpl_card_holder) {
    next.financial.is_bpl_card_holder = Boolean(extProfile.is_bpl_card_holder);
  }
  if (isEmpty(next.financial.land_holding_size) && extProfile.land_holding_size != null) {
    next.financial.land_holding_size = extProfile.land_holding_size;
    filledCount += 1;
  }

  // Location
  if ((!savedCitizen?.location?.state || isEmpty(next.location.state)) && extProfile.state) {
    if (!savedCitizen?.location?.state && extProfile.state !== next.location.state) {
      next.location.state = extProfile.state;
      filledCount += 1;
    } else if (isEmpty(next.location.state)) {
      next.location.state = extProfile.state;
      filledCount += 1;
    }
  }
  for (const locKey of ["district", "village_city", "address_line_1", "pincode"]) {
    if (isEmpty(next.location[locKey]) && extProfile[locKey]) {
      next.location[locKey] = extProfile[locKey];
      filledCount += 1;
    }
  }

  return { nextDraft: next, filledCount };
}

// ---------------------------------------------------------------------------
// Education Record Form Dialog/Card
// ---------------------------------------------------------------------------
function EducationRecordEditor({ initialRecord, onSave, onCancel, saving }) {
  const { t } = useLanguage();
  const [level, setLevel] = useState(initialRecord?.level || "UNDERGRADUATE");
  const [isCurrent, setIsCurrent] = useState(Boolean(initialRecord?.is_current));
  const [passingYear, setPassingYear] = useState(initialRecord?.passing_year ?? "");
  const [percentage, setPercentage] = useState(initialRecord?.percentage ?? "");
  const [details, setDetails] = useState(initialRecord?.details || {});
  const [evaluationType, setEvaluationType] = useState(
    initialRecord?.details?.evaluation_type || (initialRecord?.details?.cgpa ? "CGPA" : "PERCENTAGE")
  );
  const [error, setError] = useState("");

  const updateDetail = (key, val) => setDetails((prev) => ({ ...prev, [key]: val }));

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!level) {
      setError(t("profile.err_select_edu_level", "Please select an education level."));
      return;
    }

    const cleanPercentage = percentage === "" ? null : Number(percentage);
    const cleanYear = passingYear === "" ? null : Number(passingYear);

    const enrichedDetails = {
      ...details,
      evaluation_type: evaluationType,
      is_current: isCurrent,
    };

    onSave({
      level,
      is_current: isCurrent,
      passing_year: cleanYear,
      percentage: cleanPercentage,
      details: enrichedDetails,
    });
  };

  return (
    <div className="bg-paper border border-line p-5 rounded-md mb-6 shadow-sm">
      <div className="flex justify-between items-center mb-4 pb-2 border-b border-line">
        <h3 className="text-base font-semibold text-ink">
          {initialRecord?.record_id
            ? t("profile.edit_qualification", "Edit Qualification")
            : t("profile.new_qualification", "Add New Qualification")}
        </h3>
        <Button size="sm" variant="secondary" onClick={onCancel} disabled={saving}>
          ✕ {t("common.close", "Close")}
        </Button>
      </div>

      {error && <p className="text-xs text-excl-ink mb-3">{error}</p>}

      <form onSubmit={handleSubmit}>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-x-4 gap-y-1">
          <Select
            id="edu-level"
            label={t("profile.edu_level_label", "Education Level")}
            required
            value={level}
            onChange={(e) => {
              setLevel(e.target.value);
              if (["UNDERGRADUATE", "POSTGRADUATE"].includes(e.target.value)) {
                setEvaluationType("CGPA");
              } else {
                setEvaluationType("PERCENTAGE");
              }
            }}
          >
            {EDUCATION_LEVEL_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>

          <div className="flex items-center gap-2 pt-6 mb-4">
            <input
              id="edu-is-current"
              type="checkbox"
              className="w-4 h-4 accent-accent-ink cursor-pointer"
              checked={isCurrent}
              onChange={(e) => setIsCurrent(e.target.checked)}
            />
            <label htmlFor="edu-is-current" className="text-sm font-medium text-ink cursor-pointer">
              {t("profile.currently_pursuing", "Currently Pursuing this Qualification")}
            </label>
          </div>

          {/* Level Specific Fields */}
          {level === "10TH_SSC" && (
            <>
              <Select
                id="edu-ssc-board"
                label="State / Central Board"
                value={details.board || ""}
                onChange={(e) => updateDetail("board", e.target.value)}
              >
                <option value="">Select Board</option>
                {SSC_BOARD_OPTIONS.map((b) => (
                  <option key={b.value} value={b.value}>
                    {b.label}
                  </option>
                ))}
                <option value="OTHER">Other Board</option>
              </Select>
              {details.board === "OTHER" && (
                <Input
                  id="edu-ssc-board-other"
                  label="Specify Board Name"
                  value={details.other_board || ""}
                  placeholder="Enter full board name"
                  onChange={(e) => updateDetail("other_board", e.target.value)}
                />
              )}
              <Input
                id="edu-school"
                label="School / High School Name"
                value={details.institute || ""}
                placeholder="e.g. Saraswati High School"
                onChange={(e) => updateDetail("institute", e.target.value)}
              />
              <Input
                id="edu-ssc-seat"
                label="Seat / Roll Number (Optional)"
                value={details.seat_number || ""}
                placeholder="e.g. M012345 (Optional)"
                onChange={(e) => updateDetail("seat_number", e.target.value)}
              />
            </>
          )}

          {level === "12TH_HSC" && (
            <>
              <Select
                id="edu-hsc-stream"
                label="Stream"
                value={details.stream || ""}
                onChange={(e) => updateDetail("stream", e.target.value)}
              >
                <option value="">Select Stream</option>
                {HSC_STREAM_OPTIONS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </Select>
              {details.stream === "OTHER" && (
                <Input
                  id="edu-hsc-stream-other"
                  label="Specify Stream"
                  value={details.other_stream || ""}
                  placeholder="e.g. Fine Arts"
                  onChange={(e) => updateDetail("other_stream", e.target.value)}
                />
              )}
              <Input
                id="edu-junior-college"
                label="Junior College / School Name"
                value={details.institute || ""}
                placeholder="e.g. Fergusson College Junior Wing"
                onChange={(e) => updateDetail("institute", e.target.value)}
              />
              <Select
                id="edu-hsc-board"
                label="Board"
                value={details.board || ""}
                onChange={(e) => updateDetail("board", e.target.value)}
              >
                <option value="">Select Board</option>
                {SSC_BOARD_OPTIONS.map((b) => (
                  <option key={b.value} value={b.value}>
                    {b.label}
                  </option>
                ))}
                <option value="OTHER">Other Board</option>
              </Select>
              {details.board === "OTHER" && (
                <Input
                  id="edu-hsc-board-other"
                  label="Specify Board Name"
                  value={details.other_board || ""}
                  placeholder="Enter full board name"
                  onChange={(e) => updateDetail("other_board", e.target.value)}
                />
              )}
            </>
          )}

          {level === "DIPLOMA" && (
            <>
              <Input
                id="edu-diploma-branch"
                label="Branch / Discipline"
                value={details.branch || ""}
                placeholder="e.g. Mechanical Engineering"
                onChange={(e) => updateDetail("branch", e.target.value)}
              />
              <Input
                id="edu-polytechnic"
                label="Polytechnic / College Name"
                value={details.institute || ""}
                placeholder="e.g. Govt Polytechnic Pune"
                onChange={(e) => updateDetail("institute", e.target.value)}
              />
            </>
          )}

          {level === "ITI" && (
            <>
              <Input
                id="edu-iti-trade"
                label="Trade / Specialization"
                value={details.trade || ""}
                placeholder="e.g. Electrician / Fitter"
                onChange={(e) => updateDetail("trade", e.target.value)}
              />
              <Input
                id="edu-iti-inst"
                label="ITI Institute Name"
                value={details.institute || ""}
                onChange={(e) => updateDetail("institute", e.target.value)}
              />
            </>
          )}

          {level === "UNDERGRADUATE" && (
            <>
              <Select
                id="edu-ug-degree"
                label="Degree / Program"
                value={details.degree || ""}
                onChange={(e) => updateDetail("degree", e.target.value)}
              >
                <option value="">Select Degree</option>
                {UG_DEGREE_OPTIONS.map((d) => (
                  <option key={d.value} value={d.value}>
                    {d.label}
                  </option>
                ))}
              </Select>
              {details.degree === "OTHER_UG" && (
                <Input
                  id="edu-ug-degree-other"
                  label="Specify Bachelor's Degree"
                  value={details.other_degree || ""}
                  placeholder="e.g. B.Des / B.Voc"
                  onChange={(e) => updateDetail("other_degree", e.target.value)}
                />
              )}
              <Input
                id="edu-ug-branch"
                label="Branch / Major Specialization"
                value={details.branch || ""}
                placeholder="e.g. Computer Science / Electronics"
                onChange={(e) => updateDetail("branch", e.target.value)}
              />
              <Input
                id="edu-ug-course"
                label="Course / Program Name"
                value={details.course || ""}
                placeholder="e.g. Four Year B.Tech Program"
                onChange={(e) => updateDetail("course", e.target.value)}
              />
              <Input
                id="edu-ug-college"
                label="College / Institute Name"
                value={details.institute || ""}
                placeholder="e.g. College of Engineering Pune (COEP)"
                onChange={(e) => updateDetail("institute", e.target.value)}
              />
              <Input
                id="edu-ug-uni"
                label="University"
                value={details.university || ""}
                placeholder="e.g. SPPU Pune / Autonomous"
                onChange={(e) => updateDetail("university", e.target.value)}
              />
              <Input
                id="edu-admission-year"
                label="Admission Year"
                type="number"
                min={2000}
                max={2035}
                placeholder="e.g. 2022"
                value={details.admission_year ?? ""}
                onChange={(e) =>
                  updateDetail(
                    "admission_year",
                    e.target.value === "" ? null : Number(e.target.value)
                  )
                }
              />
              {isCurrent && (
                <>
                  <Select
                    id="edu-current-year"
                    label="Current Year of Study"
                    value={details.current_year || ""}
                    onChange={(e) => updateDetail("current_year", e.target.value)}
                  >
                    <option value="">Select Current Year</option>
                    {CURRENT_YEAR_OPTIONS.map((y) => (
                      <option key={y.value} value={y.value}>
                        {y.label}
                      </option>
                    ))}
                  </Select>
                  <Input
                    id="edu-semester"
                    label="Current Semester (1-10)"
                    type="number"
                    min={1}
                    max={10}
                    value={details.current_semester ?? ""}
                    onChange={(e) =>
                      updateDetail(
                        "current_semester",
                        e.target.value === "" ? null : Number(e.target.value)
                      )
                    }
                  />
                  <Select
                    id="edu-backlogs"
                    label="Active Backlogs / ATKT"
                    value={String(details.has_backlogs || false)}
                    onChange={(e) => updateDetail("has_backlogs", e.target.value === "true")}
                  >
                    <option value="false">No (All Cleared)</option>
                    <option value="true">Yes (Active Backlogs)</option>
                  </Select>
                  {details.has_backlogs && (
                    <Input
                      id="edu-backlogs-count"
                      label="Number of Backlog Subjects"
                      type="number"
                      min={1}
                      max={20}
                      value={details.backlogs_count ?? ""}
                      onChange={(e) =>
                        updateDetail(
                          "backlogs_count",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  )}
                </>
              )}
            </>
          )}

          {level === "POSTGRADUATE" && (
            <>
              <Select
                id="edu-pg-degree"
                label="Postgraduate Degree"
                value={details.degree || ""}
                onChange={(e) => updateDetail("degree", e.target.value)}
              >
                <option value="">Select Degree</option>
                {PG_DEGREE_OPTIONS.map((d) => (
                  <option key={d.value} value={d.value}>
                    {d.label}
                  </option>
                ))}
              </Select>
              {details.degree === "OTHER_PG" && (
                <Input
                  id="edu-pg-degree-other"
                  label="Specify Master's Degree"
                  value={details.other_degree || ""}
                  placeholder="e.g. M.Des"
                  onChange={(e) => updateDetail("other_degree", e.target.value)}
                />
              )}
              <Input
                id="edu-pg-branch"
                label="Specialization / Subject"
                value={details.branch || ""}
                placeholder="e.g. Data Science / Structural Engineering"
                onChange={(e) => updateDetail("branch", e.target.value)}
              />
              <Input
                id="edu-pg-college"
                label="College / University"
                value={details.university || ""}
                placeholder="e.g. IIT Bombay / SPPU"
                onChange={(e) => updateDetail("university", e.target.value)}
              />
              {isCurrent && (
                <Select
                  id="edu-pg-current-year"
                  label="Current Year of Study"
                  value={details.current_year || ""}
                  onChange={(e) => updateDetail("current_year", e.target.value)}
                >
                  <option value="">Select Year</option>
                  <option value="FIRST_YEAR">1st Year</option>
                  <option value="SECOND_YEAR">2nd Year (Final Year)</option>
                  <option value="THIRD_YEAR">3rd Year</option>
                </Select>
              )}
            </>
          )}

          {level === "PHD" && (
            <>
              <Input
                id="edu-phd-field"
                label="Research Domain / Topic"
                value={details.research_field || ""}
                placeholder="e.g. Renewable Energy Systems"
                onChange={(e) => updateDetail("research_field", e.target.value)}
              />
              <Input
                id="edu-phd-uni"
                label="University / Research Institute"
                value={details.university || ""}
                onChange={(e) => updateDetail("university", e.target.value)}
              />
            </>
          )}

          {level === "OTHER" && (
            <>
              <Input
                id="edu-other-title"
                label="Qualification Title"
                value={details.qualification_title || ""}
                placeholder="e.g. Advanced Diploma in Cloud Computing"
                onChange={(e) => updateDetail("qualification_title", e.target.value)}
              />
              <Input
                id="edu-other-inst"
                label="Institute / Organization"
                value={details.institute || ""}
                onChange={(e) => updateDetail("institute", e.target.value)}
              />
            </>
          )}

          {/* Academic Performance & Evaluation Type (CGPA vs Percentage) */}
          <div className="col-span-full border-t border-line pt-3 mt-2">
            <label className="block text-[13px] font-medium text-ink mb-2">
              {t("profile.eval_type_label", "Academic Performance Evaluation Type")}
            </label>
            <div className="flex gap-6 mb-3">
              <label className="flex items-center gap-2 cursor-pointer text-sm font-medium">
                <input
                  type="radio"
                  name="evaluation-type"
                  value="CGPA"
                  checked={evaluationType === "CGPA"}
                  onChange={() => setEvaluationType("CGPA")}
                  className="accent-accent-ink"
                />
                {t("profile.eval_cgpa", "CGPA / SGPA (Grading Scale)")}
              </label>
              <label className="flex items-center gap-2 cursor-pointer text-sm font-medium">
                <input
                  type="radio"
                  name="evaluation-type"
                  value="PERCENTAGE"
                  checked={evaluationType === "PERCENTAGE"}
                  onChange={() => setEvaluationType("PERCENTAGE")}
                  className="accent-accent-ink"
                />
                {t("profile.eval_percentage", "Percentage (%) / Marks")}
              </label>
            </div>
          </div>

          {evaluationType === "CGPA" ? (
            <>
              <Input
                id="edu-cgpa-score"
                label={t("profile.cgpa_score", "CGPA / SGPA Score")}
                type="number"
                step="0.01"
                min={0}
                max={10}
                placeholder="e.g. 8.75"
                value={details.cgpa ?? ""}
                onChange={(e) => {
                  const val = e.target.value === "" ? null : Number(e.target.value);
                  updateDetail("cgpa", val);
                  // Approximate percentage conversion (e.g. CGPA * 9.5 or * 10) for engine fallback
                  if (val !== null) {
                    setPercentage(String(Math.min(100, Math.round(val * 9.5 * 100) / 100)));
                  }
                }}
              />
              <Input
                id="edu-cgpa-scale"
                label={t("profile.cgpa_scale", "Max Scale (Base)")}
                type="number"
                value={details.cgpa_scale || 10}
                placeholder="10"
                onChange={(e) => updateDetail("cgpa_scale", Number(e.target.value) || 10)}
              />
            </>
          ) : (
            <Input
              id="edu-percentage-val"
              label={t("profile.percentage_score", "Percentage Score (%)")}
              type="number"
              step="0.01"
              min={0}
              max={100}
              placeholder="e.g. 84.50"
              value={percentage}
              onChange={(e) => setPercentage(e.target.value)}
            />
          )}

          <Input
            id="edu-passing-year"
            label={isCurrent ? t("profile.expected_grad_year", "Expected Year of Graduation") : t("profile.passing_year", "Passing Year")}
            type="number"
            min={1960}
            max={2035}
            placeholder="e.g. 2024"
            value={passingYear}
            onChange={(e) => setPassingYear(e.target.value)}
          />

          <Select
            id="edu-result-status"
            label={t("profile.result_status", "Result Status")}
            value={details.result_status || (isCurrent ? "PURSUING" : "PASSED")}
            onChange={(e) => updateDetail("result_status", e.target.value)}
          >
            {RESULT_STATUS_OPTIONS.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </Select>
        </div>

        <div className="flex justify-end gap-3 mt-5 pt-3 border-t border-line">
          <Button type="button" variant="secondary" size="sm" onClick={onCancel} disabled={saving}>
            {t("common.cancel", "Cancel")}
          </Button>
          <Button type="submit" size="sm" disabled={saving}>
            {saving
              ? initialRecord?.record_id
                ? t("profile.updating_qual", "Updating...")
                : t("profile.adding_qual", "Adding...")
              : initialRecord?.record_id
              ? t("profile.update_qual", "Update Qualification")
              : t("profile.add_qual_btn", "Add Qualification")}
          </Button>
        </div>
      </form>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main Profile Wizard Component
// ---------------------------------------------------------------------------
export default function ProfilePage() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const auth = useAuth();
  const resolveCurrentUser = auth?.resolveCurrentUser;
  const loadSeqRef = useRef(0);
  const mountedRef = useRef(true);
  const [citizen, setCitizen] = useState(null);
  const [citizenId, setCitizenId] = useState(null);
  const [authenticatedEmail, setAuthenticatedEmail] = useState("");
  const [draft, setDraft] = useState(null);
  const [educationRecords, setEducationRecords] = useState([]);
  const [editing, setEditing] = useState(false);
  const [savingDraft, setSavingDraft] = useState(false);
  const [savingStep, setSavingStep] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [savingEdu, setSavingEdu] = useState(false);
  const [deletingEduId, setDeletingEduId] = useState(null);
  const [saveSuccessMsg, setSaveSuccessMsg] = useState("");
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [status, setStatus] = useState("loading");
  const [currentStep, setCurrentStep] = useState(1);

  // Form question placeholders loaded from dynamic form system
  const [placeholders, setPlaceholders] = useState({});
  const [helpTexts, setHelpTexts] = useState({});

  // Active education editor state
  const [editingEduRecord, setEditingEduRecord] = useState(null);
  const [isAddingEdu, setIsAddingEdu] = useState(false);

  // Submitted answers for review
  const [savedAnswers, setSavedAnswers] = useState(null);
  const [formSections, setFormSections] = useState(null);

  // Silent Document Prefill & Staged Step-1 Aadhaar File
  const [extractedPrefill, setExtractedPrefill] = useState(null);
  const [pendingAadhaarDoc, setPendingAadhaarDoc] = useState(null);
  const [pendingEducationDocs, setPendingEducationDocs] = useState([]);
  const [pendingIncomeDoc, setPendingIncomeDoc] = useState(null);
  const [pendingCasteDoc, setPendingCasteDoc] = useState(null);

  const persistPendingAadhaarDocument = async (targetCitizenId) => {
    if (!targetCitizenId || !pendingAadhaarDoc?.file || !documentService?.upload) {
      return;
    }
    try {
      const b64 = await fileToBase64(pendingAadhaarDoc.file);
      const uploadRes = await documentService.upload(targetCitizenId, {
        requirement_type: pendingAadhaarDoc.requirement_type || "IDENTITY_PROOF",
        filename: pendingAadhaarDoc.name,
        content_type: pendingAadhaarDoc.type || "application/octet-stream",
        content_base64: b64,
      });
      const docId = uploadRes?.data?.document_id;
      if (docId) {
        try {
          const ocrResult = await documentService.triggerOCR?.(targetCitizenId, docId);
          if (ocrResult?.data?.ocr_status === "COMPLETED") {
            await documentService.extractData?.(targetCitizenId, docId);
          }
        } catch {}
      }
      setPendingAadhaarDoc(null);
    } catch {
      // Non-blocking: citizen profile save succeeded; user can retry in Documents tab if needed.
    }
  };

  const persistPendingEducationDocuments = async (targetCitizenId) => {
    if (!targetCitizenId || !pendingEducationDocs.length || !documentService?.upload) return;
    const savedTypes = new Set();
    for (const pendingDoc of pendingEducationDocs) {
      try {
        const contentBase64 = await fileToBase64(pendingDoc.file);
        const uploadRes = await documentService.upload(targetCitizenId, {
          requirement_type: pendingDoc.requirement_type,
          filename: pendingDoc.name,
          content_type: pendingDoc.type || "application/octet-stream",
          content_base64: contentBase64,
        });
        const documentId = uploadRes?.data?.document_id;
        if (documentId) {
          try {
            const ocrResult = await documentService.triggerOCR?.(targetCitizenId, documentId);
            if (ocrResult?.data?.ocr_status === "COMPLETED") {
              await documentService.extractData?.(targetCitizenId, documentId);
            }
          } catch {}
        }
        savedTypes.add(pendingDoc.doc_type);
      } catch {
        // Keep failed uploads staged so the user can retry from the Documents page.
      }
    }
    if (savedTypes.size) {
      setPendingEducationDocs((prev) => prev.filter((doc) => !savedTypes.has(doc.doc_type)));
    }
  };

  const persistPendingIncomeDocument = async (targetCitizenId) => {
    if (!targetCitizenId || !pendingIncomeDoc?.file || !documentService?.upload) return;
    try {
      const contentBase64 = await fileToBase64(pendingIncomeDoc.file);
      const uploadRes = await documentService.upload(targetCitizenId, {
        requirement_type: "INCOME_CERTIFICATE",
        filename: pendingIncomeDoc.name,
        content_type: pendingIncomeDoc.type || "application/octet-stream",
        content_base64: contentBase64,
      });
      const documentId = uploadRes?.data?.document_id;
      if (documentId) {
        try {
          const ocrResult = await documentService.triggerOCR?.(targetCitizenId, documentId);
          if (ocrResult?.data?.ocr_status === "COMPLETED") {
            await documentService.extractData?.(targetCitizenId, documentId);
          }
        } catch {}
      }
      setPendingIncomeDoc(null);
    } catch {
      // Keep the staged file so it can be retried on the next profile save.
    }
  };

  const persistPendingCasteDocument = async (targetCitizenId) => {
    if (!targetCitizenId || !pendingCasteDoc?.file || !documentService?.upload) return;
    try {
      const contentBase64 = await fileToBase64(pendingCasteDoc.file);
      const uploadRes = await documentService.upload(targetCitizenId, {
        requirement_type: "CASTE_CERTIFICATE",
        filename: pendingCasteDoc.name,
        content_type: pendingCasteDoc.type || "application/octet-stream",
        content_base64: contentBase64,
      });
      const documentId = uploadRes?.data?.document_id;
      if (documentId) {
        try {
          const ocrResult = await documentService.triggerOCR?.(targetCitizenId, documentId);
          if (ocrResult?.data?.ocr_status === "COMPLETED") {
            await documentService.extractData?.(targetCitizenId, documentId);
          }
        } catch {}
      }
      setPendingCasteDoc(null);
    } catch {
      // Keep the staged file so it can be retried on the next profile save.
    }
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      loadSeqRef.current += 1;
    };
  }, []);

  const reloadProfile = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    try {
      const meData = resolveCurrentUser
        ? await resolveCurrentUser()
        : (await authService.me())?.data;
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      if (!meData) {
        setStatus("empty");
        return;
      }

      const email = meData.email || meData.email_id || "";
      setAuthenticatedEmail(email);

      const id = meData.citizen_id;
      setCitizenId(id);

      const applyFormMeta = (formResp) => {
        if (!formResp) return;
        const pMap = {};
        const hMap = {};
        if (formResp.data?.sections) {
          formResp.data.sections.forEach((sec) => {
            sec.questions?.forEach((q) => {
              if (q.placeholder) {
                pMap[q.question_code] = q.placeholder;
                if (q.profile_field) pMap[q.profile_field] = q.placeholder;
              }
              if (q.help_text) {
                hMap[q.question_code] = q.help_text;
                if (q.profile_field) hMap[q.profile_field] = q.help_text;
              }
            });
          });
        }
        setPlaceholders(pMap);
        setHelpTexts(hMap);
        setFormSections(formResp.data?.sections || null);
      };

      if (!id) {
        try {
          const formResp = await formService.getActive(FORM_CODE);
          if (!mountedRef.current || seq !== loadSeqRef.current) return;
          applyFormMeta(formResp);
        } catch {
          // Fallback to empty placeholders
        }
        if (!mountedRef.current || seq !== loadSeqRef.current) return;
        const base = initProfileState(
          {
            full_name: meData.full_name || meData.citizen_name || "",
            email_id: email,
          },
          email
        );
        const ocrFields = getOcrAutofillDraft()?.fields;
        setDraft(applyOcrFieldsToProfileDraft(base, ocrFields));
        setEditing(true);
        setStatus("needs-profile");
        return;
      }

      const prefillReq =
        typeof citizenService.getExtractedPrefill === "function"
          ? Promise.resolve(citizenService.getExtractedPrefill(id)).catch(() => ({ data: null }))
          : Promise.resolve({ data: null });

      // Parallelize independent profile, form schema, education, prefill, and saved answers requests
      const [citizenResp, eduResp, formResp, savedResp, prefillResp] = await Promise.all([
        citizenService.get(id),
        citizenService.getEducation(id).catch(() => ({ data: [] })),
        formService.getActive(FORM_CODE).catch(() => null),
        formService.getSavedAnswers(FORM_CODE).catch(() => null),
        prefillReq,
      ]);

      if (!mountedRef.current || seq !== loadSeqRef.current) return;

      const extBundle = prefillResp?.data || null;
      setExtractedPrefill(extBundle);
      applyFormMeta(formResp);
      setCitizen(citizenResp.data);
      const baseDraft = initProfileState(citizenResp.data, email);
      const { nextDraft } = applyExtractedPrefillToDraft(
        baseDraft,
        extBundle?.profile,
        citizenResp.data
      );
      const pendingOcrFields = getOcrAutofillDraft()?.fields;
      if (pendingOcrFields && Object.keys(pendingOcrFields).length > 0) {
        setDraft(applyOcrFieldsToProfileDraft(nextDraft, pendingOcrFields));
        setEditing(true);
      } else {
        setDraft(nextDraft);
      }
      setEducationRecords(eduResp.data || citizenResp.data.education_records || []);
      setSavedAnswers(savedResp?.data?.values || null);
      setStatus("ready");
    } catch (requestError) {
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      const code = requestError?.response?.status;
      if (code === 401) {
        clearAuth();
        setStatus("empty");
        return;
      }
      setStatus("error");
    }
  }, [resolveCurrentUser]);

  useEffect(() => {
    reloadProfile();
  }, [reloadProfile]);

  const nested = (group, field, next) =>
    setDraft((current) => ({
      ...current,
      [group]: { ...(current[group] || {}), [field]: next },
    }));

  const nestedCurrentAddress = (field, next) =>
    setDraft((current) => ({
      ...current,
      location: {
        ...(current.location || {}),
        current_address: {
          ...(current.location?.current_address || {}),
          [field]: next,
        },
      },
    }));

  const onFieldChange = (field, validatorFn, value) => {
    const err = validatorFn(value);
    setFieldErrors((current) => ({ ...current, [field]: err }));
  };

  // -------------------------------------------------------------------------
  // Education Record Actions
  // -------------------------------------------------------------------------
  const startEditingStep = (step = 1) => {
    const baseDraft = initProfileState(citizen || {}, authenticatedEmail);
    const { nextDraft } = applyExtractedPrefillToDraft(
      baseDraft,
      extractedPrefill?.profile,
      citizen
    );
    setDraft(nextDraft);
    setEditing(true);
    setCurrentStep(step);
  };

  const handleSaveEducationRecord = async (recordData) => {
    setSavingEdu(true);
    setError("");
    try {
      if (citizenId) {
        if (editingEduRecord?.record_id) {
          const res = await citizenService.updateEducation(
            citizenId,
            editingEduRecord.record_id,
            recordData
          );
          setEducationRecords((prev) =>
            prev.map((r) => (r.record_id === editingEduRecord.record_id ? res.data : r))
          );
        } else {
          const res = await citizenService.addEducation(citizenId, recordData);
          setEducationRecords((prev) => [...prev, res.data]);
        }
      } else {
        // Staged locally for new user before initial citizen profile save
        if (editingEduRecord?._tempId) {
          setEducationRecords((prev) =>
            prev.map((r) =>
              r._tempId === editingEduRecord._tempId ? { ...recordData, _tempId: r._tempId } : r
            )
          );
        } else {
          setEducationRecords((prev) => [...prev, { ...recordData, _tempId: Date.now() }]);
        }
      }
      setIsAddingEdu(false);
      setEditingEduRecord(null);
    } catch (err) {
      setError(extractApiErrorMessage(err, "Failed to save education qualification."));
    } finally {
      setSavingEdu(false);
    }
  };

  const handleApplyMarksheet = async (docType, profileFields, marksheetData = {}) => {
    const level = docType === "marksheet_10" ? "10TH_SSC" : "12TH_HSC";
    const existing = educationRecords.find((record) => record.level === level);
    const toNumber = (value) => {
      if (value === null || value === undefined || value === "") return null;
      const parsed = Number(String(value).replace(/[% ,]/g, ""));
      return Number.isFinite(parsed) ? parsed : null;
    };
    const percentage = toNumber(marksheetData.percentage);
    const passingYear = toNumber(marksheetData.passing_year);
    const normalizedSubjects = Array.isArray(marksheetData.subjects)
      ? marksheetData.subjects.map((subject) => ({
          subject_code: subject.subject_code || null,
          subject_name: subject.subject_name || subject.name || "",
          max_marks: toNumber(subject.max_marks),
          total_marks: toNumber(subject.total_marks ?? subject.marks_obtained ?? subject.marks),
          grade: subject.grade || null,
        }))
      : [];
    const details = {
      ...(existing?.details || {}),
      board: marksheetData.board || profileFields.board || existing?.details?.board || "",
      total_marks: toNumber(marksheetData.total_marks),
      max_marks: toNumber(marksheetData.max_marks),
      subjects: normalizedSubjects.length ? normalizedSubjects : existing?.details?.subjects || [],
      examination_name: marksheetData.examination_name || existing?.details?.examination_name || "",
      stream: marksheetData.stream || existing?.details?.stream || "",
      examination_month: marksheetData.examination_month || existing?.details?.examination_month || "",
      seat_number: marksheetData.seat_number || existing?.details?.seat_number || "",
      overall_result: marksheetData.overall_result || existing?.details?.overall_result || "",
      student_name: [profileFields.first_name, profileFields.middle_name, profileFields.last_name]
        .filter(Boolean)
        .join(" ") || existing?.details?.student_name || "",
      source_document_type: docType,
    };
    const recordData = {
      ...(existing || {}),
      level,
      is_current: false,
      passing_year: passingYear && passingYear >= 1900 && passingYear <= 2200 ? passingYear : existing?.passing_year ?? null,
      percentage: percentage !== null && percentage >= 0 && percentage <= 100 ? percentage : existing?.percentage ?? null,
      details,
    };

    if (citizenId && existing?.record_id) {
      try {
        const response = await citizenService.updateEducation(
          citizenId,
          existing.record_id,
          recordData,
          SKIP_SYNC_CONFIG
        );
        setEducationRecords((prev) => prev.map((r) => (r.record_id === existing.record_id ? response.data : r)));
      } catch (err) {
        throw new Error(extractApiErrorMessage(err, "Could not update this education record."));
      }
      return;
    }
    if (citizenId) {
      try {
        const response = await citizenService.addEducation(citizenId, recordData, SKIP_SYNC_CONFIG);
        setEducationRecords((prev) => [...prev.filter((r) => r.level !== level), response.data]);
      } catch (err) {
        throw new Error(extractApiErrorMessage(err, "Could not save this education record."));
      }
      return;
    }
    setEducationRecords((prev) => {
      const prior = prev.find((r) => r.level === level);
      const stagedRecord = { ...recordData, _tempId: prior?._tempId || Date.now() };
      return prior ? prev.map((r) => (r.level === level ? stagedRecord : r)) : [...prev, stagedRecord];
    });
  };

  const handleDeleteEducationRecord = async (rec) => {
    if (!window.confirm("Are you sure you want to delete this qualification?")) return;
    const recId = rec.record_id || rec._tempId;
    setDeletingEduId(recId);
    setError("");
    try {
      if (citizenId && rec.record_id) {
        await citizenService.deleteEducation(citizenId, rec.record_id);
        setEducationRecords((prev) => prev.filter((r) => r.record_id !== rec.record_id));
      } else {
        setEducationRecords((prev) =>
          prev.filter((r) => (rec._tempId ? r._tempId !== rec._tempId : r.record_id !== rec.record_id))
        );
      }
    } catch (err) {
      setError(extractApiErrorMessage(err, "Failed to delete education record."));
    } finally {
      setDeletingEduId(null);
    }
  };

  // -------------------------------------------------------------------------
  // Step Validation & Navigation
  // -------------------------------------------------------------------------
  const validateCurrentStep = (step) => {
    const errs = {};
    if (step === 1) {
      errs.firstName = validateFirstName(draft.firstName);
      errs.middleName = validateMiddleName(draft.middleName);
      errs.lastName = validateLastName(draft.lastName);
      errs.date_of_birth = validateDob(draft.date_of_birth);
      errs.mobile_number = validateMobile(draft.mobile_number);
    } else if (step === 3) {
      errs.annual_income = validateIncome(draft.financial?.annual_income);
    } else if (step === 5) {
      if (draft.location?.pincode) {
        errs.pincode = validatePincode(draft.location.pincode);
      }
      if (!draft.location?.same_as_permanent && draft.location?.current_address?.pincode) {
        errs.current_pincode = validatePincode(draft.location.current_address.pincode);
      }
    }
    setFieldErrors(errs);
    return hasNoErrors(errs);
  };

  const getNonEmptyStep1ExtraLocation = () => {
    const loc = draft?.location || {};
    const extra = {};
    for (const key of ["address_line_1", "address_line_2", "state", "district", "village_city", "pincode"]) {
      const val = loc[key];
      if (typeof val === "string" ? val.trim() : val !== null && val !== undefined) {
        extra[key] = val;
      }
    }
    return extra;
  };

  // Step-level payload: only the slice this wizard step is responsible for.
  // A partial PUT persists exactly these fields and leaves every other
  // stored profile field untouched, so each step transition costs one
  // request instead of serializing the whole 50-field profile.
  const getStepPayload = (step) => {
    switch (step) {
      case 1: {
        // Personal & Identity + any extra address/location details extracted from Aadhaar
        const payload = {
          full_name: buildFullName(draft.firstName, draft.middleName, draft.lastName) || undefined,
          date_of_birth: draft.date_of_birth || undefined,
          gender: draft.gender || null,
          mobile_number: draft.mobile_number || null,
          email_id: authenticatedEmail || draft.email_id || null,
          citizen_type: draft.citizen_type,
          profile_types: draft.profile_types,
        };
        const extraLoc = getNonEmptyStep1ExtraLocation();
        if (Object.keys(extraLoc).length > 0) {
          payload.location = extraLoc;
        }
        return payload;
      }
      case 3: // Financial
        return { financial: draft.financial };
      case 4: // Social & Demographic
      case 6: // Additional (occupation & category specifics live there too)
        return { demographic: buildPayload().demographic };
      case 5: // Location
        return { location: buildPayload().location };
      default:
        return {}; // step 2 saves via its own education dialogs
    }
  };

  // Save the current step, then advance. Intermediate saves skip the
  // expensive fact resync (skip_fact_sync) — the final submit runs it once.
  const handleNextStep = async () => {
    if (!validateCurrentStep(currentStep)) {
      setError("Please correct the highlighted fields before proceeding.");
      return;
    }
    setError("");
    setSavingStep(true);
    try {
      const stepPayload = getStepPayload(currentStep);
      let activeId = citizenId;
      if (currentStep === 1 && !citizenId) {
        // Registration still requires the sub-profile sections; include any extra
        // Aadhaar location details extracted on Step 1 instead of discarding them.
        const res = await citizenService.register({
          ...stepPayload,
          demographic: {},
          financial: {},
          location: stepPayload.location || {},
        });
        setCitizen(res.data);
        activeId = res.data.citizen_id;
        setCitizenId(activeId);
        auth?.patchUser?.({
          citizen_id: res.data.citizen_id,
          citizen_name: res.data.full_name,
        });
      } else if (currentStep !== 2 && Object.keys(stepPayload).length > 0) {
        const res = await citizenService.update(citizenId, stepPayload, SKIP_SYNC_CONFIG);
        setCitizen(res.data);
      }
      if (currentStep === 1 && activeId) {
        await persistPendingAadhaarDocument(activeId);
      }
      if (activeId) await persistPendingEducationDocuments(activeId);
      if (activeId) await persistPendingIncomeDocument(activeId);
      if (activeId) await persistPendingCasteDocument(activeId);
      setCurrentStep((s) => Math.min(s + 1, 7));
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err) {
      setError(extractApiErrorMessage(err, "Failed to save progress. Please try again."));
    } finally {
      setSavingStep(false);
    }
  };

  const handlePrevStep = () => {
    setError("");
    setCurrentStep((s) => Math.max(s - 1, 1));
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  // Build clean payload for API
  const buildPayload = () => {
    const full_name = buildFullName(draft.firstName, draft.middleName, draft.lastName);
    const loc = draft.location || {};
    const curAddr = loc.same_as_permanent
      ? {
          address_line_1: loc.address_line_1 || "",
          address_line_2: loc.address_line_2 || "",
          state: loc.state || "",
          district: loc.district || "",
          village_city: loc.village_city || "",
          pincode: loc.pincode || "",
          area_type: loc.area_type || "URBAN",
        }
      : loc.current_address || {};

    return {
      full_name: full_name || undefined,
      date_of_birth: draft.date_of_birth || undefined,
      gender: draft.gender || null,
      mobile_number: draft.mobile_number || null,
      email_id: authenticatedEmail || draft.email_id || null,
      citizen_type: draft.citizen_type,
      profile_types: draft.profile_types,
      demographic: {
        ...draft.demographic,
        type_specific_metadata: {
          other_occupation: draft.demographic.other_occupation,
          other_social_category: draft.demographic.other_social_category,
          disability_type: draft.demographic.disability_type,
          disability_percentage: draft.demographic.disability_percentage,
          udid_number: draft.demographic.udid_number,
          student_hostel_status: draft.demographic.student_hostel_status,
          student_admission_quota: draft.demographic.student_admission_quota,
          farmer_category: draft.demographic.farmer_category,
          farmer_irrigation_type: draft.demographic.farmer_irrigation_type,
          farmer_crop_types: draft.demographic.farmer_crop_types,
          business_nature: draft.demographic.business_nature,
          business_msme_registered: draft.demographic.business_msme_registered,
          employee_sector: draft.demographic.employee_sector,
        },
      },
      financial: draft.financial,
      location: {
        address_line_1: loc.address_line_1 || null,
        address_line_2: loc.address_line_2 || null,
        state: loc.state || null,
        district: loc.district || null,
        village_city: loc.village_city || null,
        pincode: loc.pincode || null,
        area_type: loc.area_type || "URBAN",
        same_as_permanent: Boolean(loc.same_as_permanent),
        current_address: curAddr,
      },
    };
  };

  // -------------------------------------------------------------------------
  // Save Draft & Submit Profile
  // -------------------------------------------------------------------------
  const handleSaveDraft = async () => {
    setSavingDraft(true);
    setError("");
    setSaveSuccessMsg("");
    try {
      const payload = buildPayload();
      let activeId = citizenId;
      if (citizenId) {
        const response = await citizenService.update(citizenId, payload);
        setCitizen(response.data);
        activeId = response.data.citizen_id;
      } else {
        const response = await citizenService.register(payload);
        setCitizen(response.data);
        activeId = response.data.citizen_id;
        setCitizenId(activeId);
        auth?.patchUser?.({
          citizen_id: response.data.citizen_id,
          citizen_name: response.data.full_name,
        });
      }
      if (activeId) {
        await persistPendingAadhaarDocument(activeId);
        await persistPendingEducationDocuments(activeId);
        await persistPendingIncomeDocument(activeId);
        await persistPendingCasteDocument(activeId);
      }
      setSaveSuccessMsg(t("profile.draft_saved", "Draft saved successfully."));
      setTimeout(() => setSaveSuccessMsg(""), 4000);
    } catch (err) {
      setError(extractApiErrorMessage(err, t("profile.err_save_draft", "Could not save draft.")));
    } finally {
      setSavingDraft(false);
    }
  };

  const handleSubmitProfile = async () => {
    // Validate all required steps
    const errors = {
      firstName: validateFirstName(draft.firstName),
      middleName: validateMiddleName(draft.middleName),
      lastName: validateLastName(draft.lastName),
      date_of_birth: validateDob(draft.date_of_birth),
      mobile_number: validateMobile(draft.mobile_number),
      annual_income: validateIncome(draft.financial?.annual_income),
    };
    if (draft.location?.pincode) {
      errors.pincode = validatePincode(draft.location.pincode);
    }
    if (!draft.location?.same_as_permanent && draft.location?.current_address?.pincode) {
      errors.current_pincode = validatePincode(draft.location.current_address.pincode);
    }

    setFieldErrors(errors);
    if (!hasNoErrors(errors)) {
      setError(t("profile.err_highlighted_submit", "Please fix the highlighted validation errors before submitting."));
      return;
    }

    setSubmitting(true);
    setError("");
    try {
      const payload = buildPayload();
      let activeId = citizenId;
      if (citizenId) {
        const response = await citizenService.update(citizenId, payload);
        setCitizen(response.data);
        activeId = response.data.citizen_id;
      } else {
        const response = await citizenService.register(payload);
        setCitizen(response.data);
        activeId = response.data.citizen_id;
        setCitizenId(activeId);
        auth?.patchUser?.({
          citizen_id: activeId,
          citizen_name: response.data.full_name,
        });

        // Sync staged education records (pre-registration ones) if any
        if (educationRecords.length > 0 && activeId) {
          for (const rec of educationRecords) {
            await citizenService.addEducation(activeId, rec);
          }
        }
      }
      if (activeId) {
        await persistPendingAadhaarDocument(activeId);
        await persistPendingEducationDocuments(activeId);
        await persistPendingIncomeDocument(activeId);
        await persistPendingCasteDocument(activeId);
      }

      setEditing(false);
      setStatus("ready");
      await reloadProfile();
    } catch (err) {
      setError(extractApiErrorMessage(err, t("profile.err_submit_profile", "Failed to submit profile. Please try again.")));
    } finally {
      setSubmitting(false);
    }
  };

  if (status === "loading") {
    return <LoadingState label={t("profile.loading", "Loading citizen profile...")} />;
  }

  if (status === "error") {
    return (
      <ErrorState
        title={t("profile.err_load_title", "Unable to load profile")}
        message={t("profile.err_load_msg", "We couldn't load your citizen record. Please try again.")}
        onRetry={reloadProfile}
      />
    );
  }

  if (status === "empty" || (!citizenId && status !== "needs-profile")) {
    return (
      <EmptyState
        title={t("profile.sign_in_required", "Sign in required")}
        message={t("profile.sign_in_msg", "Please sign in or register to access and manage your citizen profile.")}
        action={
          <Button to="/login" variant="primary">
            {t("auth.sign_in", "Sign in")}
          </Button>
        }
      />
    );
  }

  const age = calculateAge(draft?.date_of_birth);
  const isStudent =
    draft?.citizen_type === "STUDENT" || draft?.profile_types?.includes("STUDENT");
  const isFarmer =
    draft?.citizen_type === "FARMER" || draft?.profile_types?.includes("FARMER");
  const isBusiness = draft?.profile_types?.includes("BUSINESS");
  const isEmployee = draft?.profile_types?.includes("EMPLOYEE");

  // -------------------------------------------------------------------------
  // Render Step Form Content
  // -------------------------------------------------------------------------
  const renderStepContent = () => {
    switch (currentStep) {
      case 1:
        return (
          <section className="space-y-4">
            <div className="border-b border-line pb-3 mb-4">
              <h2 className="text-xl font-semibold text-ink">{t("profile.step1_heading", "Step 1 — Basic Information")}</h2>
              <p className="text-xs text-ink-soft">{t("profile.step1_desc", "Enter your legal identity and demographic details.")}</p>
            </div>

            <DocumentAutofillPanel
              citizenId={citizenId}
              aadhaarOnly
              onApplyFields={(fields) => {
                setDraft((cur) => applyOcrFieldsToProfileDraft(cur, fields));
              }}
              onStageDocument={(staged) => setPendingAadhaarDoc(staged)}
            />

            <div className="grid grid-cols-1 md:grid-cols-3 gap-x-5">
              <Input
                id="wizard-first-name"
                label={t("profile.first_name", "First Name")}
                required
                translate="no"
                placeholder={placeholders.firstName || placeholders.first_name}
                hint={helpTexts.firstName || helpTexts.first_name}
                value={draft.firstName}
                error={translateValidationError(fieldErrors?.firstName, t)}
                onChange={(e) => {
                  const v = e.target.value;
                  setDraft((cur) => ({ ...cur, firstName: v }));
                  onFieldChange("firstName", validateFirstName, v);
                }}
                autoComplete="given-name"
              />
              <Input
                id="wizard-middle-name"
                label={t("profile.middle_name", "Middle Name")}
                translate="no"
                placeholder={placeholders.middleName || placeholders.middle_name}
                hint={helpTexts.middleName || helpTexts.middle_name}
                value={draft.middleName}
                error={translateValidationError(fieldErrors?.middleName, t)}
                onChange={(e) => {
                  const v = e.target.value;
                  setDraft((cur) => ({ ...cur, middleName: v }));
                  onFieldChange("middleName", validateMiddleName, v);
                }}
                autoComplete="additional-name"
              />
              <Input
                id="wizard-last-name"
                label={t("profile.last_name", "Last Name")}
                required
                translate="no"
                placeholder={placeholders.lastName || placeholders.last_name}
                hint={helpTexts.lastName || helpTexts.last_name}
                value={draft.lastName}
                error={translateValidationError(fieldErrors?.lastName, t)}
                onChange={(e) => {
                  const v = e.target.value;
                  setDraft((cur) => ({ ...cur, lastName: v }));
                  onFieldChange("lastName", validateLastName, v);
                }}
                autoComplete="family-name"
              />
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-x-5">
              <div>
                <Input
                  id="wizard-dob"
                  label={t("profile.dob", "Date of Birth")}
                  required
                  type="date"
                  translate="no"
                  max={new Date().toISOString().slice(0, 10)}
                  value={draft.date_of_birth}
                  error={translateValidationError(fieldErrors?.date_of_birth, t)}
                  onChange={(e) => {
                    const v = e.target.value;
                    setDraft((cur) => ({ ...cur, date_of_birth: v }));
                    onFieldChange("date_of_birth", validateDob, v);
                  }}
                  autoComplete="bday"
                />
                {age !== null && !fieldErrors?.date_of_birth && (
                  <p className="text-xs text-ink-soft -mt-3 mb-4">
                    {t("profile.derived_age", "Derived Age:")} <strong className="text-ink font-semibold notranslate" translate="no">{age} {t("reg.years_unit", "years")}</strong>
                  </p>
                )}
              </div>

              <Select
                id="wizard-gender"
                label={t("profile.gender", "Gender")}
                required
                value={draft.gender || ""}
                onChange={(e) => setDraft((cur) => ({ ...cur, gender: e.target.value || null }))}
              >
                <option value="">{t("profile.select_gender", "Select Gender")}</option>
                {GENDER_OPTIONS.map((g) => (
                  <option key={g.value} value={g.value}>
                    {valueLabel(g.value, t)}
                  </option>
                ))}
              </Select>

              <Select
                id="wizard-citizen-type"
                label={t("profile.primary_category", "Primary Citizen Category")}
                required
                value={draft.citizen_type}
                onChange={(e) => setDraft((cur) => ({ ...cur, citizen_type: e.target.value }))}
              >
                {CITIZEN_TYPE_OPTIONS.map((c) => (
                  <option key={c.value} value={c.value}>
                    {valueLabel(c.value, t)}
                  </option>
                ))}
              </Select>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5">
              <Input
                id="wizard-mobile"
                label={t("profile.mobile_10_digits", "Mobile Number (10 digits)")}
                required
                type="tel"
                inputMode="numeric"
                maxLength={10}
                translate="no"
                placeholder={placeholders.mobile_number || placeholders.mobile}
                hint={helpTexts.mobile_number || t("profile.mobile_hint", "Used for scheme notifications & verification")}
                value={draft.mobile_number || ""}
                error={translateValidationError(fieldErrors?.mobile_number, t)}
                onChange={(e) => {
                  const v = e.target.value.replace(/\D/g, "").slice(0, 10);
                  setDraft((cur) => ({ ...cur, mobile_number: v || null }));
                  onFieldChange("mobile_number", validateMobile, v);
                }}
                autoComplete="tel"
              />

              <Input
                id="wizard-email"
                label={t("profile.email", "Registered Email")}
                type="email"
                translate="no"
                value={authenticatedEmail || draft.email_id || ""}
                readOnly
                className="opacity-80 bg-paper cursor-not-allowed font-mono text-xs"
                hint={t("profile.email_hint", "Linked with your sign-in account. Email cannot be changed here.")}
              />
            </div>

            <div className="mt-4 p-4 border border-line rounded-md bg-paper">
              <label className="block text-sm font-semibold text-ink mb-1">
                {t("profile.profile_types_heading", "Profile Types (Select all that apply to you)")}
              </label>
              <p className="text-xs text-ink-soft mb-3">
                {t("profile.profile_types_hint", "Selecting multiple roles unlocks cross-category schemes (e.g. Student + PWD, Farmer + Senior Citizen).")}
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                {PROFILE_TYPE_OPTIONS.map((opt) => {
                  const currentTypes = Array.isArray(draft.profile_types) ? draft.profile_types : [];
                  const checked = currentTypes.includes(opt.value);
                  return (
                    <label
                      key={opt.value}
                      className={`flex items-center gap-2 p-2 rounded border cursor-pointer transition-colors ${
                        checked ? "border-accent-ink bg-white shadow-xs" : "border-line bg-paper/50"
                      }`}
                    >
                      <input
                        type="checkbox"
                        className="w-4 h-4 accent-accent-ink"
                        checked={checked}
                        onChange={(e) => {
                          const isChecked = e.target.checked;
                          setDraft((cur) => {
                            const list = Array.isArray(cur.profile_types) ? cur.profile_types : [];
                            return {
                              ...cur,
                              profile_types: isChecked
                                ? [...list, opt.value]
                                : list.filter((t) => t !== opt.value),
                            };
                          });
                        }}
                      />
                      <span className="text-xs font-medium text-ink">{opt.label}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          </section>
        );

      case 2:
        return (
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between border-b border-line pb-3 mb-4 gap-2">
              <div>
                <h2 className="text-xl font-semibold text-ink">{t("profile.step2_heading", "Step 2 — Education History")}</h2>
                <p className="text-xs text-ink-soft">
                  {t("profile.step2_desc", "Canonical educational records (SSC, HSC, Diploma, Degree, etc.). Add multiple qualifications.")}
                </p>
              </div>
              {!isAddingEdu && !editingEduRecord && (
                <Button
                  size="sm"
                  onClick={() => {
                    setEditingEduRecord(null);
                    setIsAddingEdu(true);
                  }}
                >
                  {t("profile.add_qualification", "+ Add Qualification")}
                </Button>
              )}
            </div>

            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
              {["marksheet_10", "marksheet_12"].map((docType) => (
                <DocumentAutofillPanel
                  key={docType}
                  citizenId={citizenId}
                  aadhaarOnly={false}
                  fixedDocType={docType}
                  persistOcrDraft={false}
                  onApplyFields={(fields, marksheetData) =>
                    handleApplyMarksheet(docType, fields, marksheetData)
                  }
                  onStageDocument={(staged, stagedType) => {
                    const type = staged?.doc_type || stagedType || docType;
                    setPendingEducationDocs((prev) =>
                      staged
                        ? [...prev.filter((doc) => doc.doc_type !== type), staged]
                        : prev.filter((doc) => doc.doc_type !== type)
                    );
                  }}
                />
              ))}
            </div>

            {(isAddingEdu || editingEduRecord) && (
              <EducationRecordEditor
                initialRecord={editingEduRecord}
                onSave={handleSaveEducationRecord}
                onCancel={() => {
                  setIsAddingEdu(false);
                  setEditingEduRecord(null);
                }}
                saving={savingEdu}
              />
            )}

            {educationRecords.length === 0 && !isAddingEdu && (
              <div className="text-center py-10 px-4 border-2 border-dashed border-line rounded-md">
                <p className="text-sm font-medium text-ink mb-2">{t("profile.no_edu_yet", "No education records added yet.")}</p>
                <p className="text-xs text-ink-soft mb-4">
                  {t("profile.no_edu_hint", "Add your 10th (SSC), 12th (HSC), Diploma, or Degree qualifications to match scholarship criteria.")}
                </p>
                <Button
                  size="sm"
                  onClick={() => {
                    setEditingEduRecord(null);
                    setIsAddingEdu(true);
                  }}
                >
                  {t("profile.add_qualification", "+ Add Qualification")}
                </Button>
              </div>
            )}

            {educationRecords.length > 0 && (
              <div className="space-y-3">
                {educationRecords.map((rec, idx) => {
                  const d = rec.details || {};
                  const recKey = rec.record_id || rec._tempId || idx;
                  const isDeleting = deletingEduId === recKey;
                  return (
                    <div
                      key={recKey}
                      className="p-4 bg-white border border-line rounded-md flex flex-col md:flex-row md:items-center justify-between gap-3 shadow-xs hover:border-accent transition-colors"
                    >
                      <div className="space-y-1">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-semibold text-sm text-ink">
                            {formatEducationLevel(rec.level)}
                          </span>
                          {rec.is_current && (
                            <Badge variant="neutral" pill>
                              Current Course
                            </Badge>
                          )}
                          {(d.result_status || d.overall_result) && (
                            <Badge variant={["PASSED", "PASS"].includes(d.result_status || d.overall_result) ? "ok" : "neutral"}>
                              {d.result_status || d.overall_result}
                            </Badge>
                          )}
                        </div>

                        <div className="text-xs text-ink-soft flex flex-wrap gap-x-4 gap-y-1">
                          {d.degree && (
                            <span>
                              Degree: <strong>{d.degree === "OTHER_UG" || d.degree === "OTHER_PG" ? d.other_degree || d.degree : d.degree}</strong>
                            </span>
                          )}
                          {d.branch && (
                            <span>
                              Branch: <strong>{d.branch}</strong>
                            </span>
                          )}
                          {d.stream && (
                            <span>
                              Stream: <strong>{d.stream === "OTHER" ? d.other_stream || d.stream : d.stream}</strong>
                            </span>
                          )}
                          {d.institute && (
                            <span>
                              Institute: <strong>{d.institute}</strong>
                            </span>
                          )}
                          {d.university && (
                            <span>
                              University: <strong>{d.university}</strong>
                            </span>
                          )}
                          {d.board && (
                            <span>
                              Board: <strong>{d.board === "OTHER" ? d.other_board || d.board : d.board}</strong>
                            </span>
                          )}
                          {d.current_year && (
                            <span>
                              Year: <strong>{formatOption(CURRENT_YEAR_OPTIONS, d.current_year)}</strong>
                            </span>
                          )}
                          {d.current_semester && (
                            <span>
                              Semester: <strong>{d.current_semester}</strong>
                            </span>
                          )}
                          {rec.passing_year && (
                            <span>
                              Year: <strong>{rec.passing_year}</strong>
                            </span>
                          )}
                          {d.examination_month && <span>Exam month: <strong>{d.examination_month}</strong></span>}
                          {d.seat_number && <span>Seat no.: <strong>{d.seat_number}</strong></span>}
                          {d.cgpa !== null && d.cgpa !== undefined && (
                            <span>
                              CGPA: <strong>{d.cgpa} / {d.cgpa_scale || 10}</strong>
                            </span>
                          )}
                          {rec.percentage !== null && rec.percentage !== undefined && (
                            <span>
                              Percentage: <strong>{rec.percentage}%</strong>
                            </span>
                          )}
                        </div>
                        {Array.isArray(d.subjects) && d.subjects.length > 0 && (
                          <div className="mt-2 overflow-x-auto rounded border border-line">
                            <table className="min-w-[420px] w-full text-xs text-left">
                              <thead className="bg-paper text-ink-soft">
                                <tr>
                                  <th className="px-2 py-1.5">Subject</th>
                                  <th className="px-2 py-1.5">Max marks</th>
                                  <th className="px-2 py-1.5">Marks obtained</th>
                                  <th className="px-2 py-1.5">Grade</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-line">
                                {d.subjects.map((subject, subjectIndex) => (
                                  <tr key={`${subject.subject_code || subject.subject_name}-${subjectIndex}`}>
                                    <td className="px-2 py-1.5">{subject.subject_name || "—"}</td>
                                    <td className="px-2 py-1.5">{subject.max_marks ?? "—"}</td>
                                    <td className="px-2 py-1.5">{subject.total_marks ?? "—"}</td>
                                    <td className="px-2 py-1.5">{subject.grade || "—"}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>

                      <div className="flex items-center gap-2 self-end md:self-center">
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setEditingEduRecord(rec);
                            setIsAddingEdu(false);
                          }}
                          disabled={isDeleting}
                        >
                          {t("common.edit", "Edit")}
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          className="text-excl-ink hover:border-excl"
                          onClick={() => handleDeleteEducationRecord(rec)}
                          disabled={isDeleting}
                        >
                          {isDeleting ? t("docs.deleting", "Deleting...") : t("common.remove", "Remove")}
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        );

      case 3:
        return (
          <section className="space-y-4">
            <div className="border-b border-line pb-3 mb-4">
              <h2 className="text-xl font-semibold text-ink">{t("profile.step3_heading", "Step 3 — Family & Income")}</h2>
              <p className="text-xs text-ink-soft">{t("profile.step3_desc", "Financial criteria for scholarships and welfare entitlement.")}</p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5">
              <Input
                id="wizard-income"
                label={t("profile.annual_income", "Annual Family Income (₹)")}
                type="number"
                min={0}
                inputMode="numeric"
                placeholder={placeholders.annual_income || placeholders.income || "e.g. 150000"}
                hint={helpTexts.annual_income || t("profile.income_hint", "Total gross family income from all sources in ₹")}
                value={draft.financial?.annual_income ?? ""}
                error={translateValidationError(fieldErrors?.annual_income, t)}
                onChange={(e) => {
                  const v = e.target.value;
                  nested("financial", "annual_income", v === "" ? null : Number(v));
                  onFieldChange("annual_income", validateIncome, v);
                }}
              />

              <Select
                id="wizard-employment-status"
                label={t("profile.employment_status", "Employment Status")}
                value={draft.financial?.employment_status || ""}
                onChange={(e) => nested("financial", "employment_status", e.target.value)}
              >
                <option value="">{t("profile.select_emp_status", "Select Employment Status")}</option>
                {EMPLOYMENT_STATUS_OPTIONS.map((e) => (
                  <option key={e.value} value={e.value}>
                    {valueLabel(e.value, t)}
                  </option>
                ))}
              </Select>

              <Select
                id="wizard-income-source"
                label={t("profile.income_source", "Primary Income Source")}
                value={draft.financial?.income_source || ""}
                onChange={(e) => nested("financial", "income_source", e.target.value)}
              >
                <option value="">{t("profile.select_income_source", "Select Income Source")}</option>
                {INCOME_SOURCE_OPTIONS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </Select>

              <Select
                id="wizard-poverty-cat"
                label={t("profile.poverty_category", "Poverty / Ration Category")}
                value={draft.financial?.poverty_category || ""}
                onChange={(e) => nested("financial", "poverty_category", e.target.value)}
              >
                <option value="">{t("profile.select_category", "Select Category")}</option>
                {POVERTY_CATEGORY_OPTIONS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {valueLabel(p.value, t)}
                  </option>
                ))}
              </Select>

              <Input
                id="wizard-family-size"
                label={t("profile.family_size", "Total Family Members")}
                type="number"
                min={1}
                max={30}
                placeholder={placeholders.family_size || "e.g. 4"}
                value={draft.demographic?.family_size ?? ""}
                onChange={(e) =>
                  nested(
                    "demographic",
                    "family_size",
                    e.target.value === "" ? null : Number(e.target.value)
                  )
                }
              />

              <Input
                id="wizard-land"
                label={t("profile.land_holding", "Agricultural Land Holding (Hectares)")}
                type="number"
                step="0.01"
                min={0}
                placeholder="e.g. 1.5"
                value={draft.financial?.land_holding_size ?? ""}
                onChange={(e) =>
                  nested(
                    "financial",
                    "land_holding_size",
                    e.target.value === "" ? null : Number(e.target.value)
                  )
                }
              />

              <Select
                id="wizard-bpl"
                label={t("profile.bpl_holder_long", "BPL (Below Poverty Line) Card Holder")}
                value={String(draft.financial?.is_bpl_card_holder)}
                onChange={(e) => nested("financial", "is_bpl_card_holder", e.target.value === "true")}
              >
                <option value="false">{t("common.no", "No")}</option>
                <option value="true">{t("common.yes", "Yes")}</option>
              </Select>

              <Select
                id="wizard-tax"
                label={t("profile.tax_payer_family", "Income Tax Payer in Family")}
                value={String(draft.financial?.is_income_tax_payer)}
                onChange={(e) => nested("financial", "is_income_tax_payer", e.target.value === "true")}
              >
                <option value="false">{t("common.no", "No")}</option>
                <option value="true">{t("common.yes", "Yes")}</option>
              </Select>
            </div>

            <DocumentAutofillPanel
              citizenId={citizenId}
              aadhaarOnly={false}
              fixedDocType="income_certificate"
              persistOcrDraft={false}
              onApplyFields={(fields) => {
                if (fields.annual_income !== null && fields.annual_income !== undefined && fields.annual_income !== "") {
                  const amount = Number(String(fields.annual_income).replace(/[^\d.]/g, ""));
                  if (Number.isFinite(amount)) {
                    nested("financial", "annual_income", amount);
                    setFieldErrors((prev) => ({ ...prev, annual_income: undefined }));
                  }
                }
              }}
              onStageDocument={(staged) => setPendingIncomeDoc(staged)}
            />
          </section>
        );

      case 4:
        return (
          <section className="space-y-4">
            <div className="border-b border-line pb-3 mb-4">
              <h2 className="text-xl font-semibold text-ink">{t("profile.step4_heading", "Step 4 — Social & Special Categories")}</h2>
              <p className="text-xs text-ink-soft">{t("profile.step4_desc", "Reservation, category, and disability benefits.")}</p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5">
              <Select
                id="wizard-social-category"
                label={t("profile.social_cat_caste", "Social Category / Caste Group")}
                value={draft.demographic?.social_category || ""}
                onChange={(e) => nested("demographic", "social_category", e.target.value)}
              >
                <option value="">{t("profile.select_social_cat", "Select Social Category")}</option>
                {SOCIAL_CATEGORIES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </Select>

              {draft.demographic?.social_category === "OTHER" && (
                <Input
                  id="wizard-social-category-other"
                  label={t("profile.specify_social_cat", "Specify Social Category")}
                  placeholder={t("profile.specify_social_placeholder", "Enter social category name")}
                  value={draft.demographic?.other_social_category || ""}
                  onChange={(e) => nested("demographic", "other_social_category", e.target.value)}
                />
              )}

              <Select
                id="wizard-marital-status"
                label={t("profile.marital_status", "Marital Status")}
                value={draft.demographic?.marital_status || ""}
                onChange={(e) => nested("demographic", "marital_status", e.target.value)}
              >
                <option value="">{t("profile.select_marital", "Select Marital Status")}</option>
                {MARITAL_STATUS_OPTIONS.map((m) => (
                  <option key={m.value} value={m.value}>
                    {t(`marital.${m.value}`, m.label)}
                  </option>
                ))}
              </Select>

              <Select
                id="wizard-disability-status"
                label={t("profile.disability_status", "Disability Status")}
                value={draft.demographic?.disability_status || "NONE"}
                onChange={(e) => nested("demographic", "disability_status", e.target.value)}
              >
                {DISABILITY_STATUS_OPTIONS.map((d) => (
                  <option key={d.value} value={d.value}>
                    {valueLabel(d.value, t)}
                  </option>
                ))}
              </Select>
            </div>

            <DocumentAutofillPanel
              citizenId={citizenId}
              aadhaarOnly={false}
              fixedDocType="caste_certificate"
              persistOcrDraft={false}
              onApplyFields={(fields) => {
                const category = String(fields.social_category || "").trim().toUpperCase();
                const normalizedCategory = category === "GEN" || category === "GENERAL"
                  ? "OPEN"
                  : category;
                if (SOCIAL_CATEGORIES.some((option) => option.value === normalizedCategory)) {
                  nested("demographic", "social_category", normalizedCategory);
                }
              }}
              onStageDocument={(staged) => setPendingCasteDoc(staged)}
            />

            {draft.demographic?.disability_status !== "NONE" && (
              <div className="mt-4 p-4 border border-line rounded-md bg-paper space-y-4">
                <h3 className="text-sm font-semibold text-ink">{t("profile.disability_details", "Disability Details (Divyangjan)")}</h3>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-x-4">
                  <Select
                    id="wizard-disability-type"
                    label={t("profile.disability_type", "Disability Type")}
                    value={draft.demographic?.disability_type || ""}
                    onChange={(e) => nested("demographic", "disability_type", e.target.value)}
                  >
                    <option value="">{t("profile.select_disability_type", "Select Disability Type")}</option>
                    {DISABILITY_TYPE_OPTIONS.map((dt) => (
                      <option key={dt.value} value={dt.value}>
                        {dt.label}
                      </option>
                    ))}
                  </Select>

                  <Input
                    id="wizard-disability-pct"
                    label={t("profile.disability_pct", "Disability Percentage (%)")}
                    type="number"
                    min={1}
                    max={100}
                    placeholder="e.g. 45"
                    value={draft.demographic?.disability_percentage ?? ""}
                    onChange={(e) =>
                      nested(
                        "demographic",
                        "disability_percentage",
                        e.target.value === "" ? null : Number(e.target.value)
                      )
                    }
                  />

                  <Input
                    id="wizard-udid"
                    label={t("profile.udid_no", "UDID / Certificate No.")}
                    translate="no"
                    placeholder="e.g. MH1234567890"
                    value={draft.demographic?.udid_number || ""}
                    onChange={(e) => nested("demographic", "udid_number", e.target.value)}
                  />
                </div>
              </div>
            )}
          </section>
        );

      case 5:
        return (
          <section className="space-y-6">
            <div className="border-b border-line pb-3 mb-4">
              <h2 className="text-xl font-semibold text-ink">{t("profile.step5_heading", "Step 5 — Address & Location")}</h2>
              <p className="text-xs text-ink-soft">
                {t("profile.step5_desc", "Permanent domicile and current communication addresses.")}
              </p>
            </div>

            {/* Permanent Address */}
            <div className="p-4 bg-white border border-line rounded-md space-y-4">
              <h3 className="text-sm font-semibold text-ink border-b border-line pb-2">
                {t("profile.perm_address_title", "A. Permanent Address (Domicile)")}
              </h3>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5">
                <Input
                  id="perm-addr-1"
                  label={t("profile.addr_line1", "Address Line 1 (House No. / Street)")}
                  translate="no"
                  placeholder="e.g. Flat 101, Shivneri Heights"
                  value={draft.location?.address_line_1 || ""}
                  onChange={(e) => nested("location", "address_line_1", e.target.value)}
                />
                <Input
                  id="perm-addr-2"
                  label={t("profile.addr_line2", "Address Line 2 (Landmark / Area)")}
                  translate="no"
                  placeholder="e.g. Near Ganpati Temple"
                  value={draft.location?.address_line_2 || ""}
                  onChange={(e) => nested("location", "address_line_2", e.target.value)}
                />
                <Select
                  id="perm-state"
                  label={t("profile.perm_state", "Permanent State")}
                  translate="no"
                  value={draft.location?.state || ""}
                  onChange={(e) => {
                    const newState = e.target.value;
                    setDraft((cur) => ({
                      ...cur,
                      location: {
                        ...(cur.location || {}),
                        state: newState,
                        district: "", // reset district on state switch
                      },
                    }));
                  }}
                >
                  <option value="">Select State</option>
                  {INDIAN_STATES.map((st) => (
                    <option key={st} value={st}>
                      {st}
                    </option>
                  ))}
                </Select>

                {INDIAN_STATES_DISTRICTS[draft.location?.state]?.length > 0 ? (
                  <Select
                    id="perm-district"
                    label="District"
                    value={draft.location?.district || ""}
                    onChange={(e) => nested("location", "district", e.target.value)}
                  >
                    <option value="">Select District</option>
                    {INDIAN_STATES_DISTRICTS[draft.location?.state].map((dst) => (
                      <option key={dst} value={dst}>
                        {dst}
                      </option>
                    ))}
                  </Select>
                ) : (
                  <Input
                    id="perm-district-text"
                    label={t("profile.district", "District")}
                    translate="no"
                    placeholder="Enter district name"
                    value={draft.location?.district || ""}
                    onChange={(e) => nested("location", "district", e.target.value)}
                  />
                )}

                <Input
                  id="perm-city"
                  label={t("profile.village_town_city", "Village / Town / City")}
                  translate="no"
                  placeholder="e.g. Pune / Baramati"
                  value={draft.location?.village_city || ""}
                  onChange={(e) => nested("location", "village_city", e.target.value)}
                />

                <Input
                  id="perm-pincode"
                  label={t("profile.pincode_6", "PIN Code (6 digits)")}
                  type="tel"
                  maxLength={6}
                  translate="no"
                  placeholder="e.g. 411005"
                  value={draft.location?.pincode || ""}
                  error={translateValidationError(fieldErrors?.pincode, t)}
                  onChange={(e) => {
                    const val = e.target.value.replace(/\D/g, "").slice(0, 6);
                    nested("location", "pincode", val);
                    onFieldChange("pincode", validatePincode, val);
                  }}
                />

                <Select
                  id="perm-area-type"
                  label={t("profile.area_type", "Area Type")}
                  value={draft.location?.area_type || "URBAN"}
                  onChange={(e) => nested("location", "area_type", e.target.value)}
                >
                  {AREA_TYPE_OPTIONS.map((a) => (
                    <option key={a.value} value={a.value}>
                      {valueLabel(a.value, t)}
                    </option>
                  ))}
                </Select>
              </div>
            </div>

            {/* Same as Permanent Checkbox */}
            <div className="p-3 bg-paper border border-line rounded-md flex items-center gap-3">
              <input
                id="same-as-perm"
                type="checkbox"
                className="w-4 h-4 accent-accent-ink cursor-pointer"
                checked={Boolean(draft.location?.same_as_permanent)}
                onChange={(e) => {
                  const checked = e.target.checked;
                  nested("location", "same_as_permanent", checked);
                }}
              />
              <label htmlFor="same-as-perm" className="text-sm font-medium text-ink cursor-pointer">
                Current address is same as permanent address
              </label>
            </div>

            {/* Current Address (if different) */}
            {!draft.location?.same_as_permanent && (
              <div className="p-4 bg-white border border-line rounded-md space-y-4">
                <h3 className="text-sm font-semibold text-ink border-b border-line pb-2">
                  B. Current Address (Communication)
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5">
                  <Input
                    id="curr-addr-1"
                    label="Address Line 1"
                    placeholder="e.g. Hostel / Room No."
                    value={draft.location?.current_address?.address_line_1 || ""}
                    onChange={(e) => nestedCurrentAddress("address_line_1", e.target.value)}
                  />
                  <Input
                    id="curr-addr-2"
                    label="Address Line 2"
                    placeholder="e.g. Area / Landmark"
                    value={draft.location?.current_address?.address_line_2 || ""}
                    onChange={(e) => nestedCurrentAddress("address_line_2", e.target.value)}
                  />
                  <Select
                    id="curr-state"
                    label="Current State"
                    value={draft.location?.current_address?.state || ""}
                    onChange={(e) => {
                      const newState = e.target.value;
                      setDraft((cur) => ({
                        ...cur,
                        location: {
                          ...(cur.location || {}),
                          current_address: {
                            ...(cur.location?.current_address || {}),
                            state: newState,
                            district: "",
                          },
                        },
                      }));
                    }}
                  >
                    <option value="">Select State</option>
                    {INDIAN_STATES.map((st) => (
                      <option key={st} value={st}>
                        {st}
                      </option>
                    ))}
                  </Select>

                  {INDIAN_STATES_DISTRICTS[draft.location?.current_address?.state]?.length > 0 ? (
                    <Select
                      id="curr-district"
                      label="Current District"
                      value={draft.location?.current_address?.district || ""}
                      onChange={(e) => nestedCurrentAddress("district", e.target.value)}
                    >
                      <option value="">Select District</option>
                      {INDIAN_STATES_DISTRICTS[draft.location?.current_address?.state].map((dst) => (
                        <option key={dst} value={dst}>
                          {dst}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    <Input
                      id="curr-district-text"
                      label="Current District"
                      value={draft.location?.current_address?.district || ""}
                      onChange={(e) => nestedCurrentAddress("district", e.target.value)}
                    />
                  )}

                  <Input
                    id="curr-city"
                    label={t("profile.curr_city", "Current City / Town")}
                    translate="no"
                    placeholder="e.g. Mumbai / Pune"
                    value={draft.location?.current_address?.village_city || ""}
                    onChange={(e) => nestedCurrentAddress("village_city", e.target.value)}
                  />

                  <Input
                    id="curr-pincode"
                    label={t("profile.curr_pincode_6", "Current PIN Code (6 digits)")}
                    type="tel"
                    maxLength={6}
                    translate="no"
                    placeholder="e.g. 400001"
                    value={draft.location?.current_address?.pincode || ""}
                    error={translateValidationError(fieldErrors?.current_pincode, t)}
                    onChange={(e) => {
                      const val = e.target.value.replace(/\D/g, "").slice(0, 6);
                      nestedCurrentAddress("pincode", val);
                      onFieldChange("current_pincode", validatePincode, val);
                    }}
                  />

                  <Select
                    id="curr-area-type"
                    label={t("profile.area_type", "Area Type")}
                    value={draft.location?.current_address?.area_type || "URBAN"}
                    onChange={(e) => nestedCurrentAddress("area_type", e.target.value)}
                  >
                    {AREA_TYPE_OPTIONS.map((a) => (
                      <option key={a.value} value={a.value}>
                        {valueLabel(a.value, t)}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>
            )}
          </section>
        );

      case 6:
        return (
          <section className="space-y-4">
            <div className="border-b border-line pb-3 mb-4">
              <h2 className="text-xl font-semibold text-ink">{t("profile.step6_heading", "Step 6 — Additional & Category Specifics")}</h2>
              <p className="text-xs text-ink-soft">
                {t("profile.step6_desc", "Contextual details based on your selected profile roles (Student, Farmer, Business, etc.).")}
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5">
              <Input
                id="wizard-occupation"
                label={t("profile.general_occupation", "General Occupation / Designation")}
                placeholder={placeholders.occupation || "e.g. Software Engineer / Farming / Student"}
                value={draft.demographic?.occupation || ""}
                onChange={(e) => nested("demographic", "occupation", e.target.value)}
              >
              </Input>
            </div>

            {isStudent && (
              <div className="p-4 border border-line rounded-md bg-paper space-y-3">
                <h3 className="text-sm font-semibold text-ink">{t("profile.student_specifics", "Student Specifics")}</h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-x-4">
                  <Select
                    id="wizard-hostel"
                    label={t("profile.accommodation_type", "Accommodation Type")}
                    value={draft.demographic?.student_hostel_status || ""}
                    onChange={(e) => nested("demographic", "student_hostel_status", e.target.value)}
                  >
                    <option value="">{t("profile.select_accommodation", "Select Accommodation")}</option>
                    <option value="DAY_SCHOLAR">{t("profile.day_scholar", "Day Scholar")}</option>
                    <option value="GOVERNMENT_HOSTEL">{t("profile.govt_hostel", "Government Hostel")}</option>
                    <option value="PRIVATE_HOSTEL_RENT">{t("profile.private_hostel", "Private Hostel / PG")}</option>
                  </Select>

                  <Select
                    id="wizard-admission-quota"
                    label={t("profile.admission_quota", "Admission Category / Quota")}
                    value={draft.demographic?.student_admission_quota || ""}
                    onChange={(e) => nested("demographic", "student_admission_quota", e.target.value)}
                  >
                    <option value="">{t("profile.select_quota", "Select Admission Quota")}</option>
                    <option value="CAP_ROUND_MERIT">{t("profile.quota_cap", "CAP Round / Government Merit")}</option>
                    <option value="MANAGEMENT_QUOTA">{t("profile.quota_mgmt", "Management Quota")}</option>
                    <option value="SPORTS_QUOTA">{t("profile.quota_sports", "Sports / Special Quota")}</option>
                  </Select>
                </div>
              </div>
            )}

            {isFarmer && (
              <div className="p-4 border border-line rounded-md bg-paper space-y-3">
                <h3 className="text-sm font-semibold text-ink">{t("profile.farmer_specifics", "Farmer Specifics")}</h3>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-x-4">
                  <Select
                    id="wizard-farmer-cat"
                    label={t("profile.farmer_category", "Farmer Category")}
                    value={draft.demographic?.farmer_category || ""}
                    onChange={(e) => nested("demographic", "farmer_category", e.target.value)}
                  >
                    <option value="">{t("profile.select_category", "Select Category")}</option>
                    <option value="MARGINAL">{t("profile.farmer_marginal", "Marginal (Under 1 Hectare)")}</option>
                    <option value="SMALL">{t("profile.farmer_small", "Small (1 - 2 Hectares)")}</option>
                    <option value="SEMI_MEDIUM">{t("profile.farmer_semi_med", "Semi-Medium (2 - 4 Hectares)")}</option>
                    <option value="LARGE">{t("profile.farmer_large", "Large (Above 4 Hectares)")}</option>
                  </Select>

                  <Select
                    id="wizard-irrigation"
                    label={t("profile.irrigation_type", "Irrigation Type")}
                    value={draft.demographic?.farmer_irrigation_type || ""}
                    onChange={(e) => nested("demographic", "farmer_irrigation_type", e.target.value)}
                  >
                    <option value="">{t("profile.select_irrigation", "Select Irrigation")}</option>
                    <option value="IRRIGATED">{t("profile.irrigated", "Well / Canal Irrigated")}</option>
                    <option value="DRIP_SPRINKLER">{t("profile.drip_sprinkler", "Drip / Sprinkler")}</option>
                    <option value="RAIN_FED">{t("profile.rain_fed", "Rain-fed (Dryland)")}</option>
                  </Select>

                  <Input
                    id="wizard-crops"
                    label={t("profile.major_crops", "Major Crops Grown")}
                    placeholder="e.g. Cotton, Soyabean, Sugarcane"
                    value={draft.demographic?.farmer_crop_types || ""}
                    onChange={(e) => nested("demographic", "farmer_crop_types", e.target.value)}
                  />
                </div>
              </div>
            )}

            {isBusiness && (
              <div className="p-4 border border-line rounded-md bg-paper space-y-3">
                <h3 className="text-sm font-semibold text-ink">{t("profile.business_specifics", "Business & Enterprise Details")}</h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-x-4">
                  <Input
                    id="wizard-biz-nature"
                    label={t("profile.business_nature", "Nature of Business")}
                    placeholder="e.g. Retail Trading / Food Processing"
                    value={draft.demographic?.business_nature || ""}
                    onChange={(e) => nested("demographic", "business_nature", e.target.value)}
                  />
                  <Select
                    id="wizard-msme"
                    label={t("profile.msme_registered", "Udyam / MSME Registered")}
                    value={String(draft.demographic?.business_msme_registered)}
                    onChange={(e) =>
                      nested("demographic", "business_msme_registered", e.target.value === "true")
                    }
                  >
                    <option value="false">{t("common.no", "No")}</option>
                    <option value="true">{t("profile.yes_udyam", "Yes (Udyam Registered)")}</option>
                  </Select>
                </div>
              </div>
            )}

            {isEmployee && (
              <div className="p-4 border border-line rounded-md bg-paper space-y-3">
                <h3 className="text-sm font-semibold text-ink">{t("profile.emp_sector_heading", "Employment Sector")}</h3>
                <Select
                  id="wizard-emp-sector"
                  label={t("profile.sector_label", "Sector")}
                  value={draft.demographic?.employee_sector || ""}
                  onChange={(e) => nested("demographic", "employee_sector", e.target.value)}
                >
                  <option value="">{t("profile.select_sector", "Select Sector")}</option>
                  <option value="GOVERNMENT">{t("profile.sector_govt", "State / Central Government")}</option>
                  <option value="PSU">{t("profile.sector_psu", "Public Sector Undertaking (PSU)")}</option>
                  <option value="PRIVATE_ORG">{t("profile.sector_private", "Organized Private Sector")}</option>
                  <option value="UNORGANIZED">{t("profile.sector_unorg", "Unorganized / Contractual")}</option>
                </Select>
              </div>
            )}
          </section>
        );

      case 7:
        return (
          <section className="space-y-6">
            <div className="border-b border-line pb-3 mb-2">
              <h2 className="text-xl font-semibold text-ink">{t("profile.step7_heading", "Step 7 — Review & Submit Profile")}</h2>
              <p className="text-xs text-ink-soft">
                {t("profile.step7_desc", "Verify all information before final submission. Click “Edit” on any section to make changes.")}
              </p>
            </div>

            {/* Section 1 Review */}
            <Section title={t("profile.rev_sec1", "1. Basic Information")} onEdit={() => setCurrentStep(1)}>
              <Row
                label={t("profile.full_name", "Full Name")}
                value={buildFullName(draft.firstName, draft.middleName, draft.lastName)}
                notranslate
              />
              <Row label={t("profile.dob", "Date of Birth")} value={`${draft.date_of_birth} (${t("reg.age_prefix", "Age:")} ${age ?? "—"})`} notranslate />
              <Row label={t("profile.gender", "Gender")} value={draft.gender ? valueLabel(draft.gender, t) : t("common.not_provided", "Not provided")} />
              <Row
                label={t("profile.primary_category_short", "Primary Category")}
                value={draft.citizen_type ? valueLabel(draft.citizen_type, t) : t("common.not_provided", "Not provided")}
              />
              <Row
                label={t("profile.profile_types_label", "Profile Types")}
                value={
                  draft.profile_types?.length > 0
                    ? draft.profile_types
                        .map((pt) => valueLabel(pt, t))
                        .join(", ")
                    : valueLabel("GEN", t)
                }
              />
              <Row label={t("profile.mobile", "Mobile Number")} value={draft.mobile_number} notranslate />
              <Row label={t("profile.email", "Registered Email")} value={authenticatedEmail || draft.email_id} notranslate />
            </Section>

            {/* Section 2 Review */}
            <Section title={t("profile.rev_sec2", "2. Education Qualifications")} onEdit={() => setCurrentStep(2)}>
              {educationRecords.length === 0 ? (
                <p className="text-xs text-ink-soft py-2">{t("profile.no_edu_added", "No education records added.")}</p>
              ) : (
                educationRecords.map((r, i) => (
                  <EducationRecordRows
                    key={r.record_id || r._tempId || i}
                    record={r}
                    index={i}
                    showHeading={educationRecords.length > 1}
                  />
                ))
              )}
            </Section>

            {/* Section 3 Review */}
            <Section title={t("profile.rev_sec3", "3. Family & Income")} onEdit={() => setCurrentStep(3)}>
              <Row
                label={t("profile.annual_income_label", "Annual Family Income")}
                value={
                  draft.financial?.annual_income !== null && draft.financial?.annual_income !== undefined
                    ? `₹${Number(draft.financial.annual_income).toLocaleString("en-IN")}`
                    : t("common.not_provided", "Not provided")
                }
                notranslate
              />
              <Row
                label={t("profile.employment_status", "Employment Status")}
                value={draft.financial?.employment_status ? valueLabel(draft.financial.employment_status, t) : t("common.not_provided", "Not provided")}
              />
              <Row
                label={t("profile.income_source", "Income Source")}
                value={formatOption(INCOME_SOURCE_OPTIONS, draft.financial?.income_source, t)}
              />
              <Row
                label={t("profile.poverty_cat_short", "Poverty Category")}
                value={draft.financial?.poverty_category ? valueLabel(draft.financial.poverty_category, t) : t("common.not_provided", "Not provided")}
              />
              <Row label={t("profile.family_members_label", "Family Members")} value={draft.demographic?.family_size} />
              <Row
                label={t("profile.land_holding_short", "Land Holding")}
                value={
                  draft.financial?.land_holding_size !== null && draft.financial?.land_holding_size !== undefined
                    ? `${draft.financial.land_holding_size} ${t("profile.hectares", "Hectares")}`
                    : t("val_label.NONE", "None")
                }
              />
              <Row label={t("profile.bpl_holder", "BPL Card Holder")} value={draft.financial?.is_bpl_card_holder ? t("common.yes", "Yes") : t("common.no", "No")} />
              <Row
                label={t("profile.tax_payer", "Income Tax Payer")}
                value={draft.financial?.is_income_tax_payer ? t("common.yes", "Yes") : t("common.no", "No")}
              />
            </Section>

            {/* Section 4 Review */}
            <Section title={t("profile.rev_sec4", "4. Social & Special Status")} onEdit={() => setCurrentStep(4)}>
              <Row
                label={t("profile.social_category", "Social Category")}
                value={
                  draft.demographic?.social_category === "OTHER"
                    ? `${t("val_label.OTHER", "Other")} (${draft.demographic?.other_social_category || t("common.not_provided", "Not specified")})`
                    : formatOption(SOCIAL_CATEGORIES, draft.demographic?.social_category, t)
                }
              />
              <Row
                label={t("profile.marital_status", "Marital Status")}
                value={formatOption(MARITAL_STATUS_OPTIONS, draft.demographic?.marital_status, t)}
              />
              <Row
                label={t("profile.disability_status", "Disability Status")}
                value={draft.demographic?.disability_status ? valueLabel(draft.demographic.disability_status, t) : formatOption(DISABILITY_STATUS_OPTIONS, draft.demographic?.disability_status, t)}
              />
              {draft.demographic?.disability_status !== "NONE" && (
                <>
                  <Row
                    label={t("profile.disability_type", "Disability Type")}
                    value={formatOption(DISABILITY_TYPE_OPTIONS, draft.demographic?.disability_type, t)}
                  />
                  <Row
                    label={t("profile.disability_pct_short", "Disability Percentage")}
                    value={
                      draft.demographic?.disability_percentage
                        ? `${draft.demographic.disability_percentage}%`
                        : t("common.not_provided", "Not provided")
                    }
                  />
                  <Row label={t("profile.udid_short", "UDID Number")} value={draft.demographic?.udid_number} notranslate />
                </>
              )}
            </Section>

            {/* Section 5 Review */}
            <Section title={t("profile.rev_sec5", "5. Address & Location")} onEdit={() => setCurrentStep(5)}>
              <LocationRows loc={draft.location} isReview />
            </Section>

            {/* Section 6 Review */}
            <Section title={t("profile.rev_sec6", "6. Specifics")} onEdit={() => setCurrentStep(6)}>
              <Row label={t("reg.occupation", "Occupation")} value={draft.demographic?.occupation} />
              {isStudent && (
                <>
                  <Row label={t("profile.accommodation_short", "Accommodation")} value={draft.demographic?.student_hostel_status} />
                  <Row label={t("profile.admission_quota_short", "Admission Quota")} value={draft.demographic?.student_admission_quota} />
                </>
              )}
              {isFarmer && (
                <>
                  <Row label={t("profile.farmer_category", "Farmer Category")} value={draft.demographic?.farmer_category} />
                  <Row label={t("profile.irrigation_short", "Irrigation")} value={draft.demographic?.farmer_irrigation_type} />
                  <Row label={t("profile.crops_short", "Crops")} value={draft.demographic?.farmer_crop_types} />
                </>
              )}
              {isBusiness && (
                <>
                  <Row label={t("profile.business_nature", "Business Nature")} value={draft.demographic?.business_nature} />
                  <Row
                    label={t("profile.msme_short", "MSME Registered")}
                    value={draft.demographic?.business_msme_registered ? t("common.yes", "Yes") : t("common.no", "No")}
                  />
                </>
              )}
            </Section>
          </section>
        );

      default:
        return null;
    }
  };

  // -------------------------------------------------------------------------
  // Main Return
  // -------------------------------------------------------------------------
  return (
    <div className="max-w-4xl mx-auto pb-16">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 mb-6 border-b border-line pb-4">
        <div>
          <h1 className="text-2xl sm:text-3xl font-display font-semibold text-ink">
            {editing || status === "needs-profile"
              ? t("profile.title_wizard", "Citizen Profile Wizard")
              : t("profile.title_view", "My Profile")}
          </h1>
          <p className="text-xs sm:text-sm text-ink-soft mb-0">
            {editing || status === "needs-profile"
              ? t("profile.subtitle_wizard", "Complete your 7-step profile to unlock and apply for government welfare schemes & scholarships.")
              : t("profile.subtitle_view", "Canonical profile record for eligibility evaluation and scheme applications.")}
          </p>
        </div>

        <div className="flex items-center gap-2">
          {!editing && status !== "needs-profile" ? (
            <>
              <Button to="/check-eligibility" size="sm">
                {t("nav.check_eligibility", "Check Eligibility")}
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => startEditingStep(1)}
              >
                {t("profile.edit_profile", "Edit Profile")}
              </Button>
            </>
          ) : (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                if (status === "needs-profile") {
                  navigate("/");
                } else {
                  setDraft(initProfileState(citizen, authenticatedEmail));
                  setEditing(false);
                }
              }}
            >
              {status === "needs-profile" ? t("profile.exit", "Exit") : t("profile.view_profile", "View Profile")}
            </Button>
          )}
        </div>
      </div>

      {/* Notifications */}
      {error && (
        <div className="mb-6">
          <ErrorState title={t("profile.notice_title", "Notice")} message={error} />
        </div>
      )}
      {saveSuccessMsg && (
        <div className="mb-6 p-3 bg-ok-tint text-ok-ink text-sm rounded border border-ok/30 flex items-center gap-2">
          <span>✓</span> {saveSuccessMsg}
        </div>
      )}

      {/* WIZARD MODE */}
      {editing || status === "needs-profile" ? (
        <div className="space-y-6">
          {/* Progress Indicator Bar */}
          <div className="bg-white border border-line rounded-md p-4 shadow-xs">
            <div className="flex items-center justify-between text-xs font-semibold text-ink mb-2">
              <span>
                {t("profile.wizard_step_of", "Step {current} of {total}:", { current: currentStep, total: WIZARD_STEPS.length })}{" "}
                {t(STEP_TITLE_KEYS[currentStep] || "profile.step_basic", WIZARD_STEPS[currentStep - 1].name)}
              </span>
              <span>{t("profile.wizard_pct_completed", "{pct}% Completed", { pct: Math.round((currentStep / WIZARD_STEPS.length) * 100) })}</span>
            </div>
            <div className="w-full bg-paper rounded-full h-2 overflow-hidden mb-4">
              <div
                className="bg-accent-ink h-full transition-all duration-300"
                style={{ width: `${(currentStep / WIZARD_STEPS.length) * 100}%` }}
              />
            </div>

            {/* Stepper Dots/Tabs */}
            <div className="grid grid-cols-7 gap-1 sm:gap-2">
              {WIZARD_STEPS.map((step) => {
                const isActive = step.id === currentStep;
                const isPassed = step.id < currentStep;
                return (
                  <button
                    key={step.id}
                    type="button"
                    onClick={() => {
                      if (validateCurrentStep(currentStep) || isPassed) {
                        setCurrentStep(step.id);
                        window.scrollTo({ top: 0, behavior: "smooth" });
                      }
                    }}
                    className={`py-2 px-1 text-center rounded text-[11px] sm:text-xs font-medium transition-all ${
                      isActive
                        ? "bg-accent-tint text-accent-ink border border-accent font-semibold shadow-xs"
                        : isPassed
                        ? "bg-paper text-ink hover:bg-line/40 cursor-pointer"
                        : "text-ink-soft/60 cursor-default"
                    }`}
                  >
                    <span className="block font-mono text-[10px]">{step.id}</span>
                    <span className="hidden md:inline truncate block">{t(STEP_TITLE_KEYS[step.id] || "profile.step_basic", step.name)}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Step Form Card */}
          <Card className="p-6">{renderStepContent()}</Card>

          {/* Navigation Controls */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-4 border-t border-line">
            <Button
              type="button"
              variant="secondary"
              onClick={handlePrevStep}
              disabled={currentStep === 1 || savingDraft || submitting}
            >
              {t("profile.prev_step", "← Previous Step")}
            </Button>

            <div className="flex items-center gap-3">
              <Button
                type="button"
                variant="secondary"
                onClick={handleSaveDraft}
                disabled={savingDraft || submitting}
              >
                {savingDraft ? t("profile.saving_draft", "Saving Draft...") : t("profile.save_draft", "Save Draft")}
              </Button>

              {currentStep < 7 ? (
              <Button
                type="button"
                onClick={handleNextStep}
                disabled={savingDraft || submitting || savingStep}
              >
                {savingStep ? "Saving... →" : "Next Step →"}
              </Button>
              ) : (
                <Button
                  type="button"
                  onClick={handleSubmitProfile}
                  disabled={savingDraft || submitting}
                >
                  {submitting ? t("profile.submitting_profile", "Submitting Profile...") : t("profile.submit_profile", "Submit Profile ✓")}
                </Button>
              )}
            </div>
          </div>
        </div>
      ) : (
        /* READ-ONLY VIEW MODE */
        <div className="space-y-7">
          {savedAnswers && formSections && formSections.length > 0 && (
            <section>
              <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
                <h2 className="text-lg font-semibold mb-0">{t("profile.elig_form_answers", "Eligibility Form Answers")}</h2>
                <Button to="/check-eligibility?edit=1" size="sm" variant="secondary">
                  {t("profile.review_edit_answers", "Review & Edit Answers")}
                </Button>
              </div>
              <Card>
                {formSections.map((section) => {
                  const answered = section.questions.filter(
                    (q) => savedAnswers[q.question_code] !== undefined
                  );
                  if (answered.length === 0) return null;
                  return (
                    <div key={section.section_id} className="mb-4 last:mb-0">
                      <h3 className="text-sm font-semibold text-accent-ink mb-2">
                        {section.section_name}
                      </h3>
                      <dl className="divide-y divide-line">
                        {answered.map((q) => (
                          <Row
                            key={q.question_id}
                            label={q.question_text}
                            value={formatAnswer(savedAnswers[q.question_code], t)}
                          />
                        ))}
                      </dl>
                    </div>
                  );
                })}
              </Card>
            </section>
          )}

          {/* Basic Personal Details */}
          <Section
            title={t("profile.personal_identity", "Personal & Identity")}
            onEdit={() => startEditingStep(1)}
          >
            <Row label={t("profile.full_name", "Full Name")} value={citizen.full_name} notranslate />
            <Row
              label={t("profile.dob", "Date of Birth")}
              value={`${citizen.date_of_birth} (${t("reg.age_prefix", "Age:")} ${calculateAge(citizen.date_of_birth) ?? "—"})`}
              notranslate
            />
            <Row label={t("profile.gender", "Gender")} value={citizen.gender ? valueLabel(citizen.gender, t) : formatOption(GENDER_OPTIONS, citizen.gender, t)} />
            <Row
              label={t("profile.citizen_category_label", "Citizen Category")}
              value={citizen.citizen_type ? valueLabel(citizen.citizen_type, t) : formatOption(CITIZEN_TYPE_OPTIONS, citizen.citizen_type, t)}
            />
            <Row
              label={t("profile.profile_types_label", "Profile Types")}
              value={citizen.profile_types
                ?.map((pt) => valueLabel(pt, t))
                .join(", ")}
            />
            <Row label={t("profile.mobile_short", "Mobile")} value={citizen.mobile_number} notranslate />
            <Row label={t("profile.email", "Registered Email")} value={authenticatedEmail || citizen.email_id} notranslate />
          </Section>

          {/* Education Records */}
          <Section
            title={t("profile.edu_qualifications", "Education Qualifications")}
            onEdit={() => startEditingStep(2)}
          >
            {educationRecords.length === 0 ? (
              <p className="text-xs text-ink-soft py-2">{t("profile.no_edu_records_file", "No education records on file.")}</p>
            ) : (
              educationRecords.map((r, i) => (
                <EducationRecordRows
                  key={r.record_id || r._tempId || i}
                  record={r}
                  index={i}
                  showHeading={educationRecords.length > 1}
                />
              ))
            )}
          </Section>

          {/* Financial Details */}
          <Section
            title={t("profile.financial_household", "Financial & Household")}
            onEdit={() => startEditingStep(3)}
          >
            <Row
              label={t("profile.annual_income_label", "Annual Family Income")}
              value={
                citizen.financial?.annual_income !== null && citizen.financial?.annual_income !== undefined
                  ? `₹${Number(citizen.financial.annual_income).toLocaleString("en-IN")}`
                  : null
              }
              notranslate
            />
            <Row
              label={t("profile.employment_status", "Employment Status")}
              value={citizen.financial?.employment_status ? valueLabel(citizen.financial.employment_status, t) : formatOption(EMPLOYMENT_STATUS_OPTIONS, citizen.financial?.employment_status, t)}
            />
            <Row
              label={t("profile.income_source", "Income Source")}
              value={formatOption(INCOME_SOURCE_OPTIONS, citizen.financial?.income_source, t)}
            />
            <Row
              label={t("profile.poverty_cat_short", "Poverty Category")}
              value={citizen.financial?.poverty_category ? valueLabel(citizen.financial.poverty_category, t) : formatOption(POVERTY_CATEGORY_OPTIONS, citizen.financial?.poverty_category, t)}
            />
            <Row label={t("reg.family_size", "Family Size")} value={citizen.demographic?.family_size} />
            <Row
              label={t("profile.land_holding_short", "Land Holding")}
              value={
                citizen.financial?.land_holding_size !== null &&
                citizen.financial?.land_holding_size !== undefined
                  ? `${citizen.financial.land_holding_size} ${t("profile.hectares", "Hectares")}`
                  : null
              }
            />
            <Row
              label={t("profile.bpl_holder", "BPL Card Holder")}
              value={citizen.financial?.is_bpl_card_holder ? t("common.yes", "Yes") : t("common.no", "No")}
            />
            <Row
              label={t("profile.tax_payer", "Income Tax Payer")}
              value={citizen.financial?.is_income_tax_payer ? t("common.yes", "Yes") : t("common.no", "No")}
            />
          </Section>

          {/* Social Details */}
          <Section
            title={t("profile.social_special", "Social & Special Categories")}
            onEdit={() => startEditingStep(4)}
          >
            <Row
              label={t("profile.social_category", "Social Category")}
              value={
                citizen.demographic?.social_category === "OTHER"
                  ? `${t("val_label.OTHER", "Other")} (${citizen.demographic?.type_specific_metadata?.other_social_category || t("common.not_provided", "Not specified")})`
                  : formatOption(SOCIAL_CATEGORIES, citizen.demographic?.social_category, t)
              }
            />
            <Row
              label={t("profile.marital_status", "Marital Status")}
              value={formatOption(MARITAL_STATUS_OPTIONS, citizen.demographic?.marital_status, t)}
            />
            <Row
              label={t("profile.disability_status", "Disability Status")}
              value={citizen.demographic?.disability_status ? valueLabel(citizen.demographic.disability_status, t) : formatOption(DISABILITY_STATUS_OPTIONS, citizen.demographic?.disability_status, t)}
            />
            <Row label={t("profile.disability_type", "Disability Type")} value={citizen.demographic?.type_specific_metadata?.disability_type} />
            <Row
              label={t("profile.disability_pct_short", "Disability Percentage")}
              value={
                citizen.demographic?.type_specific_metadata?.disability_percentage
                  ? `${citizen.demographic.type_specific_metadata.disability_percentage}%`
                  : null
              }
            />
            <Row label={t("profile.udid_short", "UDID Number")} value={citizen.demographic?.type_specific_metadata?.udid_number} notranslate />
          </Section>

          {/* Address & Location */}
          <Section
            title={t("profile.address_location", "Address & Location")}
            onEdit={() => startEditingStep(5)}
          >
            <LocationRows loc={citizen.location} />
          </Section>
        </div>
      )}
    </div>
  );
}
