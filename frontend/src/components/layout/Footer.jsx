import { useLanguage } from "../../i18n/LanguageContext";

export default function Footer() {
  const { t } = useLanguage();
  return (
    <footer className="border-t border-line mt-16 py-5 px-5 sm:px-7 text-center text-xs text-ink-soft">
      {t("footer.citizen")}
    </footer>
  );
}
