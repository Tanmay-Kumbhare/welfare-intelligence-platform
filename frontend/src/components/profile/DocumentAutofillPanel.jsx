import { useState, useRef } from "react";
import { documentService } from "../../services/api";

const DOC_TYPES = [
  { id: "aadhaar", label: "Aadhaar Card" },
  { id: "marksheet_10", label: "10th Marksheet" },
  { id: "marksheet_12", label: "12th Marksheet" },
  { id: "income_certificate", label: "Income Certificate" },
  { id: "caste_certificate", label: "Caste Certificate" },
  { id: "pan", label: "PAN / Voter ID" },
];

export default function DocumentAutofillPanel({ onApplyFields }) {
  const [open, setOpen] = useState(false);
  const [selectedDocType, setSelectedDocType] = useState("aadhaar");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);
  const fileRef = useRef(null);

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;

    setError("");
    setResult(null);
    setLoading(true);
    try {
      const res = await documentService.ocrPreview(file, selectedDocType);
      setResult(res.data);
    } catch (err) {
      setError(
        err?.response?.data?.detail ||
          "Could not extract fields from this file. Please try a clearer image or PDF."
      );
    } finally {
      setLoading(false);
    }
  };

  const handleApply = () => {
    if (!result?.profile_fields) return;
    onApplyFields(result.profile_fields, result.marksheet_data);
    setOpen(false);
  };

  return (
    <div className="mb-4">
      {!open ? (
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
      ) : (
        <div className="rounded-lg border border-amber-300 bg-amber-50/50 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-ink">
                Auto-fill Profile from Document (OCR)
              </h3>
              <p className="text-xs text-ink-soft">
                Select document type and upload a clear photo or PDF. Review extracted fields before applying.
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

          <div className="flex items-center gap-3">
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
              <div className="flex items-center justify-between border-b border-stone-100 pb-2">
                <span className="font-semibold text-stone-800">
                  Detected: {result.detected_doc_type || selectedDocType}
                </span>
                {typeof result.confidence === "number" && (
                  <span className="rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                    Confidence: {Math.round(result.confidence * 100)}%
                  </span>
                )}
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {Object.entries(result.profile_fields || {})
                  .filter(([, val]) => val !== null && val !== "")
                  .map(([key, val]) => (
                    <div key={key} className="bg-stone-50 rounded px-2 py-1">
                      <div className="text-[10px] uppercase text-stone-500">
                        {key.replace(/_/g, " ")}
                      </div>
                      <div className="font-medium text-stone-800 truncate">
                        {String(val)}
                      </div>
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
                  onClick={handleApply}
                  className="rounded bg-amber-800 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-amber-900"
                >
                  Apply to Profile
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
