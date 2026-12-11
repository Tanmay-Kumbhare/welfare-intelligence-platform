import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useLanguage } from "../i18n/LanguageContext";
import {
  UploadCloud,
  CheckCircle,
  XCircle,
  Clock,
  Trash2,
  Eye,
  Download,
  FileText,
  Copy,
  Check,
  GitCompare,
} from "lucide-react";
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

const FIELD_LABELS = {
  full_name: "Full Name",
  student_name: "Student Name",
  applicant_name: "Applicant Name",
  account_holder_name: "Account Holder Name",
  owner_name: "Owner / Khatedar Name",
  roll_number: "Roll Number",
  mother_name: "Mother's Name",
  father_name: "Father's / Guardian's Name",
  date_of_birth: "Date of Birth",
  gender: "Gender",
  document_number: "Document / ID Number",
  aadhaar_number: "Aadhaar Number",
  pan_number: "PAN Number",
  voter_id: "Voter ID",
  registration_number: "Registration Number",
  place_of_birth: "Place of Birth",
  examination_name: "Examination Name",
  examination_year: "Examination Year",
  academic_year: "Academic Year",
  year_of_study: "Year of Study / Semester",
  course: "Course / Qualification",
  school_name: "School Name",
  school_code: "School Code",
  institution_name: "Institution Name",
  overall_result: "Overall Result",
  percentage: "Percentage / Grade",
  cgpa: "CGPA",
  sgpa: "SGPA",
  annual_income: "Annual Income",
  financial_year: "Financial Year",
  issuing_authority: "Issuing Authority",
  certificate_number: "Certificate Number",
  validity_number: "Validity Certificate Number",
  issue_date: "Date of Issue",
  ration_card_number: "Ration / BPL Card Number",
  card_type: "Card Type",
  poverty_category: "Poverty Category",
  family_members_count: "Family Members Count",
  social_category: "Social Category",
  caste_name: "Caste / Community",
  udid_number: "UDID Number",
  disability_type: "Disability Type",
  disability_percentage: "Disability Percentage (%)",
  disability_status: "Disability Classification",
  bank_name: "Bank Name",
  bank_seeding_status: "Aadhaar-Bank Seeding Status",
  last_updated_date: "Last Updated Date",
  branch_name: "Branch Name",
  account_number: "Account Number",
  ifsc_code: "IFSC Code",
  micr_code: "MICR Code",
  cif_number: "CIF Number",
  survey_number: "Survey / Gat / Khata No.",
  land_holding_size: "Land Holding (Hectares)",
  land_area_display: "Recorded Land Area",
  farmer_id: "Farmer ID / PM-KISAN ID",
  village: "Village",
  taluka: "Taluka / Tehsil",
  udyam_number: "Udyam Registration Number",
  enterprise_name: "Enterprise / Business Name",
  enterprise_type: "Enterprise Size Category",
  major_activity: "Major Business Activity",
  date_of_incorporation: "Date of Incorporation",
  pin_code: "PIN Code",
  pincode: "PIN Code",
  district: "District",
  state: "State",
  address: "Address",
};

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
  const [processingExtraction, setProcessingExtraction] = useState(false);
  const [fetchingExtraction, setFetchingExtraction] = useState(false);
  const [extractionModalOpen, setExtractionModalOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [extractedData, setExtractedData] = useState(null);
  const [processingComparison, setProcessingComparison] = useState(false);
  const [fetchingComparison, setFetchingComparison] = useState(false);
  const [comparisonModalOpen, setComparisonModalOpen] = useState(false);
  const [comparisonData, setComparisonData] = useState(null);
  const [error, setError] = useState(null);
  const [uploadSuccess, setUploadSuccess] = useState(null);
  const doc = requirement.document;
  const reqName = language === "en" ? (requirement.name || documentLabel(requirement.type, t)) : (documentLabel(requirement.type, t) || requirement.name);

  useEffect(() => {
    let active = true;
    if (!detailsOpen || !doc?.document_id || doc.extraction_status !== "COMPLETED") {
      return () => { active = false; };
    }
    if (extractedData !== null || typeof documentService.getExtraction !== "function") {
      return () => { active = false; };
    }
    Promise.resolve(documentService.getExtraction(citizenId, doc.document_id))
      .then((response) => {
        if (active) setExtractedData(response?.data?.extracted_data || {});
      })
      .catch(() => {
        if (active) setExtractedData(null);
      });
    return () => { active = false; };
  }, [detailsOpen, citizenId, doc?.document_id, doc?.extraction_status, extractedData]);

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

  const handleExtractData = async () => {
    if (!doc?.document_id || processingExtraction || uploading || deleting) return;
    setProcessingExtraction(true);
    setError(null);
    setUploadSuccess(null);
    try {
      const response = await documentService.extractData(citizenId, doc.document_id);
      if (response.data?.extraction_status === "COMPLETED") {
        setUploadSuccess("Structured data extracted successfully.");
        if (response.data?.extracted_data) {
          setExtractedData(response.data.extracted_data);
          setExtractionModalOpen(true);
        }
      } else if (response.data?.extraction_status === "FAILED") {
        setError(response.data?.extraction_error || "Structured data extraction failed.");
      }
      onUploadComplete();
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to process structured data extraction.");
    } finally {
      setProcessingExtraction(false);
    }
  };

  const handleViewExtractedData = async () => {
    if (!doc?.document_id || fetchingExtraction) return;
    setFetchingExtraction(true);
    setError(null);
    try {
      const response = await documentService.getExtraction(citizenId, doc.document_id);
      setExtractedData(response.data?.extracted_data || {});
      setExtractionModalOpen(true);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load extracted data.");
    } finally {
      setFetchingExtraction(false);
    }
  };

  const handleCompareWithProfile = async () => {
    if (!doc?.document_id || processingComparison || uploading || deleting) return;
    setProcessingComparison(true);
    setError(null);
    setUploadSuccess(null);
    try {
      const response = await documentService.compareWithProfile(citizenId, doc.document_id);
      setComparisonData(response.data?.comparison_data || {});
      setComparisonModalOpen(true);
      onUploadComplete();
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to compare document data with profile.");
    } finally {
      setProcessingComparison(false);
    }
  };

  const handleViewComparison = async () => {
    if (!doc?.document_id || fetchingComparison) return;
    setFetchingComparison(true);
    setError(null);
    try {
      const response = await documentService.getComparison(citizenId, doc.document_id);
      setComparisonData(response.data?.comparison_data || {});
      setComparisonModalOpen(true);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load comparison results.");
    } finally {
      setFetchingComparison(false);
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
      const uploadResponse = await documentService.upload(citizenId, {
        requirement_type: requirement.type,
        filename: file.name,
        content_type: file.type || "application/octet-stream",
        content_base64: base64,
      });
      const documentId = uploadResponse?.data?.document_id;
      setFile(null);
      let successMessage = t("docs.upload_success");
      if (documentId) {
        try {
          const ocrResponse = await documentService.triggerOCR(citizenId, documentId);
          if (ocrResponse.data?.ocr_status === "COMPLETED") {
            const extractionResponse = await documentService.extractData(citizenId, documentId);
            if (extractionResponse.data?.extraction_status === "COMPLETED") {
              successMessage = "Document uploaded and extracted details saved.";
            }
          }
        } catch {
          successMessage = "Document uploaded. Text or data extraction needs attention.";
        }
      }
      setUploadSuccess(successMessage);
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

  const isBusy = uploading || deleting || viewing || downloading || processingOcr || fetchingOcrText || processingExtraction || fetchingExtraction || processingComparison || fetchingComparison;

  return (
    <Card className="mb-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h3 className="text-lg font-medium text-ink flex flex-wrap items-center gap-2">
            <span>{reqName}</span>
            {requirement.required ? (
              <Badge variant="excl">{t("common.required")}</Badge>
            ) : (
              <Badge variant="neutral">{t("common.optional")}</Badge>
            )}
            {requirement.domainLabel && (
              <Badge variant="neutral">{requirement.domainLabel}</Badge>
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

                {/* Processing Pipelines Status Box */}
                <div className="mt-3 pt-3 border-t border-line text-xs space-y-2">
                  {/* OCR Status */}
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
                    <div className="mt-1 p-2 bg-white rounded border border-line text-excl-ink font-mono text-[11px] break-words">
                      {doc.ocr_error}
                    </div>
                  )}

                  {/* Structured Data Extraction Status */}
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink-soft">Structured Data:</span>
                    {doc.extraction_status === "COMPLETED" && (
                      <Badge variant="ok">DATA EXTRACTED</Badge>
                    )}
                    {doc.extraction_status === "PROCESSING" && (
                      <Badge variant="neutral">EXTRACTING...</Badge>
                    )}
                    {doc.extraction_status === "FAILED" && (
                      <Badge variant="excl">EXTRACTION FAILED</Badge>
                    )}
                    {(!doc.extraction_status || doc.extraction_status === "NOT_PROCESSED") && (
                      <Badge variant="neutral">NOT EXTRACTED</Badge>
                    )}
                  </div>
                  {doc.extraction_status === "FAILED" && doc.extraction_error && (
                    <div className="mt-1 p-2 bg-white rounded border border-line text-excl-ink font-mono text-[11px] break-words">
                      {doc.extraction_error}
                    </div>
                  )}

                  {/* Profile Comparison Status */}
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink-soft">Profile Comparison:</span>
                    {doc.comparison_status === "CONSISTENT" && (
                      <Badge variant="ok">CONSISTENT</Badge>
                    )}
                    {doc.comparison_status === "DISCREPANCY_DETECTED" && (
                      <Badge variant="excl">DISCREPANCY DETECTED</Badge>
                    )}
                    {doc.comparison_status === "INSUFFICIENT_DATA" && (
                      <Badge variant="neutral">INSUFFICIENT DATA</Badge>
                    )}
                    {(!doc.comparison_status || doc.comparison_status === "NOT_COMPARED") && (
                      <Badge variant="neutral">NOT COMPARED</Badge>
                    )}
                  </div>
                </div>
                {doc.extraction_status === "COMPLETED" && (
                  <details
                    className="mt-3 rounded-md border border-line bg-white p-3"
                    onToggle={(e) => setDetailsOpen(e.currentTarget.open)}
                  >
                    <summary className="cursor-pointer text-sm font-semibold text-ink">Complete extracted result</summary>
                    {detailsOpen && (!extractedData ? (
                      <p className="mt-2 text-xs text-ink-soft">Loading saved extraction...</p>
                    ) : (
                      <div className="mt-3 space-y-3">
                        {Object.entries(extractedData)
                          .filter(([key, value]) => !["subjects", "subject_marks"].includes(key) && value !== null && value !== undefined && value !== "")
                          .length > 0 && (
                          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-2 text-xs">
                            {Object.entries(extractedData)
                              .filter(([key, value]) => !["subjects", "subject_marks"].includes(key) && value !== null && value !== undefined && value !== "")
                              .map(([key, value]) => (
                                <div key={key} className="flex justify-between gap-3 border-b border-line/70 pb-1">
                                  <dt className="font-medium text-ink-soft">{FIELD_LABELS[key] || key.replace(/_/g, " ")}</dt>
                                  <dd className="text-right text-ink break-words">{key === "annual_income" && typeof value === "number" ? `₹${value.toLocaleString("en-IN")}` : typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
                                </div>
                              ))}
                          </dl>
                        )}
                        {(() => {
                          const subjects = extractedData.subjects || extractedData.subject_marks || [];
                          if (!subjects.length) return null;
                          return (
                            <div className="overflow-x-auto rounded border border-line">
                              <table className="w-full text-xs text-left">
                                <thead className="bg-paper text-ink-soft"><tr><th className="p-2">Subject</th><th className="p-2">Max marks</th><th className="p-2">Marks obtained</th><th className="p-2">Grade</th></tr></thead>
                                <tbody className="divide-y divide-line">{subjects.map((subject, index) => <tr key={`${subject.subject_code || subject.subject_name || index}-${index}`}><td className="p-2">{subject.subject_name || subject.name || "—"}</td><td className="p-2">{subject.max_marks ?? "—"}</td><td className="p-2">{subject.total_marks ?? subject.marks_obtained ?? subject.marks ?? "—"}</td><td className="p-2">{subject.grade || "—"}</td></tr>)}</tbody>
                              </table>
                            </div>
                          );
                        })()}
                      </div>
                    ))}
                  </details>
                )}
              </div>
            ) : (
              <p className="text-sm text-ink-soft flex items-center gap-2">
                <XCircle className="h-4 w-4 text-ink-soft" /> {t("docs.not_uploaded_label", "Not uploaded")}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-2 min-w-[220px]">
          <input
            type="file"
            id={`file-${requirement.type}`}
            aria-label={`Upload ${reqName}`}
            className="sr-only"
            onChange={handleFileChange}
            disabled={uploading || deleting}
          />
          <label
            htmlFor={`file-${requirement.type}`}
            className={`inline-flex items-center justify-center gap-2 rounded-lg border border-line bg-surface-soft px-4 py-2 text-sm font-medium text-ink transition-colors ${
              uploading || deleting
                ? "opacity-50 cursor-not-allowed"
                : "cursor-pointer hover:border-[#B4691E] hover:bg-accent-tint/50"
            }`}
          >
            <UploadCloud className="h-4 w-4 text-accent-ink shrink-0" aria-hidden="true" />
            <span className="truncate max-w-[175px]">
              {file
                ? file.name
                : doc
                  ? t("docs.choose_replacement", "Choose PDF / JPG")
                  : t("docs.upload_pdf_jpg", "Upload PDF / JPG")}
            </span>
          </label>
          {file && (
            <Button onClick={handleUpload} disabled={uploading || deleting}>
              {uploading ? t("docs.uploading") : doc ? t("docs.replace") : t("docs.upload")}
            </Button>
          )}
          {doc && (
            <div className="flex flex-col gap-1.5 mt-1">
              {/* Document Viewing and Downloading */}
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => handleViewOrDownload("view")}
                  disabled={isBusy}
                  className="flex-1"
                >
                  <Eye className="h-4 w-4" /> {viewing ? t("docs.opening") : t("docs.view")}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => handleViewOrDownload("download")}
                  disabled={isBusy}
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
                  disabled={isBusy}
                  className="w-full"
                >
                  <FileText className="h-4 w-4" /> {fetchingOcrText ? t("docs.loading_text") : t("docs.view_extracted_text")}
                </Button>
              ) : (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleTriggerOCR}
                  disabled={isBusy}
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

              {/* Structured Data Action: Extract Data or View Extracted Data */}
              {doc.extraction_status === "COMPLETED" ? (
                <div className="flex items-center gap-1.5 w-full">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={handleViewExtractedData}
                    disabled={isBusy}
                    className="flex-1"
                  >
                    <FileText className="h-4 w-4" /> {fetchingExtraction ? "Loading Data..." : "View Extracted Data"}
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={handleExtractData}
                    disabled={isBusy}
                    className="flex-1"
                    title="Re-run structured data extraction"
                  >
                    <Clock className="h-4 w-4" /> {processingExtraction ? "Extracting..." : "Re-extract"}
                  </Button>
                </div>
              ) : (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleExtractData}
                  disabled={isBusy || doc.ocr_status !== "COMPLETED"}
                  className="w-full"
                  title={doc.ocr_status !== "COMPLETED" ? "Extract OCR text first" : "Extract structured data"}
                >
                  <FileText className="h-4 w-4" />{" "}
                  {processingExtraction
                    ? "Extracting Data..."
                    : doc.extraction_status === "FAILED"
                    ? "Retry Data Extraction"
                    : "Extract Data"}
                </Button>
              )}

              {/* Profile Comparison Action: Compare With Profile or View Comparison */}
              {doc.comparison_status && doc.comparison_status !== "NOT_COMPARED" ? (
                <div className="flex items-center gap-1.5 w-full">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={handleViewComparison}
                    disabled={isBusy}
                    className="flex-1"
                  >
                    <GitCompare className="h-4 w-4" /> {fetchingComparison ? "Loading..." : "View Comparison"}
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={handleCompareWithProfile}
                    disabled={isBusy}
                    className="flex-1"
                    title="Re-run comparison against profile"
                  >
                    <Clock className="h-4 w-4" /> {processingComparison ? "Comparing..." : "Re-compare"}
                  </Button>
                </div>
              ) : (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleCompareWithProfile}
                  disabled={isBusy || doc.ocr_status !== "COMPLETED"}
                  className="w-full"
                  title={doc.ocr_status !== "COMPLETED" ? "Extract OCR text first" : "Compare with profile"}
                >
                  <GitCompare className="h-4 w-4" />{" "}
                  {processingComparison ? "Comparing..." : "Compare With Profile"}
                </Button>
              )}

              <Button
                variant="danger"
                size="sm"
                onClick={handleDelete}
                disabled={isBusy}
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

      {/* Extracted Structured Data Modal */}
      {extractionModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="extraction-modal-title"
        >
          <div className="bg-white rounded-lg border border-line shadow-2xl max-w-2xl md:max-w-3xl w-full p-6 max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between border-b border-line pb-3 mb-4">
              <div>
                <h3 id="extraction-modal-title" className="text-lg font-semibold text-ink">
                  Extracted Structured Data
                </h3>
                <p className="text-xs text-ink-soft">{doc?.original_filename}</p>
              </div>
              <button
                onClick={() => setExtractionModalOpen(false)}
                className="text-ink-soft hover:text-ink text-xl font-bold p-1 cursor-pointer"
                aria-label="Close modal"
              >
                ×
              </button>
            </div>

            <div className="flex-1 overflow-y-auto mb-4 space-y-4">
              {(() => {
                const subjects = extractedData?.subjects || extractedData?.subject_marks || [];
                const displayEntries = Object.entries(extractedData || {}).filter(([key, val]) => {
                  if (key === "subjects" || key === "subject_marks") return false;
                  if (key === "full_name" && (extractedData?.student_name || extractedData?.applicant_name || extractedData?.account_holder_name || extractedData?.owner_name)) return false;
                  if (key === "institution_name" && extractedData?.school_name) return false;
                  if (key === "land_holding_size" && extractedData?.land_area_display) return false;
                  if (val === null || val === undefined) return false;
                  if (typeof val === "string" && val.trim() === "") return false;
                  return true;
                });

                if (displayEntries.length === 0 && subjects.length === 0) {
                  return (
                    <p className="text-xs text-ink-soft italic p-4 text-center bg-paper/50 rounded border border-line">
                      No structured fields were extracted from this document.
                    </p>
                  );
                }

                return (
                  <>
                    {/* Basic structured fields */}
                    {displayEntries.length > 0 && (
                      <div className="border border-line rounded-md overflow-hidden bg-white">
                        <table className="w-full text-xs text-left">
                          <thead className="bg-paper border-b border-line font-medium text-ink-soft">
                            <tr>
                              <th className="py-2.5 px-3">Field</th>
                              <th className="py-2.5 px-3">Extracted Value</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-line">
                            {displayEntries.map(([key, val]) => (
                              <tr key={key} className="hover:bg-paper/40">
                                <td className="py-2 px-3 font-semibold text-ink-soft whitespace-nowrap">
                                  {FIELD_LABELS[key] || key.replace(/_/g, " ").replace(/\b\w/g, (l) => l.toUpperCase())}
                                </td>
                                <td className="py-2 px-3 font-mono text-ink">
                                  {key === "overall_result" ? (
                                    <Badge variant={String(val).toUpperCase() === "PASS" || String(val).toUpperCase() === "PASSED" ? "ok" : "excl"}>
                                      {String(val)}
                                    </Badge>
                                  ) : key === "examination_year" || key === "academic_year" ? (
                                    String(val)
                                  ) : key === "annual_income" && typeof val === "number" ? (
                                    `₹${val.toLocaleString("en-IN")}`
                                  ) : (key === "percentage" || key === "disability_percentage") && typeof val === "number" ? (
                                    `${val}%`
                                  ) : typeof val === "number" ? (
                                    val.toLocaleString("en-IN")
                                  ) : typeof val === "object" ? (
                                    JSON.stringify(val)
                                  ) : (
                                    String(val)
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}

                    {/* Subject-wise Marks Table */}
                    {subjects.length > 0 && (() => {
                      const hasMaxMarks = subjects.some((s) => s.max_marks !== null && s.max_marks !== undefined);
                      return (
                        <div className="border border-line rounded-md overflow-hidden bg-white">
                          <div className="bg-paper px-3 py-2 border-b border-line font-semibold text-ink text-xs">
                            Subject-wise Marks
                          </div>
                          <table className="w-full text-xs text-left">
                            <thead className="bg-paper/50 border-b border-line text-ink-soft">
                              <tr>
                                <th className="py-2 px-3">Subject</th>
                                <th className="py-2 px-3 text-center">Theory</th>
                                <th className="py-2 px-3 text-center">Practical / IA</th>
                                {hasMaxMarks && <th className="py-2 px-3 text-center">Max Marks</th>}
                                <th className="py-2 px-3 text-center">Total Marks</th>
                                <th className="py-2 px-3 text-center">Grade</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-line">
                              {subjects.map((subj, idx) => (
                                <tr key={idx} className="hover:bg-paper/30">
                                  <td className="py-2 px-3 font-medium text-ink">
                                    {subj.subject_code ? `${subj.subject_code} - ` : ""}{subj.subject_name}
                                  </td>
                                  <td className="py-2 px-3 font-mono text-center text-ink">{subj.theory_marks !== null && subj.theory_marks !== undefined ? subj.theory_marks : "—"}</td>
                                  <td className="py-2 px-3 font-mono text-center text-ink">{subj.practical_marks !== null && subj.practical_marks !== undefined ? subj.practical_marks : "—"}</td>
                                  {hasMaxMarks && (
                                    <td className="py-2 px-3 font-mono text-center text-ink">{subj.max_marks !== null && subj.max_marks !== undefined ? subj.max_marks : "—"}</td>
                                  )}
                                  <td className="py-2 px-3 font-mono text-center font-bold text-ink">{subj.total_marks !== null && subj.total_marks !== undefined ? subj.total_marks : "—"}</td>
                                  <td className="py-2 px-3 font-mono text-center text-ink">{subj.grade ?? "—"}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      );
                    })()}
                  </>
                );
              })()}
              <p className="text-[11px] text-ink-soft mt-3 italic">
                Note: Structured fields are extracted deterministically from OCR text. Extracted data does not alter citizen profile facts.
              </p>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-line">
              <Button
                variant="primary"
                size="sm"
                onClick={() => setExtractionModalOpen(false)}
              >
                Close
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Comparison Results Modal */}
      {comparisonModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="comparison-modal-title"
        >
          <div className="bg-white rounded-lg border border-line shadow-2xl max-w-3xl w-full p-6 max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between border-b border-line pb-3 mb-4">
              <div className="flex items-center gap-3">
                <div>
                  <h3 id="comparison-modal-title" className="text-lg font-semibold text-ink">
                    Profile Comparison Results
                  </h3>
                  <p className="text-xs text-ink-soft">{doc?.original_filename}</p>
                </div>
                {comparisonData?.overall_status === "CONSISTENT" && (
                  <Badge variant="ok">CONSISTENT</Badge>
                )}
                {comparisonData?.overall_status === "DISCREPANCY_DETECTED" && (
                  <Badge variant="excl">DISCREPANCY DETECTED</Badge>
                )}
                {comparisonData?.overall_status === "INSUFFICIENT_DATA" && (
                  <Badge variant="neutral">INSUFFICIENT DATA</Badge>
                )}
              </div>
              <button
                onClick={() => setComparisonModalOpen(false)}
                className="text-ink-soft hover:text-ink text-xl font-bold p-1 cursor-pointer"
                aria-label="Close modal"
              >
                ×
              </button>
            </div>

            <div className="flex-1 overflow-y-auto mb-4 space-y-4">
              {/* Summary metrics */}
              {comparisonData?.summary && (
                <div className="grid grid-cols-4 gap-2 bg-paper/60 p-3 rounded border border-line text-xs text-center">
                  <div>
                    <p className="text-ink-soft">Evaluated</p>
                    <p className="font-semibold text-ink">{comparisonData.summary.total_evaluated}</p>
                  </div>
                  <div>
                    <p className="text-ok">Matches</p>
                    <p className="font-semibold text-ok">{comparisonData.summary.matched_count}</p>
                  </div>
                  <div>
                    <p className="text-excl">Mismatches</p>
                    <p className="font-semibold text-excl">{comparisonData.summary.mismatched_count}</p>
                  </div>
                  <div>
                    <p className="text-ink-soft">Not Available</p>
                    <p className="font-semibold text-ink-soft">{comparisonData.summary.not_available_count}</p>
                  </div>
                </div>
              )}

              {/* Comparison table */}
              {comparisonData?.fields && comparisonData.fields.length > 0 ? (
                <div className="border border-line rounded-md overflow-hidden bg-white">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-paper border-b border-line font-medium text-ink-soft">
                      <tr>
                        <th className="py-2.5 px-3">Field</th>
                        <th className="py-2.5 px-3">Extracted Value</th>
                        <th className="py-2.5 px-3">Profile Value</th>
                        <th className="py-2.5 px-3 text-center">Result</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {comparisonData.fields.map((field) => (
                        <tr key={field.field_key} className="hover:bg-paper/40">
                          <td className="py-2.5 px-3">
                            <div className="font-semibold text-ink">{field.field_label}</div>
                            {field.message && (
                              <div className="text-[11px] text-ink-soft mt-0.5">{field.message}</div>
                            )}
                          </td>
                          <td className="py-2.5 px-3 font-mono text-ink">
                            {field.extracted_value !== null && field.extracted_value !== undefined ? (
                              typeof field.extracted_value === "number" ? field.extracted_value.toLocaleString("en-IN") : String(field.extracted_value)
                            ) : (
                              <span className="text-ink-soft italic font-sans">—</span>
                            )}
                          </td>
                          <td className="py-2.5 px-3 font-mono text-ink">
                            {field.profile_value !== null && field.profile_value !== undefined ? (
                              typeof field.profile_value === "number" ? field.profile_value.toLocaleString("en-IN") : String(field.profile_value)
                            ) : (
                              <span className="text-ink-soft italic font-sans">—</span>
                            )}
                          </td>
                          <td className="py-2.5 px-3 text-center">
                            <Badge
                              variant={
                                field.result === "MATCH"
                                  ? "ok"
                                  : field.result === "MISMATCH"
                                  ? "excl"
                                  : "neutral"
                              }
                            >
                              {field.result}
                            </Badge>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-xs text-ink-soft italic p-4 text-center bg-paper/50 rounded border border-line">
                  No comparison fields are available for this document.
                </p>
              )}

              <div className="p-2.5 bg-paper/50 rounded border border-line text-[11px] text-ink-soft leading-relaxed">
                <strong>Audit Notice:</strong> Profile comparison is deterministic and advisory. It highlights potential discrepancies for verification review without modifying citizen profile facts or changing document validation status.
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-line">
              <Button
                variant="primary"
                size="sm"
                onClick={() => setComparisonModalOpen(false)}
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

  // Group requirements cleanly into Required Documents and Optional Documents
  const unifiedMap = new Map();
  if (identity) {
    Object.entries(requirements || {}).forEach(([domain, reqs]) => {
      reqs.forEach((req) => {
        const existing = unifiedMap.get(req.type);
        if (!existing) {
          unifiedMap.set(req.type, { ...req, domainLabel: domain });
        } else {
          unifiedMap.set(req.type, {
            ...existing,
            required: existing.required || req.required,
            document: existing.document || req.document,
          });
        }
      });
    });
  }
  const unifiedRequirements = Array.from(unifiedMap.values());
  const requiredDocsList = unifiedRequirements.filter((r) => r.required);
  const optionalDocsList = unifiedRequirements.filter((r) => !r.required);

  return (
    <div className="max-w-[1040px]">
      <header className="border-b border-line pb-7 mb-8">
        <h1 className="text-[2rem] leading-tight mb-3">{t("docs.title", "Your Documents")}</h1>
        <p className="max-w-[68ch] mb-3">
          {t("docs.ocr_intro")}
        </p>
      </header>

      {!identity && (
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
      )}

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

      <section className="mb-10">
        <h2 className="text-xl sm:text-2xl mb-4 font-semibold text-ink border-b border-line pb-2 flex items-center justify-between">
          <span>{t("docs.required_group", "Required Documents")}</span>
          <span className="text-sm font-mono font-normal text-ink-soft tabular-nums">({requiredDocsList.length})</span>
        </h2>
        {requiredDocsList.length === 0 ? (
          <p className="text-ink-soft text-sm">{t("docs.none_required")}</p>
        ) : (
          <div className="space-y-4">
            {requiredDocsList.map((req) => (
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

      {optionalDocsList.length > 0 && (
        <section className="mb-10">
          <h2 className="text-xl sm:text-2xl mb-4 font-semibold text-ink border-b border-line pb-2 flex items-center justify-between">
            <span>{t("docs.optional_group", "Optional Documents")}</span>
            <span className="text-sm font-mono font-normal text-ink-soft tabular-nums">({optionalDocsList.length})</span>
          </h2>
          <div className="space-y-4">
            {optionalDocsList.map((req) => (
              <DocumentUploadCard
                key={req.type}
                requirement={req}
                citizenId={identity.citizenId}
                onUploadComplete={() => fetchRequirements(identity.citizenId)}
              />
            ))}
          </div>
        </section>
      )}
        </>
      )}
    </div>
  );
}
