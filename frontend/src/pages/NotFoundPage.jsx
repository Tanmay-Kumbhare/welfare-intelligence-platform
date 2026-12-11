import Button from "../components/ui/Button";
import { useLanguage } from "../i18n/LanguageContext";

export default function NotFoundPage() {
  const { t } = useLanguage();
  return (
    <div className="text-center py-20">
      <h1 className="text-[1.875rem] mb-3">{t("common.page_not_found")}</h1>
      <p className="mb-6">{t("common.page_not_found_desc")}</p>
      <Button to="/" variant="primary">
        {t("common.back_home")}
      </Button>
    </div>
  );
}
