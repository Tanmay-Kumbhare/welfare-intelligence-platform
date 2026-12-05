import { useEffect, useState } from "react";
import { UploadCloud, CheckCircle, XCircle, Clock, Trash2 } from "lucide-react";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import Badge from "../components/ui/Badge";
import { LoadingState, ErrorState } from "../components/ui/StatusStates";
import { useLanguage } from "../i18n/LanguageContext";
import { authService, citizenService, documentService } from "../services/api";
import { getStoredCitizenId, clearStoredCitizenId } from "../utils/citizenStorage";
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
  const [error, setError] = useState(null);
  const [uploadSuccess, setUploadSuccess] = useState(null);
  const doc = requirement.document;
  const reqName = language === "en" ? (requirement.name || documentLabel(requirement.type, t)) : (documentLabel(requirement.type, t) || requirement.name);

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

                <div className="mt-2 text-sm text-ink bg-surface p-3 rounded border border-line">
                  <p className="font-semibold mb-1">{t("docs.validation_msg")}</p>
                  <span className={doc.validation_status === "INVALID" ? "text-excl-ink" : "text-ink"}>{doc.validation_message}</span>
                </div>
                
                <div className="text-xs text-ink-soft mt-3 notranslate" translate="no">{t("docs.file_label")} {doc.original_filename}</div>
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
            className="text-sm text-ink-soft file:mr-4 file:py-2 file:px-4 file:rounded file:border-0 file:text-sm file:font-medium file:bg-surface file:text-ink hover:file:bg-line cursor-pointer disabled:opacity-50"
            onChange={handleFileChange}
            disabled={uploading || deleting}
          />
          {file && (
            <Button onClick={handleUpload} disabled={uploading || deleting}>
              {uploading ? t("docs.uploading") : doc ? t("docs.replace") : t("docs.upload")}
            </Button>
          )}
          {doc && (
            <Button
              variant="danger"
              size="sm"
              onClick={handleDelete}
              disabled={uploading || deleting}
              className="mt-1"
            >
              {deleting ? t("docs.deleting") : t("docs.delete")}
            </Button>
          )}
          {uploadSuccess && <p className="text-xs text-ok-ink mt-1 font-medium">{uploadSuccess}</p>}
          {error && <p className="text-xs text-excl-ink mt-1">{error}</p>}
        </div>
      </div>
    </Card>
  );
}

export default function DocumentsPage() {
  const { t } = useLanguage();
  const [identity, setIdentity] = useState(null);
  const [requirements, setRequirements] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const fetchRequirements = async (citizenId) => {
    try {
      const response = await documentService.getRequirements(citizenId);
      setRequirements(response.data);
    } catch (err) {
      setError("Unable to load document requirements.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const loadCitizen = async () => {
      try {
        const me = await authService.me();
        const citizenId = me.data?.citizen_id;
        if (citizenId) {
          const response = await citizenService.get(citizenId);
          setIdentity({ citizenId: response.data.citizen_id, fullName: response.data.full_name });
          fetchRequirements(response.data.citizen_id);
          return;
        }
      } catch {}
      
      const stored = getStoredCitizenId();
      if (!stored) {
        setLoading(false);
        return;
      }
      try {
        const response = await citizenService.get(stored);
        setIdentity({ citizenId: response.data.citizen_id, fullName: response.data.full_name });
        fetchRequirements(response.data.citizen_id);
      } catch {
        clearStoredCitizenId();
        setLoading(false);
      }
    };
    loadCitizen();
  }, []);

  if (loading) return <LoadingState label={t("docs.loading")} />;
  if (!identity) return <ErrorState title={t("docs.profile_not_found")} message={t("docs.create_profile_first")} />;
  if (error) return <ErrorState title="Error" message={error} />;

  let totalRequired = 0;
  let validCount = 0;
  let invalidCount = 0;
  let reviewCount = 0;
  let notUploadedCount = 0;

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

  return (
    <div className="max-w-[800px]">
      <header className="border-b border-line pb-7 mb-8">
        <h1 className="text-[32px] leading-tight mb-3">{t("docs.title")}</h1>
        <p className="max-w-[68ch] mb-3">
          {t("docs.subtitle")}
        </p>
      </header>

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
    </div>
  );
}
