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
