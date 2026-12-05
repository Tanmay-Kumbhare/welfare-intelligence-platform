import { useState, useRef } from "react";
import { documentService } from "../../services/api";
import { getStoredCitizenId } from "../../utils/citizenStorage";
import { mergeOcrAutofillDraft, updateOcrAutofillFields } from "../../utils/ocrAutofillStorage";

const DOC_TYPES = [
  { id: "aadhaar", label: "Aadhaar Card", reqType: "AADHAAR" },
  { id: "marksheet_10", label: "10th Marksheet", reqType: "MARKSHEET_10" },
  { id: "marksheet_12", label: "12th Marksheet", reqType: "MARKSHEET_12" },
  { id: "income_certificate", label: "Income Certificate", reqType: "INCOME_CERTIFICATE" },
  { id: "caste_certificate", label: "Caste Certificate", reqType: "CASTE_CERTIFICATE" },
  { id: "pan", label: "PAN / Voter ID", reqType: "IDENTITY_PROOF" },
];

const fileToBase64 = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = (err) => reject(err);
  });

export default function DocumentAutofillPanel({ onApplyFields, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  const [selectedDocType, setSelectedDocType] = useState("aadhaar");
  const [loading, setLoading] = useState(false);
  const [savingDoc, setSavingDoc] = useState(false);
  const [error, setError] = useState("");
  const [savedNotice, setSavedNotice] = useState("");
  const [result, setResult] = useState(null);
  const [editableFields, setEditableFields] = useState({});
  const [isEditing, setIsEditing] = useState(false);
  const [uploadedFileMeta, setUploadedFileMeta] = useState(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const fileRef = useRef(null);

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;

    setError("");
    setSavedNotice("");
    setResult(null);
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
      const res = await documentService.ocrPreview(file, selectedDocType);
      setResult(res.data);
      setEditableFields(res.data?.profile_fields || {});
      mergeOcrAutofillDraft({
        docType: res.data?.detected_doc_type || selectedDocType,
        filename: file.name,
        confidence: typeof res.data?.confidence === "number" ? res.data.confidence : 0.78,
        fields: res.data?.profile_fields || {},
        marksheetData: res.data?.marksheet_data || null,
      });
    } catch (err) {
      setError(
        err?.response?.data?.detail ||
          "Could not extract fields from this file. Please try a clearer image or PDF."
      );
    } finally {
      setLoading(false);
    }
  };

  const handleFieldChange = (key, val) => {
    setEditableFields((prev) => ({ ...prev, [key]: val }));
  };

  const handleApply = async () => {
    if (!result) return;
    updateOcrAutofillFields(editableFields);
    onApplyFields?.(editableFields, result.marksheet_data);

    // If citizen already exists in DB, persist the uploaded document to tbl_citizen_document
    const citizenId = getStoredCitizenId();
    if (citizenId && uploadedFileMeta?.file) {
      setSavingDoc(true);
      try {
        const b64 = await fileToBase64(uploadedFileMeta.file);
        const docCfg = DOC_TYPES.find((d) => d.id === selectedDocType);
        const uploadRes = await documentService.upload(citizenId, {
          requirement_type: docCfg?.reqType || selectedDocType.toUpperCase(),
          filename: uploadedFileMeta.name,
          content_type: uploadedFileMeta.type,
          content_base64: b64,
        });
        const docId = uploadRes?.data?.document_id;
        if (docId) {
          // Trigger OCR persistence in DB in background
          documentService.triggerOCR(citizenId, docId).catch(() => {});
        }
        setSavedNotice("Applied to profile & saved document to your Documents vault.");
      } catch {
        setSavedNotice("Applied to profile. (You can also upload this file in the Documents tab.)");
      } finally {
        setSavingDoc(false);
      }
    } else {
      setSavedNotice("Applied to profile! Save your profile to store documents in the Documents tab.");
    }
    setOpen(false);
  };

  return (
    <div className="mb-4">
      {!open ? (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3.5 py-2.5">
            <div className="text-xs text-amber-950">
              <span className="font-semibold">Save time:</span> Upload Aadhaar, 10th/12th marksheet, or Income/Caste certificate to auto-fill your profile.
            </div>
            <button
              type="button"
              onClick={() => setOpen(true)}
              className="rounded-md bg-amber-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-900 transition-colors"
            >
              Auto-fill from Document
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
                Auto-fill Profile from Document (OCR)
              </h3>
              <p className="text-xs text-ink-soft">
                Select document type and upload a clear photo or PDF. You can edit any extracted field before applying.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="text-xs text-stone-600 hover:text-stone-900 px-2 py-1"
            >
              Close
            </button>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {DOC_TYPES.map((dt) => (
              <button
                key={dt.id}
                type="button"
                onClick={() => setSelectedDocType(dt.id)}
                className={`rounded-full px-3 py-1 text-xs font-medium border transition-colors ${
                  selectedDocType === dt.id
                    ? "bg-amber-800 text-white border-amber-800"
                    : "bg-white text-stone-700 border-stone-300 hover:bg-stone-100"
                }`}
              >
                {dt.label}
              </button>
            ))}
          </div>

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
              {loading ? "Extracting details..." : "Choose File & Extract"}
            </button>

            {uploadedFileMeta && (
              <button
                type="button"
                onClick={() => setPreviewOpen(true)}
                className="text-xs text-amber-900 underline hover:text-amber-950 font-medium"
                title="Click to preview uploaded document"
              >
                Preview: {uploadedFileMeta.name}
              </button>
            )}

            {loading && (
              <span className="text-xs text-amber-900 animate-pulse">
                Running OCR &amp; field extraction...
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
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-100 pb-2">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-stone-800">
                    Detected: {result.detected_doc_type || selectedDocType}
                  </span>
                  {typeof result.confidence === "number" && (
                    <span className="rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                      Confidence: {Math.round(result.confidence * 100)}%
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setIsEditing((prev) => !prev)}
                  className="rounded border border-stone-300 bg-stone-50 hover:bg-stone-100 px-2.5 py-1 text-[11px] font-medium text-stone-800"
                >
                  {isEditing ? "Done Editing" : "Edit Extracted Details"}
                </button>
              </div>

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

              {result.marksheet_data?.percentage && (
                <div className="text-xs text-stone-700 bg-amber-50/60 rounded px-2.5 py-1.5">
                  <strong>Marksheet:</strong> {result.marksheet_data.board || "Board"} —{" "}
                  {result.marksheet_data.total_marks}/{result.marksheet_data.max_marks} (
                  {result.marksheet_data.percentage}%)
                </div>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setResult(null)}
                  className="rounded px-3 py-1 text-xs text-stone-600 hover:bg-stone-100"
                >
                  Discard
                </button>
                <button
                  type="button"
                  disabled={savingDoc}
                  onClick={handleApply}
                  className="rounded bg-amber-800 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-amber-900 disabled:opacity-50"
                >
                  {savingDoc ? "Saving & Applying..." : "Apply to Profile"}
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
