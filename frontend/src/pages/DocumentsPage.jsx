import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useLanguage } from "../i18n/LanguageContext";
import { UploadCloud, CheckCircle, XCircle, Clock, Trash2, Eye, Download, FileText, Copy, Check } from "lucide-react";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import Badge from "../components/ui/Badge";
import { LoadingState, ErrorState } from "../components/ui/StatusStates";
import { useAuth } from "../context/AuthContext";
import DocumentTableUploader from "../components/profile/DocumentTableUploader";
import { authService, citizenService, documentService } from "../services/api";
import { getStoredCitizenId, clearStoredCitizenId } from "../utils/citizenStorage";
import { getOcrAutofillDraft, clearOcrAutofillDraft } from "../utils/ocrAutofillStorage";
import { documentLabel } from "../utils/ruleFormat";

const fileToBase64 = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = error => reject(error);
});

function DocumentUploadCard({ requirement, citizenId, onUploadComplete }) {
  const { t, language } = useLanguage();
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [viewing, setViewing] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [processingOcr, setProcessingOcr] = useState(false);
  const [fetchingOcrText, setFetchingOcrText] = useState(false);
  const [ocrModalOpen, setOcrModalOpen] = useState(false);
  const [extractedText, setExtractedText] = useState("");
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(null);
  const [uploadSuccess, setUploadSuccess] = useState(null);
  const doc = requirement.document;
  const reqName = language === "en" ? (requirement.name || documentLabel(requirement.type, t)) : (documentLabel(requirement.type, t) || requirement.name);

  const handleTriggerOCR = async () => {
    if (!doc?.document_id || processingOcr || uploading || deleting) return;
    setProcessingOcr(true);
    setError(null);
    setUploadSuccess(null);
    try {
      const response = await documentService.triggerOCR(citizenId, doc.document_id);
      if (response.data?.ocr_status === "COMPLETED") {
        setUploadSuccess("Text extraction completed successfully.");
      } else if (response.data?.ocr_status === "FAILED") {
        setError(response.data?.ocr_error || "Text extraction failed.");
      }
      onUploadComplete();
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to process OCR text extraction.");
    } finally {
      setProcessingOcr(false);
    }
  };

  const handleViewOCRText = async () => {
    if (!doc?.document_id || fetchingOcrText) return;
    setFetchingOcrText(true);
    setError(null);
    try {
      const response = await documentService.getOCR(citizenId, doc.document_id);
      const text = response.data?.extracted_text || "No text was extracted from this document.";
      setExtractedText(text);
      setOcrModalOpen(true);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load extracted text.");
    } finally {
      setFetchingOcrText(false);
    }
  };

  const handleCopyText = async () => {
    if (!extractedText) return;
    try {
      await navigator.clipboard.writeText(extractedText);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback
    }
  };

  const handleViewOrDownload = async (action = "view") => {
    if (!doc?.document_id || uploading || deleting || viewing || downloading) return;
    if (action === "view") setViewing(true);
    else setDownloading(true);
    setError(null);
    setUploadSuccess(null);
    try {
      const response = await documentService.download(
        citizenId,
        doc.document_id,
        action === "download" ? "attachment" : "inline"
      );
      const mimeType = response.headers?.["content-type"] || "application/pdf";
      const blob = new Blob([response.data], { type: mimeType });
      const blobUrl = URL.createObjectURL(blob);
      if (action === "download") {
        const link = document.createElement("a");
        link.href = blobUrl;
        link.download = doc.original_filename || "document";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
      } else {
        window.open(blobUrl, "_blank", "noopener,noreferrer");
      }
      setTimeout(() => URL.revokeObjectURL(blobUrl), 60000);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to retrieve document. Please try again.");
    } finally {
      setViewing(false);
      setDownloading(false);
    }
  };

  const handleFileChange = (e) => {
    if (e.target.files && e.target.files.length > 0) {
      setFile(e.target.files[0]);
      setError(null);
      setUploadSuccess(null);
    }
  };

  const handleUpload = async () => {
    if (!file || uploading || deleting) return;
    setUploading(true);
    setError(null);
    setUploadSuccess(null);
    try {
      const base64 = await fileToBase64(file);
      await documentService.upload(citizenId, {
        requirement_type: requirement.type,
        filename: file.name,
        content_type: file.type || "application/octet-stream",
        content_base64: base64,
      });
      setFile(null);
      setUploadSuccess(t("docs.upload_success"));
      onUploadComplete();
    } catch (err) {
      setError(err?.response?.data?.detail || t("docs.upload_failed"));
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async () => {
    if (!doc?.document_id || deleting || uploading) return;
    const confirmed = window.confirm(
      t("docs.confirm_delete", { name: reqName })
    );
    if (!confirmed) return;

    setDeleting(true);
    setError(null);
    setUploadSuccess(null);
    try {
      await documentService.delete(citizenId, doc.document_id);
      setFile(null);
      onUploadComplete();
    } catch (err) {
      setError(err?.response?.data?.detail || t("docs.delete_failed"));
    } finally {
      setDeleting(false);
    }
  };

  return (
    <Card className="mb-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h3 className="text-lg font-medium text-ink flex items-center gap-2">
            {reqName}
            {requirement.required ? (
              <Badge variant="excl">{t("common.required").toUpperCase()}</Badge>
            ) : (
              <Badge variant="neutral">{t("common.optional").toUpperCase()}</Badge>
            )}
          </h3>

          <div className="mt-4">
            {doc ? (
              <div>
                <p className="text-sm font-mono text-ink-soft mb-1">{t("docs.status_label")}</p>
                <div className="flex items-center gap-2">
                  {doc.validation_status === "VALID" && <CheckCircle className="h-5 w-5 text-ok" />}
                  {doc.validation_status === "INVALID" && <XCircle className="h-5 w-5 text-excl" />}
                  {doc.validation_status === "REVIEW_REQUIRED" && <Clock className="h-5 w-5 text-accent-ink" />}
                  {doc.validation_status === "PENDING" && <Clock className="h-5 w-5 text-ink-soft" />}
                  <span className={doc.validation_status === "INVALID" ? "text-excl-ink font-medium" : doc.validation_status === "REVIEW_REQUIRED" ? "text-accent-ink font-medium" : "text-ink font-medium"}>
                    {doc.validation_status === "VALID" ? t("docs.status_valid") : doc.validation_status === "INVALID" ? t("docs.status_invalid") : doc.validation_status === "REVIEW_REQUIRED" ? t("docs.status_review") : t("docs.status_uploaded")}
                  </span>
                </div>

                <div className="mt-3 text-sm flex items-center gap-2">
                  <span className="font-semibold text-ink-soft">{t("docs.detected_type")}</span>
                  <span className="text-ink font-medium">{language === "en" ? doc.detected_type : documentLabel(doc.detected_type, t)}</span>
                </div>

                <div className="mt-2 text-sm text-ink bg-white p-3 rounded border border-line">
                  <p className="font-semibold mb-1">Validation message:</p>
                  <span className={doc.validation_status === "INVALID" ? "text-excl-ink" : "text-ink"}>{doc.validation_message}</span>
                </div>

                <div className="text-xs text-ink-soft mt-3">File: {doc.original_filename}</div>

                {/* OCR Status Display */}
                <div className="mt-3 pt-3 border-t border-line text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink-soft">{t("docs.ocr_status_label")}</span>
                    {doc.ocr_status === "COMPLETED" && (
                      <Badge variant="ok">{t("docs.ocr_completed")}</Badge>
                    )}
                    {doc.ocr_status === "PROCESSING" && (
                      <Badge variant="neutral">{t("docs.ocr_processing")}</Badge>
                    )}
                    {doc.ocr_status === "FAILED" && (
                      <Badge variant="excl">{t("docs.ocr_failed")}</Badge>
                    )}
                    {(!doc.ocr_status || doc.ocr_status === "NOT_PROCESSED") && (
                      <Badge variant="neutral">{t("docs.ocr_not_extracted")}</Badge>
                    )}
                  </div>
                  {doc.ocr_status === "FAILED" && doc.ocr_error && (
                    <div className="mt-1.5 p-2 bg-white rounded border border-line text-excl-ink font-mono text-[11px] break-words">
                      {doc.ocr_error}
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <p className="text-sm text-ink-soft flex items-center gap-2">
                <XCircle className="h-4 w-4 text-ink-soft" /> {t("docs.not_uploaded_label", "Not uploaded")}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-2 min-w-[200px]">
          <input
            type="file"
            id={`file-${requirement.type}`}
            aria-label={`Upload ${reqName}`}
            className="text-sm text-ink-soft file:me-4 file:py-2 file:px-4 file:rounded file:border-0 file:text-sm file:font-medium file:bg-surface file:text-ink hover:file:bg-line cursor-pointer disabled:opacity-50"
            onChange={handleFileChange}
            disabled={uploading || deleting}
          />
          {file && (
            <Button onClick={handleUpload} disabled={uploading || deleting}>
              {uploading ? t("docs.uploading") : doc ? t("docs.replace") : t("docs.upload")}
            </Button>
          )}
          {doc && (
            <div className="flex flex-col gap-1.5 mt-1">
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => handleViewOrDownload("view")}
                  disabled={uploading || deleting || viewing || downloading}
                  className="flex-1"
                >
                  <Eye className="h-4 w-4" /> {viewing ? t("docs.opening") : t("docs.view")}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => handleViewOrDownload("download")}
                  disabled={uploading || deleting || viewing || downloading || processingOcr || fetchingOcrText}
                  className="flex-1"
                >
                  <Download className="h-4 w-4" /> {downloading ? t("docs.downloading") : t("docs.download")}
                </Button>
              </div>

              {/* OCR Action: Extract Text or View Extracted Text */}
              {doc.ocr_status === "COMPLETED" ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleViewOCRText}
                  disabled={uploading || deleting || viewing || downloading || processingOcr || fetchingOcrText}
                  className="w-full"
                >
                  <FileText className="h-4 w-4" /> {fetchingOcrText ? t("docs.loading_text") : t("docs.view_extracted_text")}
                </Button>
              ) : (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleTriggerOCR}
                  disabled={uploading || deleting || viewing || downloading || processingOcr || fetchingOcrText}
                  className="w-full"
                >
                  <FileText className="h-4 w-4" />{" "}
                  {processingOcr
                    ? t("docs.extracting")
                    : doc.ocr_status === "FAILED"
                    ? t("docs.retry_extraction")
                    : t("docs.extract_text")}
                </Button>
              )}

              <Button
                variant="danger"
                size="sm"
                onClick={handleDelete}
                disabled={uploading || deleting || viewing || downloading || processingOcr || fetchingOcrText}
              >
                {deleting ? "Deleting..." : "Delete Document"}
              </Button>
            </div>
          )}
          {uploadSuccess && <p className="text-xs text-ok-ink mt-1 font-medium">{uploadSuccess}</p>}
          {error && <p className="text-xs text-excl-ink mt-1">{error}</p>}
        </div>
      </div>

      {/* Extracted Text Modal */}
      {ocrModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="ocr-modal-title"
        >
          <div className="bg-white rounded-lg border border-line shadow-2xl max-w-2xl w-full p-6 max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between border-b border-line pb-3 mb-4">
              <div>
                <h3 id="ocr-modal-title" className="text-lg font-semibold text-ink">
                  Extracted Document Text
                </h3>
                <p className="text-xs text-ink-soft">{doc?.original_filename}</p>
              </div>
              <button
                onClick={() => setOcrModalOpen(false)}
                className="text-ink-soft hover:text-ink text-xl font-bold p-1 cursor-pointer"
                aria-label="Close modal"
              >
                Ã—
              </button>
            </div>

            <div className="flex-1 overflow-y-auto mb-4 bg-paper/60 p-4 rounded-lg border border-line">
              <div className="bg-white p-4 rounded-md border border-line shadow-xs min-h-[160px]">
                <pre className="text-xs font-mono text-ink whitespace-pre-wrap break-words leading-relaxed select-text font-normal">
                  {extractedText}
                </pre>
              </div>
            </div>

            <div className="flex items-center justify-between pt-2 border-t border-line">
              <Button
                variant="secondary"
                size="sm"
                onClick={handleCopyText}
              >
                {copied ? <Check className="h-4 w-4 text-ok" /> : <Copy className="h-4 w-4" />}
                {copied ? "Copied to Clipboard" : "Copy Text"}
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={() => setOcrModalOpen(false)}
              >
                Close
              </Button>
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}

export default function DocumentsPage() {
  const { t } = useLanguage();
  const auth = useAuth();
  const resolveCurrentUser = auth?.resolveCurrentUser;
  const [identity, setIdentity] = useState(null);
  const [requirements, setRequirements] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const reqSeqRef = useRef(0);
  const [ocrDraft, setOcrDraft] = useState(() => getOcrAutofillDraft());

  const fetchRequirements = useCallback(async (citizenId) => {
    const seq = ++reqSeqRef.current;
    try {
      const response = await documentService.getRequirements(citizenId);
      if (seq !== reqSeqRef.current) return;
      setRequirements(response.data);
      setError(null);
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setError("Unable to load document requirements.");
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    let cancelled = false;

    const loadCitizen = async () => {
      try {
        const meData = resolveCurrentUser
          ? await resolveCurrentUser()
          : (await authService.me())?.data;
        if (cancelled) return;

        const citizenId = meData?.citizen_id;
        if (citizenId) {
          setIdentity({
            citizenId,
            fullName: meData?.citizen_name || meData?.full_name || "",
          });
          await fetchRequirements(citizenId);
          return;
        }
      } catch {}

      if (cancelled) return;
      const stored = getStoredCitizenId();
      if (!stored) {
        setLoading(false);
        return;
      }
      try {
        const [citResp] = await Promise.all([
          citizenService.get(stored),
          fetchRequirements(stored),
        ]);
        if (cancelled) return;
        setIdentity({ citizenId: citResp.data.citizen_id, fullName: citResp.data.full_name });
      } catch {
        if (!cancelled) {
          clearStoredCitizenId();
          setLoading(false);
        }
      }
    };
    loadCitizen();

    return () => {
      cancelled = true;
      reqSeqRef.current += 1;
    };
  }, [resolveCurrentUser, fetchRequirements]);

  if (loading) return <LoadingState label="Loading your documents..." />;
  if (error) return <ErrorState title="Error" message={error} />;

  let totalRequired = 0;
  let validCount = 0;
  let invalidCount = 0;
  let reviewCount = 0;
  let notUploadedCount = 0;

  if (identity) {
    Object.values(requirements || {}).forEach(reqs => {
      reqs.forEach(req => {
        if (req.required) {
          totalRequired++;
          if (!req.document) {
            notUploadedCount++;
          } else if (req.document.validation_status === "VALID") {
            validCount++;
          } else if (req.document.validation_status === "INVALID") {
            invalidCount++;
          } else if (req.document.validation_status === "REVIEW_REQUIRED") {
            reviewCount++;
          } else {
            notUploadedCount++;
          }
        }
      });
    });
  }

  return (
    <div className="max-w-[1040px]">
      <header className="border-b border-line pb-7 mb-8">
        <h1 className="text-[32px] leading-tight mb-3">{t("docs.title", "Your Documents")}</h1>
        <p className="max-w-[68ch] mb-3">
          {t("docs.ocr_intro")}
        </p>
      </header>

      <div className="mb-8">
        <DocumentTableUploader
          onDraftUpdated={() => setOcrDraft(getOcrAutofillDraft())}
          onVaultUpdated={() => {
            if (identity?.citizenId) {
              fetchRequirements(identity.citizenId);
            }
          }}
        />
      </div>

      {ocrDraft && Object.keys(ocrDraft.fields || {}).length > 0 && (
        <Card className="mb-8 border-amber-300 bg-amber-50/40">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-amber-200 pb-3 mb-3">
            <div>
              <h3 className="text-base font-semibold text-ink">
                {t("docs.collected_summary_title", { count: (ocrDraft.documents || []).length })}
              </h3>
              <p className="text-xs text-ink-soft">
                {t("docs.collected_summary_sub")}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  clearOcrAutofillDraft();
                  setOcrDraft(null);
                }}
                className="text-xs text-stone-600 hover:text-stone-900 px-2.5 py-1.5 rounded border border-stone-300 bg-white"
              >
                {t("docs.clear_draft")}
              </button>
              <Link
                to="/profile"
                className="rounded-md bg-amber-800 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-amber-900 transition-colors"
              >
                {t("docs.continue_profile_autofill")} &rarr;
              </Link>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
            {Object.entries(ocrDraft.fields).map(([key, val]) => (
              <div key={key} className="bg-white border border-stone-200 rounded px-2.5 py-1.5">
                <div className="text-[10px] uppercase text-stone-500 flex justify-between">
                  <span>{key.replace(/_/g, " ")}</span>
                  {ocrDraft.fieldConfidence?.[key] && (
                    <span className="text-emerald-700">
                      {Math.round(ocrDraft.fieldConfidence[key] * 100)}%
                    </span>
                  )}
                </div>
                <div className="font-medium text-stone-900 truncate">{String(val)}</div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {!identity ? (
        <Card className="bg-surface border-line text-sm text-ink-soft">
          {t("docs.profile_vault_hint_pre")} <Link to="/profile" className="underline text-amber-900 font-medium">{t("nav.my_profile")}</Link>, {t("docs.profile_vault_hint_post")}
        </Card>
      ) : (
        <>

      {totalRequired > 0 && (
        <Card className="mb-8 bg-surface border-accent">
          <h3 className="text-lg font-semibold mb-3">{t("docs.summary_title")}</h3>
          <p className="text-sm text-ink-soft mb-4">{t("docs.summary_total", { count: totalRequired })}</p>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
            <div className="flex items-center gap-2">
              <CheckCircle className="h-4 w-4 text-ok" />
              <span>{t("docs.valid_count", { count: validCount })}</span>
            </div>
            <div className="flex items-center gap-2">
              <XCircle className="h-4 w-4 text-excl" />
              <span>{t("docs.invalid_count", { count: invalidCount })}</span>
            </div>
            <div className="flex items-center gap-2">
              <Clock className="h-4 w-4 text-accent-ink" />
              <span>{t("docs.review_count", { count: reviewCount })}</span>
            </div>
            <div className="flex items-center gap-2">
              <span className="h-4 w-4 rounded-full border border-ink-soft flex-shrink-0" />
              <span>{t("docs.not_uploaded_count", { count: notUploadedCount })}</span>
            </div>
          </div>
        </Card>
      )}

      {Object.entries(requirements || {}).map(([domain, reqs]) => (
        <section key={domain} className="mb-10">
          <h2 className="text-2xl mb-4 font-semibold text-ink border-b border-line pb-2">
            {t("docs.section_suffix", { domain })}
          </h2>
          {reqs.length === 0 ? (
            <p className="text-ink-soft text-sm">{t("docs.none_required")}</p>
          ) : (
            <div className="space-y-4">
              {reqs.map((req) => (
                <DocumentUploadCard
                  key={req.type}
                  requirement={req}
                  citizenId={identity.citizenId}
                  onUploadComplete={() => fetchRequirements(identity.citizenId)}
                />
              ))}
            </div>
          )}
        </section>
      ))}
        </>
      )}
    </div>
  );
}
