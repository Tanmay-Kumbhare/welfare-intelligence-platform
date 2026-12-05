import { useEffect, useState } from "react";
import Button from "../ui/Button";
import { ErrorState, LoadingState } from "../ui/StatusStates";
import { authService } from "../../services/api";
import { getUser, saveUser } from "../../services/auth";
import { useLanguage } from "../../i18n/LanguageContext";

export default function AdminGate({ children }) {
  const { t } = useLanguage();
  const [status, setStatus] = useState("loading"); // loading | admin | forbidden

  useEffect(() => {
    const cached = getUser();
    if (cached?.roles?.includes("ADMIN")) {
      setStatus("admin");
      return;
    }
    authService
      .me()
      .then((response) => {
        const data = response.data;
        saveUser({
          user_id: data.user_id,
          email: data.email,
          roles: data.roles || [],
        });
        setStatus(data.roles?.includes("ADMIN") ? "admin" : "forbidden");
      })
      .catch(() => setStatus("forbidden"));
  }, []);

  if (status === "loading") {
    return <LoadingState label={t("auth.checking_access")} />;
  }

  if (status === "forbidden") {
    return (
      <ErrorState
        title={t("auth.not_authorized_title")}
        message={t("auth.not_authorized_msg")}
        action={<Button to="/" variant="secondary">{t("common.back_home")}</Button>}
      />
    );
  }

  return children;
}
