import { AlertTriangle, Inbox, Loader2 } from "lucide-react";
import { useLanguage } from "../../i18n/LanguageContext";
import Button from "./Button";

export function LoadingState({ label }) {
  const { t } = useLanguage();
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-20 text-ink-soft">
      <Loader2 className="h-5 w-5 animate-spin text-accent" />
      <p className="text-sm">{label || t("common.loading")}</p>
    </div>
  );
}

export function ErrorState({ title, message, onRetry }) {
  const { t } = useLanguage();
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-20 text-center px-4 border border-line bg-paper-raised">
      <AlertTriangle className="h-7 w-7 text-excl" />
      <h3 className="text-base font-semibold text-ink">
        {title || t("common.something_wrong")}
      </h3>
      <p className="max-w-md text-sm text-ink-soft">
        {message || t("common.server_error_msg")}
      </p>
      {onRetry && (
        <Button variant="secondary" size="sm" onClick={onRetry} className="mt-2">
          {t("common.retry")}
        </Button>
      )}
    </div>
  );
}

export function EmptyState({ title, message = "", action }) {
  const { t } = useLanguage();
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-16 text-center px-4 border border-line bg-paper-raised">
      <Inbox className="h-6 w-6 text-ink-soft" />
      <h3 className="text-base font-semibold text-ink">
        {title || t("common.nothing_here")}
      </h3>
      {message && <p className="max-w-md text-sm text-ink-soft">{message}</p>}
      {action}
    </div>
  );
}
