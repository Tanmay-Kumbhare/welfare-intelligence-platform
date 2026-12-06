import { useState, useRef } from "react";
import { useLanguage } from "../../i18n/LanguageContext";
import { documentService } from "../../services/api";
import { getStoredCitizenId } from "../../utils/citizenStorage";
import {
  mergeOcrAutofillDraft,
  updateOcrAutofillFields,
} from "../../utils/ocrAutofillStorage";

const DOC_ROWS = [
  { id: "aadhaar", labelKey: "docs.ocr_row_aadhaar", hintKey: "docs.ocr_hint_aadhaar", reqType: "AADHAAR" },
  { id: "marksheet_10", labelKey: "docs.ocr_row_m10", hintKey: "docs.ocr_hint_m10", reqType: "MARKSHEET_10" },
  { id: "marksheet_12", labelKey: "docs.ocr_row_m12", hintKey: "docs.ocr_hint_m12", reqType: "MARKSHEET_12" },
  { id: "income_certificate", labelKey: "docs.ocr_row_income", hintKey: "docs.ocr_hint_income", reqType: "INCOME_CERTIFICATE" },
  { id: "caste_certificate", labelKey: "docs.ocr_row_caste", hintKey: "docs.ocr_hint_caste", reqType: "CASTE_CERTIFICATE" },
  { id: "pan", labelKey: "docs.ocr_row_pan", hintKey: "docs.ocr_hint_pan", reqType: "IDENTITY_PROOF" },
];

const fileToBase64 = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = (err) => reject(err);
  });

export default function DocumentTableUploader({ onDraftUpdated, onVaultUpdated }) {
  const { t } = useLanguage();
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
          {t("docs.ocr_table_title")}
        </h2>
        <p className="text-xs text-ink-soft">
          {t("docs.ocr_table_subtitle")}
        </p>
      </div>

      {/* Mobile stacked card view (< md) */}
      <div className="md:hidden divide-y divide-stone-200">
        {DOC_ROWS.map((docRow) => {
          const st = rowsState[docRow.id] || {};
          const isEditing = editingRowId === docRow.id;
          const nonEmptyEntries = Object.entries(st.fields || {}).filter(
            ([, val]) => isEditing || (val !== null && val !== "")
          );
          return (
            <div key={`mob-${docRow.id}`} className="p-4 space-y-2.5 text-xs">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-semibold text-stone-900">{t(docRow.labelKey)}</div>
                  <div className="text-[11px] text-stone-500">{t(docRow.hintKey)}</div>
                </div>
                {typeof st.confidence === "number" && (
                  <span className="inline-block shrink-0 rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                    {Math.round(st.confidence * 100)}%
                  </span>
                )}
              </div>

              <div className="text-stone-600">
                {st.loading ? (
                  <span className="text-amber-800 font-medium animate-pulse">{t("docs.ocr_extracting_short")}</span>
                ) : st.filename ? (
                  <div className="space-y-1">
                    <button
                      type="button"
                      onClick={() => setPreviewItem({ name: st.filename, url: st.previewUrl, type: st.fileType })}
                      className="text-amber-900 font-medium underline text-start break-all"
                    >
                      {st.filename}
                    </button>
                    {st.savedToDb && (
                      <div className="text-[10px] text-emerald-700 font-medium">{t("docs.ocr_saved_vault")}</div>
                    )}
                    {st.error && <div className="text-[11px] text-red-700">{st.error}</div>}
                  </div>
                ) : (
                  <span className="text-stone-400">{t("docs.not_uploaded_label")}</span>
                )}
              </div>

              {nonEmptyEntries.length > 0 && (
                <div className="grid grid-cols-1 gap-1.5">
                  {nonEmptyEntries.map(([key, val]) => (
                    <div key={key} className="bg-stone-50 border border-stone-200 rounded px-2 py-1">
                      <div className="text-[10px] uppercase text-stone-500">{key.replace(/_/g, " ")}</div>
                      {isEditing ? (
                        <input
                          type="text"
                          value={val ?? ""}
                          onChange={(e) => handleFieldEdit(docRow.id, key, e.target.value)}
                          className="mt-0.5 w-full rounded border border-stone-300 bg-white px-1.5 py-0.5 text-xs text-stone-900"
                        />
                      ) : (
                        <div className="font-medium text-stone-800 truncate">{String(val)}</div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                <button
                  type="button"
                  disabled={st.loading}
                  onClick={() => fileInputsRef.current[docRow.id]?.click()}
                  className="rounded border border-amber-800 bg-amber-800 text-white hover:bg-amber-900 px-3 py-1.5 text-xs font-medium disabled:opacity-50"
                >
                  {st.filename ? t("docs.ocr_btn_replace") : t("docs.ocr_btn_upload")}
                </button>
                {st.previewUrl && (
                  <button
                    type="button"
                    onClick={() => setPreviewItem({ name: st.filename, url: st.previewUrl, type: st.fileType })}
                    className="rounded border border-stone-300 bg-white hover:bg-stone-100 text-stone-700 px-2.5 py-1.5 text-xs font-medium"
                  >
                    {t("docs.ocr_btn_preview")}
                  </button>
                )}
                {st.fields && (
                  <button
                    type="button"
                    onClick={() => setEditingRowId(isEditing ? null : docRow.id)}
                    className="rounded border border-stone-300 bg-white hover:bg-stone-100 text-stone-700 px-2.5 py-1.5 text-xs font-medium"
                  >
                    {isEditing ? t("docs.ocr_btn_save") : t("docs.ocr_btn_edit")}
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Desktop table view (md+) */}
      <div className="hidden md:block overflow-x-auto">
        <table className="w-full text-start text-xs border-collapse">
          <thead className="bg-stone-50 border-b border-stone-200 text-stone-600 uppercase text-[11px]">
            <tr>
              <th className="px-4 py-2.5 font-semibold">{t("docs.ocr_col_document")}</th>
              <th className="px-4 py-2.5 font-semibold">{t("docs.ocr_col_status")}</th>
              <th className="px-4 py-2.5 font-semibold">{t("docs.ocr_col_confidence")}</th>
              <th className="px-4 py-2.5 font-semibold">{t("docs.ocr_col_extracted")}</th>
              <th className="px-4 py-2.5 font-semibold text-end">{t("docs.ocr_col_actions")}</th>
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
                    <div className="font-semibold text-stone-900">{t(docRow.labelKey)}</div>
                    <div className="text-[11px] text-stone-500">{t(docRow.hintKey)}</div>
                  </td>

                  <td className="px-4 py-3">
                    {st.loading ? (
                      <span className="text-amber-800 font-medium animate-pulse">
                        {t("docs.ocr_extracting_short")}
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
                          title={t("docs.ocr_btn_preview")}
                        >
                          {st.filename}
                        </button>
                        {st.savedToDb && (
                          <div className="text-[10px] text-emerald-700 font-medium">
                            {t("docs.ocr_saved_vault")}
                          </div>
                        )}
                        {st.error && (
                          <div className="text-[11px] text-red-700">{st.error}</div>
                        )}
                      </div>
                    ) : (
                      <span className="text-stone-400">{t("docs.not_uploaded_label")}</span>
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
                            <strong>{t("docs.ocr_score_label")}</strong> {st.marksheetData.total_marks}/{st.marksheetData.max_marks} ({st.marksheetData.percentage}%)
                          </div>
                        )}
                      </div>
                    ) : (
                      <span className="text-stone-400">
                        {st.loading ? t("docs.ocr_processing_short") : t("docs.ocr_upload_to_extract")}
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
                        {st.filename ? t("docs.ocr_btn_replace") : t("docs.ocr_btn_upload")}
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
                          {t("docs.ocr_btn_preview")}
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
                          {isEditing ? t("docs.ocr_btn_save") : t("docs.ocr_btn_edit")}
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
