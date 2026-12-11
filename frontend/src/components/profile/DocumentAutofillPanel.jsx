import { useState, useRef } from "react";
import { useLanguage } from "../../i18n/LanguageContext";
import { documentService } from "../../services/api";
import { getStoredCitizenId } from "../../utils/citizenStorage";
import { mergeOcrAutofillDraft, updateOcrAutofillFields } from "../../utils/ocrAutofillStorage";

const AADHAAR_DOC = { id: "aadhaar", label: "Aadhaar Card", reqType: "IDENTITY_PROOF" };

const DOC_TYPES = [
  AADHAAR_DOC,
  { id: "marksheet_10", label: "10th Marksheet", reqType: "10TH_MARKSHEET" },
  { id: "marksheet_12", label: "12th Marksheet", reqType: "12TH_MARKSHEET" },
  { id: "income_certificate", label: "Income Certificate", reqType: "INCOME_CERTIFICATE" },
  { id: "caste_certificate", label: "Caste Certificate", reqType: "CASTE_CERTIFICATE" },
  { id: "pan", label: "PAN / Voter ID", reqType: "IDENTITY_PROOF" },
];

export const fileToBase64 = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = (err) => reject(err);
  });

export default function DocumentAutofillPanel({
  citizenId: propCitizenId = null,
  onApplyFields,
  onStageDocument,
  onDocumentUploaded,
  aadhaarOnly = true,
  fixedDocType = null,
  persistOcrDraft = true,
  defaultOpen = false,
}) {
  const { t } = useLanguage();
  const [open, setOpen] = useState(defaultOpen);
  const [selectedDocType, setSelectedDocType] = useState(fixedDocType || "aadhaar");
  const [loading, setLoading] = useState(false);
  const [savingDoc, setSavingDoc] = useState(false);
  const [error, setError] = useState("");
  const [savedNotice, setSavedNotice] = useState("");
  const [result, setResult] = useState(null);
  const [editableFields, setEditableFields] = useState({});
  const [editableMarksheet, setEditableMarksheet] = useState(null);
  const [isEditing, setIsEditing] = useState(false);
  const [uploadedFileMeta, setUploadedFileMeta] = useState(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const fileRef = useRef(null);

  const activeDocType = aadhaarOnly ? "aadhaar" : fixedDocType || selectedDocType;

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;

    setError("");
    setSavedNotice("");
    setResult(null);
    setEditableMarksheet(null);
    setIsEditing(false);
    setLoading(true);
    const previewUrl = URL.createObjectURL(file);
    setUploadedFileMeta({
      file,
      name: file.name,
      type: file.type || "application/octet-stream",
      previewUrl,
    });

    try {
      const res = await documentService.ocrPreview(file, activeDocType);
      setResult(res.data);
      setEditableFields(res.data?.profile_fields || {});
      setEditableMarksheet(res.data?.marksheet_data || null);
      if (persistOcrDraft) {
        mergeOcrAutofillDraft({
          docType: res.data?.detected_doc_type || activeDocType,
          filename: file.name,
          confidence: typeof res.data?.confidence === "number" ? res.data.confidence : 0.78,
          fields: res.data?.profile_fields || {},
          marksheetData: res.data?.marksheet_data || null,
        });
      }
      onStageDocument?.({
        file,
        name: file.name,
        type: file.type || "application/octet-stream",
        doc_type: activeDocType,
        requirement_type: (DOC_TYPES.find((d) => d.id === activeDocType) || AADHAAR_DOC).reqType,
      });
    } catch (err) {
      setError(
        err?.response?.data?.detail ||
          t(
            "doc_autofill.extract_error",
            "Could not extract fields from this file. Please try a clearer image or PDF."
          )
      );
    } finally {
      setLoading(false);
    }
  };

  const handleFieldChange = (key, val) => {
    setEditableFields((prev) => ({ ...prev, [key]: val }));
  };

  const handleMarksheetFieldChange = (key, val) => {
    setEditableMarksheet((prev) => ({ ...(prev || {}), [key]: val }));
  };

  const handleSubjectChange = (index, key, val) => {
    setEditableMarksheet((prev) => ({
      ...(prev || {}),
      subjects: (prev?.subjects || []).map((subject, subjectIndex) =>
        subjectIndex === index ? { ...subject, [key]: val } : subject
      ),
    }));
  };

  const handleAddSubject = () => {
    setEditableMarksheet((prev) => ({
      ...(prev || {}),
      subjects: [...(prev?.subjects || []), { subject_name: "", max_marks: "", total_marks: "", grade: "" }],
    }));
  };

  const handleRemoveSubject = (index) => {
    setEditableMarksheet((prev) => ({
      ...(prev || {}),
      subjects: (prev?.subjects || []).filter((_, subjectIndex) => subjectIndex !== index),
    }));
  };

  const handleApply = async () => {
    if (!result) return;
    if (persistOcrDraft) updateOcrAutofillFields(editableFields);
    try {
      await onApplyFields?.(editableFields, editableMarksheet || result.marksheet_data);
    } catch (err) {
      setError(err?.message || "Could not save the extracted details. Please try again.");
      return;
    }

    const activeCitizenId = propCitizenId || getStoredCitizenId();
    const docCfg = DOC_TYPES.find((d) => d.id === activeDocType) || AADHAAR_DOC;
    const reqType = docCfg.reqType || "IDENTITY_PROOF";
    const documentLabel = docCfg.label;

    if (activeCitizenId && uploadedFileMeta?.file && documentService?.upload) {
      setSavingDoc(true);
      try {
        const b64 = await fileToBase64(uploadedFileMeta.file);
        const uploadRes = await documentService.upload(activeCitizenId, {
          requirement_type: reqType,
          filename: uploadedFileMeta.name,
          content_type: uploadedFileMeta.type,
          content_base64: b64,
        });
        const docId = uploadRes?.data?.document_id;
        let processingNotice = "";
        if (docId) {
          try {
            const ocrResult = await documentService.triggerOCR?.(activeCitizenId, docId);
            if (ocrResult?.data?.ocr_status === "COMPLETED") {
              const extractionResult = await documentService.extractData?.(activeCitizenId, docId);
              processingNotice = extractionResult?.data?.extraction_status === "COMPLETED"
                ? " OCR text and structured details were extracted."
                : " OCR text was saved; structured details can be retried from Documents.";
            } else {
              processingNotice = " The file was saved; text extraction can be retried from Documents.";
            }
          } catch {
            processingNotice = " The file was saved; text extraction can be retried from Documents.";
          }
        }
        onStageDocument?.(null, activeDocType);
        onDocumentUploaded?.();
        setSavedNotice(aadhaarOnly
          ? `${t("doc_autofill.saved_vault", "Applied to profile & saved Aadhaar card to your Documents vault.")}${processingNotice}`
          : `Applied the extracted details and saved the ${documentLabel} to Documents.${processingNotice}`);
      } catch {
        onStageDocument?.({
          file: uploadedFileMeta.file,
          name: uploadedFileMeta.name,
          type: uploadedFileMeta.type,
          doc_type: activeDocType,
          requirement_type: reqType,
        });
        setSavedNotice(aadhaarOnly
          ? t("doc_autofill.saved_fallback", "Applied to profile. Your Aadhaar card will be saved to Documents when you continue or save.")
          : `Applied the extracted details. The ${documentLabel} will be saved to Documents when you save your profile.`);
      } finally {
        setSavingDoc(false);
      }
    } else if (uploadedFileMeta?.file) {
      onStageDocument?.({
        file: uploadedFileMeta.file,
        name: uploadedFileMeta.name,
        type: uploadedFileMeta.type,
        doc_type: activeDocType,
        requirement_type: reqType,
      });
      setSavedNotice(aadhaarOnly
        ? t("doc_autofill.saved_staged", "Applied to profile! Your Aadhaar card and extra details will be saved automatically when you click Next Step or Save.")
        : `Applied the extracted details. The ${documentLabel} will be saved to Documents when you save your profile.`);
    } else {
      setSavedNotice(
        t("doc_autofill.saved_generic", "Applied extracted details to your profile.")
      );
    }
    setOpen(false);
  };

  const handleDiscard = () => {
    setResult(null);
    setUploadedFileMeta(null);
    onStageDocument?.(null, activeDocType);
  };

  return (
    <div className="mb-4">
      {!open ? (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3.5 py-2.5">
            <div className="text-xs text-amber-950">
              <span className="font-semibold">
                {t("doc_autofill.quick_fill", "Quick Fill:")}
              </span>{" "}
              {fixedDocType
                ? fixedDocType === "income_certificate"
                  ? "Upload an income certificate to fill annual family income and save it in Documents."
                  : fixedDocType === "caste_certificate"
                    ? "Upload a caste certificate to fill your social category and save it in Documents."
                    : `Upload a ${DOC_TYPES.find((d) => d.id === fixedDocType)?.label || "document"} to fill education details and save it in Documents.`
                : t(
                    "doc_autofill.quick_fill_desc",
                    "Upload your Aadhaar Card to auto-fill basic details, store extra address fields, and save Aadhaar in Documents."
                  )}
            </div>
            <button
              type="button"
              onClick={() => setOpen(true)}
              className="rounded-md bg-amber-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-900 transition-colors"
            >
              {fixedDocType
                ? `Upload ${DOC_TYPES.find((d) => d.id === fixedDocType)?.label || "Document"} to Auto-fill`
                : t("doc_autofill.upload_btn", "Upload Aadhaar to Auto-fill")}
            </button>
          </div>
          {savedNotice && (
            <div className="text-xs text-emerald-800 bg-emerald-50 border border-emerald-200 rounded px-3 py-1.5">
              {savedNotice}
            </div>
          )}
        </div>
      ) : (
        <div className="rounded-lg border border-amber-300 bg-amber-50/50 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-ink">
                {aadhaarOnly
                  ? t(
                      "doc_autofill.title_aadhaar",
                      "Upload Aadhaar Card (Auto-fill & Save to Documents)"
                    )
                : fixedDocType
                ? `${DOC_TYPES.find((d) => d.id === fixedDocType)?.label || "Document"} (Auto-fill & Save to Documents)`
                : t(
                    "doc_autofill.title_generic",
                    "Auto-fill Profile from Document (OCR)"
                  )}
              </h3>
              <p className="text-xs text-ink-soft">
                {aadhaarOnly
                  ? t(
                      "doc_autofill.desc_aadhaar",
                      "Upload a clear photo or PDF of your Aadhaar card. Basic fields fill this step, any extra details save to your profile, and your Aadhaar is stored securely in Documents."
                    )
                : fixedDocType
                ? fixedDocType === "income_certificate"
                  ? "Upload a clear PDF or image. Review the extracted annual income before applying; the certificate will be saved in Documents."
                  : fixedDocType === "caste_certificate"
                    ? "Upload a clear PDF or image. Review the extracted category before applying; the certificate will be saved in Documents."
                    : "Upload a clear PDF or image. Review the extracted education details before applying; the marksheet will be saved in Documents."
                : t(
                    "doc_autofill.desc_generic",
                    "Select document type and upload a clear photo or PDF. You can edit any extracted field before applying."
                  )}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="text-xs text-stone-600 hover:text-stone-900 px-2 py-1"
            >
              {t("common.close", "Close")}
            </button>
          </div>

          {!aadhaarOnly && !fixedDocType && (
            <div className="flex flex-wrap gap-1.5">
              {DOC_TYPES.map((dt) => (
                <button
                  key={dt.id}
                  type="button"
                  onClick={() => setSelectedDocType(dt.id)}
                  className={`rounded-full px-3 py-1 text-xs font-medium border transition-colors ${
                    activeDocType === dt.id
                      ? "bg-amber-800 text-white border-amber-800"
                      : "bg-white text-stone-700 border-stone-300 hover:bg-stone-100"
                  }`}
                >
                  {dt.label}
                </button>
              ))}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <input
              ref={fileRef}
              type="file"
              accept=".pdf,.png,.jpg,.jpeg,.webp"
              onChange={handleUpload}
              className="hidden"
            />
            <button
              type="button"
              disabled={loading}
              onClick={() => fileRef.current?.click()}
              className="rounded-md border border-amber-800 bg-white px-3.5 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
            >
              {loading
                ? t("doc_autofill.extracting", "Extracting Aadhaar details...")
                : aadhaarOnly
                ? t("doc_autofill.choose_aadhaar", "Choose Aadhaar PDF / Image")
                : fixedDocType
                ? `Choose ${DOC_TYPES.find((d) => d.id === fixedDocType)?.label || "Document"} PDF / Image`
                : t("doc_autofill.choose_generic", "Choose File & Extract")}
            </button>

            {uploadedFileMeta && (
              <button
                type="button"
                onClick={() => setPreviewOpen(true)}
                className="text-xs text-amber-900 underline hover:text-amber-950 font-medium"
                title="Click to preview uploaded Aadhaar document"
              >
                {t("doc_autofill.preview_prefix", "Preview:")} {uploadedFileMeta.name}
              </button>
            )}

            {loading && (
              <span className="text-xs text-amber-900 animate-pulse">
                {fixedDocType === "income_certificate"
                  ? "Running OCR and extracting income details..."
                  : fixedDocType === "caste_certificate"
                    ? "Running OCR and extracting certificate details..."
                    : fixedDocType
                    ? "Running OCR and extracting marksheet details..."
                  : t("doc_autofill.running_ocr", "Running OCR & extracting Aadhaar fields...")}
              </span>
            )}
          </div>

          {error && (
            <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
              {error}
            </div>
          )}

          {result && (
            <div className="rounded-md border border-stone-200 bg-white p-3 space-y-2.5 text-xs">
              {result.document_fields?.document_number && (
                <div className="rounded bg-amber-50 px-2 py-1.5 text-stone-700">
                  Aadhaar number (masked): <strong>{result.document_fields.document_number}</strong>
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-100 pb-2">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-stone-800">
                    {t("doc_autofill.detected", "Detected:")} {result.detected_doc_type || activeDocType}
                  </span>
                  {typeof result.confidence === "number" && (
                    <span className="rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                      {t("doc_autofill.confidence", {
                        pct: Math.round(result.confidence * 100),
                      })}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setIsEditing((prev) => !prev)}
                  className="rounded border border-stone-300 bg-stone-50 hover:bg-stone-100 px-2.5 py-1 text-[11px] font-medium text-stone-800"
                >
                  {isEditing
                    ? t("doc_autofill.done_editing", "Done Editing")
                    : t("doc_autofill.edit_details", "Edit Extracted Details")}
                </button>
              </div>

              {editableMarksheet && Array.isArray(editableMarksheet.subjects) && (
                <div className="space-y-2">
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-stone-700">
                    {(editableMarksheet.board || isEditing) && <span>Board: <strong>{editableMarksheet.board || "—"}</strong></span>}
                    {(editableMarksheet.examination_name || isEditing) && <span>Exam: <strong>{editableMarksheet.examination_name || "—"}</strong></span>}
                    {(editableMarksheet.stream || isEditing) && <span>Stream: <strong>{editableMarksheet.stream || "—"}</strong></span>}
                    {(editableMarksheet.passing_year || isEditing) && <span>Exam year: <strong>{editableMarksheet.passing_year || "—"}</strong></span>}
                    {(editableMarksheet.examination_month || isEditing) && <span>Exam month: <strong>{editableMarksheet.examination_month || "—"}</strong></span>}
                    {(editableMarksheet.seat_number || isEditing) && <span>Seat no.: <strong>{editableMarksheet.seat_number || "—"}</strong></span>}
                    {(editableMarksheet.overall_result || isEditing) && <span>Result: <strong>{editableMarksheet.overall_result || "—"}</strong></span>}
                    {(editableMarksheet.total_marks !== null && editableMarksheet.total_marks !== undefined || isEditing) && (
                      <span>Total: <strong>{editableMarksheet.total_marks ?? "—"}/{editableMarksheet.max_marks ?? "—"}</strong></span>
                    )}
                    {(editableMarksheet.percentage !== null && editableMarksheet.percentage !== undefined || isEditing) && (
                      <span>Percentage: <strong>{editableMarksheet.percentage ?? "—"}%</strong></span>
                    )}
                  </div>
                  {isEditing && (
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 rounded bg-amber-50/60 p-2">
                      {[["total_marks", "Total marks"], ["max_marks", "Maximum marks"], ["percentage", "Percentage"], ["passing_year", "Passing year"]].map(([key, label]) => (
                        <label key={key} className="text-[10px] text-stone-600">
                          {label}
                          <input aria-label={label} type="number" min="0" value={editableMarksheet[key] ?? ""} onChange={(e) => handleMarksheetFieldChange(key, e.target.value)} className="mt-0.5 w-full rounded border border-stone-300 bg-white px-1.5 py-1 text-xs" />
                        </label>
                      ))}
                    </div>
                  )}
                  <div className="overflow-x-auto rounded border border-stone-200">
                    <table className="w-full text-left border-collapse">
                      <thead className="bg-stone-100 text-stone-700">
                        <tr>
                          <th className="px-2 py-1.5">Subject</th>
                          <th className="px-2 py-1.5">Max marks</th>
                          <th className="px-2 py-1.5">Marks obtained</th>
                          <th className="px-2 py-1.5">Grade</th>
                          {isEditing && <th className="px-2 py-1.5">Action</th>}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-stone-100">
                        {editableMarksheet.subjects.map((subject, index) => (
                          <tr key={`${subject.subject_code || subject.subject_name || subject.name}-${index}`}>
                            <td className="px-2 py-1.5">{isEditing ? <input aria-label={`Subject ${index + 1} name`} value={subject.subject_name || subject.name || ""} onChange={(e) => handleSubjectChange(index, "subject_name", e.target.value)} className="w-full min-w-24 rounded border border-stone-300 px-1.5 py-1" /> : subject.subject_name || subject.name || "—"}</td>
                            <td className="px-2 py-1.5">{isEditing ? <input aria-label={`Subject ${index + 1} maximum marks`} type="number" min="0" value={subject.max_marks ?? ""} onChange={(e) => handleSubjectChange(index, "max_marks", e.target.value)} className="w-20 rounded border border-stone-300 px-1.5 py-1" /> : subject.max_marks ?? "—"}</td>
                            <td className="px-2 py-1.5">{isEditing ? <input aria-label={`Subject ${index + 1} marks obtained`} type="number" min="0" value={subject.total_marks ?? subject.marks_obtained ?? subject.marks ?? ""} onChange={(e) => handleSubjectChange(index, "total_marks", e.target.value)} className="w-20 rounded border border-stone-300 px-1.5 py-1" /> : subject.total_marks ?? subject.marks_obtained ?? subject.marks ?? "—"}</td>
                            <td className="px-2 py-1.5">{isEditing ? <input aria-label={`Subject ${index + 1} grade`} value={subject.grade || ""} onChange={(e) => handleSubjectChange(index, "grade", e.target.value)} className="w-20 rounded border border-stone-300 px-1.5 py-1" /> : subject.grade || "—"}</td>
                            {isEditing && <td className="px-2 py-1.5"><button type="button" onClick={() => handleRemoveSubject(index)} className="text-red-700 underline">Remove</button></td>}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {isEditing && <button type="button" onClick={handleAddSubject} className="rounded border border-stone-300 px-2.5 py-1 text-[11px] font-medium text-stone-700 hover:bg-stone-50">Add subject</button>}
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                {Object.entries(editableFields)
                  .filter(([, val]) => isEditing || (val !== null && val !== ""))
                  .map(([key, val]) => (
                    <div key={key} className="bg-stone-50 rounded px-2 py-1.5">
                      <div className="text-[10px] uppercase text-stone-500 mb-0.5">
                        {key.replace(/_/g, " ")}
                      </div>
                      {isEditing ? (
                        <input
                          type="text"
                          value={val ?? ""}
                          onChange={(e) => handleFieldChange(key, e.target.value)}
                          className="w-full rounded border border-stone-300 bg-white px-2 py-1 text-xs text-stone-900 focus:outline-none focus:border-amber-700"
                        />
                      ) : (
                        <div className="font-medium text-stone-800 truncate">
                          {String(val)}
                        </div>
                      )}
                    </div>
                  ))}
              </div>

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={handleDiscard}
                  className="rounded px-3 py-1 text-xs text-stone-600 hover:bg-stone-100"
                >
                  {t("doc_autofill.discard", "Discard")}
                </button>
                <button
                  type="button"
                  disabled={savingDoc}
                  onClick={handleApply}
                  className="rounded bg-amber-800 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-amber-900 disabled:opacity-50"
                >
                  {savingDoc
                    ? t("doc_autofill.saving_applying", "Saving & Applying...")
                    : t("doc_autofill.apply", "Apply to Profile")}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {previewOpen && uploadedFileMeta && (
        <div
          className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4"
          onClick={() => setPreviewOpen(false)}
        >
          <div
            className="bg-white rounded-xl shadow-2xl max-w-3xl w-full max-h-[88vh] flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-2.5 bg-amber-900 text-white flex items-center justify-between text-sm">
              <span className="truncate font-medium">{uploadedFileMeta.name}</span>
              <button
                type="button"
                onClick={() => setPreviewOpen(false)}
                className="text-amber-100 hover:text-white text-lg leading-none px-1"
                aria-label="Close preview"
              >
                &times;
              </button>
            </div>
            <div className="p-3 overflow-auto flex-1 bg-stone-100 flex items-center justify-center">
              {uploadedFileMeta.type === "application/pdf" ||
              uploadedFileMeta.name.toLowerCase().endsWith(".pdf") ? (
                <iframe
                  src={uploadedFileMeta.previewUrl}
                  title={uploadedFileMeta.name}
                  className="w-full h-[72vh] rounded border border-stone-300 bg-white"
                />
              ) : (
                <img
                  src={uploadedFileMeta.previewUrl}
                  alt={uploadedFileMeta.name}
                  className="max-h-[75vh] max-w-full object-contain rounded"
                />
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
