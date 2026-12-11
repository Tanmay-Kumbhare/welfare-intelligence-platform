const DRAFT_KEY = "vidyasetu.ocr_autofill_draft";

export function getOcrAutofillDraft() {
  try {
    const raw = window.localStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * Merge newly extracted fields into the stored OCR draft using confidence ranking:
 * higher-confidence values replace lower-confidence ones, while non-empty fields
 * fill any previously missing slots.
 */
export function mergeOcrAutofillDraft({
  docType,
  filename,
  confidence = 0.75,
  fields = {},
  marksheetData = null,
}) {
  const existing = getOcrAutofillDraft() || {
    fields: {},
    fieldConfidence: {},
    documents: [],
    marksheetData: null,
  };

  const nextFields = { ...(existing.fields || {}) };
  const nextConf = { ...(existing.fieldConfidence || {}) };

  Object.entries(fields || {}).forEach(([key, val]) => {
    if (val === null || val === undefined || val === "") return;
    const prevConf = nextConf[key] ?? -1;
    if (nextFields[key] === undefined || nextFields[key] === "" || confidence >= prevConf) {
      nextFields[key] = val;
      nextConf[key] = confidence;
    }
  });

  const docs = (existing.documents || []).filter((d) => d.docType !== docType);
  docs.push({
    docType,
    filename,
    confidence,
    extractedAt: new Date().toISOString(),
  });

  const updated = {
    fields: nextFields,
    fieldConfidence: nextConf,
    documents: docs,
    marksheetData: marksheetData?.percentage ? marksheetData : existing.marksheetData,
  };

  try {
    window.localStorage.setItem(DRAFT_KEY, JSON.stringify(updated));
  } catch {
    // Ignore storage quota errors
  }
  return updated;
}

export function updateOcrAutofillFields(fields) {
  const existing = getOcrAutofillDraft() || {
    fields: {},
    fieldConfidence: {},
    documents: [],
    marksheetData: null,
  };
  const updated = {
    ...existing,
    fields: { ...(existing.fields || {}), ...(fields || {}) },
  };
  try {
    window.localStorage.setItem(DRAFT_KEY, JSON.stringify(updated));
  } catch {
    // Ignore
  }
  return updated;
}

export function clearOcrAutofillDraft() {
  try {
    window.localStorage.removeItem(DRAFT_KEY);
  } catch {
    // Ignore
  }
}

function normalizeEducationLevel(raw) {
  if (!raw) return "";
  const val = String(raw).trim().toUpperCase();
  if (val.includes("10") || val.includes("SSC")) return "10TH_SSC";
  if (val.includes("12") || val.includes("HSC")) return "12TH_HSC";
  if (val.includes("DIPLOMA")) return "DIPLOMA";
  if (val.includes("ITI")) return "ITI";
  if (val.includes("POST") || val.includes("MASTER") || val.includes("PG")) return "POSTGRADUATE";
  if (val.includes("GRAD") || val.includes("BACHELOR") || val.includes("UG")) return "UNDERGRADUATE";
  if (val.includes("PHD") || val.includes("DOCTOR")) return "PHD";
  return val;
}

function normalizeSocialCategory(raw) {
  if (!raw) return "";
  const val = String(raw).trim().toUpperCase();
  if (val === "GENERAL" || val === "OPEN") return "OPEN";
  if (val === "NT" || val === "VJ" || val === "VJNT") return "VJNT";
  return val;
}

export function applyOcrFieldsToProfileDraft(base, ocrFields) {
  if (!ocrFields || Object.keys(ocrFields).length === 0) return base;
  const eduLevel = normalizeEducationLevel(ocrFields.education_level);
  const socialCat = normalizeSocialCategory(ocrFields.social_category);
  return {
    ...base,
    firstName: ocrFields.first_name || base.firstName,
    middleName: ocrFields.middle_name || base.middleName,
    lastName: ocrFields.last_name || base.lastName,
    date_of_birth: ocrFields.dob || base.date_of_birth,
    gender: ocrFields.gender ? String(ocrFields.gender).trim().toUpperCase() : base.gender,
    mobile_number: ocrFields.mobile || base.mobile_number,
    demographic: {
      ...base.demographic,
      education_level: eduLevel || base.demographic.education_level,
      social_category: socialCat || base.demographic.social_category,
    },
    financial: {
      ...base.financial,
      annual_income:
        ocrFields.annual_income !== null &&
        ocrFields.annual_income !== undefined &&
        ocrFields.annual_income !== ""
          ? Number(ocrFields.annual_income)
          : base.financial.annual_income,
    },
    location: {
      ...base.location,
      address_line_1:
        ocrFields.address_line_1 || ocrFields.address || base.location.address_line_1,
      pincode: ocrFields.pincode
        ? String(ocrFields.pincode).replace(/\D/g, "").slice(0, 6)
        : base.location.pincode,
      state: ocrFields.state || base.location.state,
      district: ocrFields.district || base.location.district,
      village_city: ocrFields.village_or_city || base.location.village_city,
    },
  };
}
