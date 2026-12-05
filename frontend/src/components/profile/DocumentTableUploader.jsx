import { useState, useRef } from "react";
import { documentService } from "../../services/api";
import { getStoredCitizenId } from "../../utils/citizenStorage";
import {
  mergeOcrAutofillDraft,
  updateOcrAutofillFields,
} from "../../utils/ocrAutofillStorage";

const DOC_ROWS = [
  { id: "aadhaar", label: "Aadhaar Card", reqType: "AADHAAR", hint: "Name, DOB, Gender, Address" },
  { id: "marksheet_10", label: "10th Marksheet", reqType: "MARKSHEET_10", hint: "Board, Passing Year, % / Marks" },
  { id: "marksheet_12", label: "12th Marksheet", reqType: "MARKSHEET_12", hint: "Stream, Board, % / Marks" },
  { id: "income_certificate", label: "Income Certificate", reqType: "INCOME_CERTIFICATE", hint: "Annual Family Income" },
  { id: "caste_certificate", label: "Caste / NCL Certificate", reqType: "CASTE_CERTIFICATE", hint: "Social Category (SEBC/OBC/SC/ST)" },
  { id: "pan", label: "PAN / Voter ID", reqType: "IDENTITY_PROOF", hint: "Identity, Name, DOB" },
];

const fileToBase64 = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = (err) => reject(err);
  });

export default function DocumentTableUploader({ onDraftUpdated, onVaultUpdated }) {
  const [rowsState, setRowsState] = useState({});
  const [editingRowId, setEditingRowId] = useState(null);
  const [previewItem, setPreviewItem] = useState(null);
  const fileInputsRef = useRef({});

  const handleFileSelect = async (docRow, e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;

    const previewUrl = URL.createObjectURL(file);
    setRowsState((prev) => ({
      ...prev,
      [docRow.id]: {
        ...(prev[docRow.id] || {}),
        loading: true,
        error: "",
        filename: file.name,
        fileType: file.type || "application/octet-stream",
        previewUrl,
      },
    }));

    try {
      const res = await documentService.ocrPreview(file, docRow.id);
      const data = res.data || {};
      const fields = data.profile_fields || {};
      const conf = typeof data.confidence === "number" ? data.confidence : 0.8;

      mergeOcrAutofillDraft({
        docType: docRow.id,
        filename: file.name,
        confidence: conf,
        fields,
        marksheetData: data.marksheet_data || null,
      });

      // Persist to DB vault if citizen_id already exists
      const citizenId = getStoredCitizenId();
      let savedToDb = false;
      if (citizenId) {
        try {
          const b64 = await fileToBase64(file);
          const upRes = await documentService.upload(citizenId, {
            requirement_type: docRow.reqType,
            filename: file.name,
            content_type: file.type || "application/octet-stream",
            content_base64: b64,
          });
          if (upRes?.data?.document_id) {
            documentService.triggerOCR(citizenId, upRes.data.document_id).catch(() => {});
          }
          savedToDb = true;
          onVaultUpdated?.();
        } catch {
          savedToDb = false;
        }
      }

      setRowsState((prev) => ({
        ...prev,
        [docRow.id]: {
          ...prev[docRow.id],
          loading: false,
          error: "",
          confidence: conf,
          fields,
          marksheetData: data.marksheet_data || null,
          savedToDb,
        },
      }));
      onDraftUpdated?.();
    } catch (err) {
      setRowsState((prev) => ({
        ...prev,
        [docRow.id]: {
          ...prev[docRow.id],
          loading: false,
          error:
            err?.response?.data?.detail ||
            "Extraction failed. Please upload a clearer image or PDF.",
        },
      }));
    }
  };

  const handleFieldEdit = (rowId, key, val) => {
    setRowsState((prev) => {
      const row = prev[rowId] || {};
      const updatedFields = { ...(row.fields || {}), [key]: val };
      updateOcrAutofillFields({ [key]: val });
      onDraftUpdated?.();
      return {
        ...prev,
        [rowId]: { ...row, fields: updatedFields },
      };
    });
  };

  return (
    <div className="rounded-xl border border-amber-200 bg-white shadow-xs overflow-hidden">
      <div className="bg-amber-50/80 border-b border-amber-200 px-4 py-3">
        <h2 className="text-base font-semibold text-ink">
          Upload &amp; Verify Documents (Multi-Document OCR)
        </h2>
        <p className="text-xs text-ink-soft">
          Upload your documents row by row. You can preview any file, edit extracted values, and continue to your pre-filled profile.
        </p>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs border-collapse">
          <thead className="bg-stone-50 border-b border-stone-200 text-stone-600 uppercase text-[11px]">
            <tr>
              <th className="px-4 py-2.5 font-semibold">Document</th>
              <th className="px-4 py-2.5 font-semibold">File / Status</th>
              <th className="px-4 py-2.5 font-semibold">Confidence</th>
              <th className="px-4 py-2.5 font-semibold">Extracted Details</th>
              <th className="px-4 py-2.5 font-semibold text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-stone-200">
            {DOC_ROWS.map((docRow) => {
              const st = rowsState[docRow.id] || {};
              const isEditing = editingRowId === docRow.id;
              const nonEmptyEntries = Object.entries(st.fields || {}).filter(
                ([, val]) => isEditing || (val !== null && val !== "")
              );

              return (
                <tr key={docRow.id} className="align-top hover:bg-stone-50/50">
                  <td className="px-4 py-3 whitespace-nowrap">
                    <div className="font-semibold text-stone-900">{docRow.label}</div>
                    <div className="text-[11px] text-stone-500">{docRow.hint}</div>
                  </td>

                  <td className="px-4 py-3">
                    {st.loading ? (
                      <span className="text-amber-800 font-medium animate-pulse">
                        Extracting OCR...
                      </span>
                    ) : st.filename ? (
                      <div className="space-y-1">
                        <button
                          type="button"
                          onClick={() =>
                            setPreviewItem({
                              name: st.filename,
                              url: st.previewUrl,
                              type: st.fileType,
                            })
                          }
                          className="text-amber-900 font-medium underline hover:text-amber-950 text-left break-all"
                          title="Click to preview document"
                        >
                          {st.filename}
                        </button>
                        {st.savedToDb && (
                          <div className="text-[10px] text-emerald-700 font-medium">
                            Saved in DB vault
                          </div>
                        )}
                        {st.error && (
                          <div className="text-[11px] text-red-700">{st.error}</div>
                        )}
                      </div>
                    ) : (
                      <span className="text-stone-400">Not uploaded</span>
                    )}
                  </td>

                  <td className="px-4 py-3 whitespace-nowrap">
                    {typeof st.confidence === "number" ? (
                      <span className="inline-block rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                        {Math.round(st.confidence * 100)}%
                      </span>
                    ) : (
                      <span className="text-stone-400">—</span>
                    )}
                  </td>

                  <td className="px-4 py-3 min-w-[260px]">
                    {nonEmptyEntries.length > 0 ? (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                        {nonEmptyEntries.map(([key, val]) => (
                          <div key={key} className="bg-stone-50 border border-stone-200 rounded px-2 py-1">
                            <div className="text-[10px] uppercase text-stone-500">
                              {key.replace(/_/g, " ")}
                            </div>
                            {isEditing ? (
                              <input
                                type="text"
                                value={val ?? ""}
                                onChange={(e) => handleFieldEdit(docRow.id, key, e.target.value)}
                                className="mt-0.5 w-full rounded border border-stone-300 bg-white px-1.5 py-0.5 text-xs text-stone-900 focus:outline-none focus:border-amber-700"
                              />
                            ) : (
                              <div className="font-medium text-stone-800 truncate">
                                {String(val)}
                              </div>
                            )}
                          </div>
                        ))}
                        {st.marksheetData?.percentage && (
                          <div className="sm:col-span-2 bg-amber-50/70 border border-amber-200 rounded px-2 py-1 text-[11px] text-amber-950">
                            <strong>Score:</strong> {st.marksheetData.total_marks}/{st.marksheetData.max_marks} ({st.marksheetData.percentage}%)
                          </div>
                        )}
                      </div>
                    ) : (
                      <span className="text-stone-400">
                        {st.loading ? "Processing..." : "Upload file to extract"}
                      </span>
                    )}
                  </td>

                  <td className="px-4 py-3 whitespace-nowrap text-right">
                    <input
                      ref={(el) => {
                        fileInputsRef.current[docRow.id] = el;
                      }}
                      type="file"
                      accept=".pdf,.png,.jpg,.jpeg,.webp"
                      onChange={(e) => handleFileSelect(docRow, e)}
                      className="hidden"
                    />
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={st.loading}
                        onClick={() => fileInputsRef.current[docRow.id]?.click()}
                        className="rounded border border-amber-800 bg-amber-800 text-white hover:bg-amber-900 px-2.5 py-1 text-xs font-medium disabled:opacity-50"
                      >
                        {st.filename ? "Replace" : "Upload"}
                      </button>
                      {st.previewUrl && (
                        <button
                          type="button"
                          onClick={() =>
                            setPreviewItem({
                              name: st.filename,
                              url: st.previewUrl,
                              type: st.fileType,
                            })
                          }
                          className="rounded border border-stone-300 bg-white hover:bg-stone-100 text-stone-700 px-2 py-1 text-xs font-medium"
                        >
                          Preview
                        </button>
                      )}
                      {st.fields && (
                        <button
                          type="button"
                          onClick={() =>
                            setEditingRowId(isEditing ? null : docRow.id)
                          }
                          className="rounded border border-stone-300 bg-white hover:bg-stone-100 text-stone-700 px-2 py-1 text-xs font-medium"
                        >
                          {isEditing ? "Save" : "Edit"}
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {previewItem && (
        <div
          className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4"
          onClick={() => setPreviewItem(null)}
        >
          <div
            className="bg-white rounded-xl shadow-2xl max-w-3xl w-full max-h-[88vh] flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-2.5 bg-amber-900 text-white flex items-center justify-between text-sm">
              <span className="truncate font-medium">{previewItem.name}</span>
              <button
                type="button"
                onClick={() => setPreviewItem(null)}
                className="text-amber-100 hover:text-white text-lg leading-none px-1"
                aria-label="Close preview"
              >
                &times;
              </button>
            </div>
            <div className="p-3 overflow-auto flex-1 bg-stone-100 flex items-center justify-center">
              {previewItem.type === "application/pdf" ||
              previewItem.name.toLowerCase().endsWith(".pdf") ? (
                <iframe
                  src={previewItem.url}
                  title={previewItem.name}
                  className="w-full h-[72vh] rounded border border-stone-300 bg-white"
                />
              ) : (
                <img
                  src={previewItem.url}
                  alt={previewItem.name}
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
