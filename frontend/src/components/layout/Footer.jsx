import { useLanguage } from "../../i18n/LanguageContext";

export default function Footer() {
  const { t } = useLanguage();
  return (
    <footer className="border-t border-line mt-10 py-5 pb-20 sm:pb-6 px-4 sm:px-6 text-center text-xs text-ink-soft">
      {t("footer.citizen")}
    </footer>
  );
}
