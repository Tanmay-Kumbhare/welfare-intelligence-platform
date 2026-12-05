import { useState } from "react";
import { useNavigate, Link } from "react-router-dom";
import Button from "../../components/ui/Button";
import Input from "../../components/ui/Input";
import PasswordInput from "../../components/ui/PasswordInput";
import { extractApiErrorMessage } from "../../utils/apiError";
import Select from "../../components/ui/Select";
import Card from "../../components/ui/Card";
import { GoogleIcon, DigiLockerIcon } from "../../components/auth/AuthIcons";
import { useLanguage } from "../../i18n/LanguageContext";
import { valueLabel } from "../../utils/ruleFormat";
import { authService } from "../../services/api";
import { saveToken, saveUser } from "../../services/auth";
import {
  buildFullName,
  calculateAge,
  hasNoErrors,
  translateValidationError,
  validateDob,
  validateEmail,
  validateFirstName,
  validateIncome,
  validateLastName,
  validateMiddleName,
  validateMobile,
} from "../../utils/profileValidation";

export default function RegisterPage() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const [form, setForm] = useState({
    // Name parts — composed into full_name before sending to the API.
    firstName: "",
    middleName: "",
    lastName: "",
    // Account credentials
    email: "",
    password: "",
    // Identity / contact
    date_of_birth: "",
    gender: "",
    citizen_type: "GENERAL",
    mobile_number: "",
    // Demographic
    education_level: "",
    occupation: "",
    family_size: "",
    marital_status: "",
    social_category: "",
    disability_status: "NONE",
    // Financial
    annual_income: "",
    employment_status: "",
    income_source: "",
    poverty_category: "",
    land_holding_size: "",
    is_bpl_card_holder: false,
    is_income_tax_payer: false,
    // Location
    state: "",
    district: "",
    village_city: "",
    area_type: "",
  });

  // Per-field error messages.  null = valid (or untouched).
  const [fieldErrors, setFieldErrors] = useState({});
  // Top-level form-wide error (e.g. API error).
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [loadingGoogle, setLoadingGoogle] = useState(false);
  const [loadingDigiLocker, setLoadingDigiLocker] = useState(false);

  const handleGoogleLogin = async () => {
    setError("");
    setLoadingGoogle(true);
    try {
      sessionStorage.setItem("oauth_provider", "GOOGLE");
      sessionStorage.setItem("oauth_redirect_path", "/profile");
      const response = await authService.getGoogleAuthUrl("/profile");
      const { url, state, code_verifier } = response.data;
      sessionStorage.setItem("oauth_state", state);
      if (code_verifier) {
        sessionStorage.setItem("oauth_code_verifier", code_verifier);
      }
      window.location.href = url;
    } catch (requestError) {
      setLoadingGoogle(false);
      setError(
        extractApiErrorMessage(
          requestError,
          "Google sign-up is not configured yet. Please use email and password."
        )
      );
    }
  };

  const handleDigiLockerLogin = async () => {
    setError("");
    setLoadingDigiLocker(true);
    try {
      sessionStorage.setItem("oauth_provider", "DIGILOCKER");
      sessionStorage.setItem("oauth_redirect_path", "/profile");
      const response = await authService.getDigiLockerAuthUrl("/profile");
      const { url, state, code_verifier } = response.data;
      sessionStorage.setItem("oauth_state", state);
      if (code_verifier) {
        sessionStorage.setItem("oauth_code_verifier", code_verifier);
      }
      window.location.href = url;
    } catch (requestError) {
      setLoadingDigiLocker(false);
      setError(
        extractApiErrorMessage(
          requestError,
          "DigiLocker sign-up is not configured yet. Please use email and password."
        )
      );
    }
  };

  const anyLoading = loading || loadingGoogle || loadingDigiLocker;

  const update = (next) => setForm((current) => ({ ...current, ...next }));

  // Re-validate a single field on every change and clear the error once valid.
  const touch = (field, validatorFn, value) => {
    const err = validatorFn(value);
    setFieldErrors((current) => ({ ...current, [field]: err }));
  };

  // Derived display-only age from DOB.
  const age = calculateAge(form.date_of_birth);

  const submit = async (event) => {
    event.preventDefault();
    setError("");

    // Validate all fields that need it.
    const errors = {
      firstName: validateFirstName(form.firstName),
      middleName: validateMiddleName(form.middleName),
      lastName: validateLastName(form.lastName),
      email: validateEmail(form.email, { required: true }),
      mobile_number: validateMobile(form.mobile_number),
      date_of_birth: validateDob(form.date_of_birth),
      annual_income: validateIncome(form.annual_income),
    };

    if (!form.password) {
      errors.password = "Password is required.";
    }

    setFieldErrors(errors);

    if (!hasNoErrors(errors)) {
      setError("Please correct the highlighted fields before continuing.");
      return;
    }

    setLoading(true);
    try {
      const fullName = buildFullName(form.firstName, form.middleName, form.lastName);
      const response = await authService.register({
        email: form.email,
        password: form.password,
        citizen: {
          full_name: fullName,
          date_of_birth: form.date_of_birth,
          gender: form.gender || null,
          mobile_number: form.mobile_number || null,
          email_id: form.email,
          citizen_type: form.citizen_type,
          demographic: {
            education_level: form.education_level || null,
            occupation: form.occupation || null,
            family_size: form.family_size ? Number(form.family_size) : undefined,
            marital_status: form.marital_status || null,
            social_category: form.social_category || null,
            disability_status: form.disability_status || "NONE",
            type_specific_metadata: null,
          },
          financial: {
            annual_income: form.annual_income !== "" ? Number(form.annual_income) : undefined,
            employment_status: form.employment_status || null,
            income_source: form.income_source || null,
            poverty_category: form.poverty_category || null,
            land_holding_size: form.land_holding_size ? Number(form.land_holding_size) : undefined,
            is_bpl_card_holder: Boolean(form.is_bpl_card_holder),
            is_income_tax_payer: Boolean(form.is_income_tax_payer),
          },
          location: {
            state: form.state || null,
            district: form.district || null,
            village_city: form.village_city || null,
            area_type: form.area_type || null,
          },
        },
      });

      const { token, user_id, email: loggedInEmail, roles } = response.data;
      saveToken(token);
      saveUser({ user_id, email: loggedInEmail, roles: roles || [] });
      navigate("/profile");
      return;
    } catch (requestError) {
      setError(
        extractApiErrorMessage(
          requestError,
          "We could not create your account. Please try again."
        )
      );
      return;
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <div className="mb-9 border-b border-line pb-7">
        <h1 className="text-[30px] mb-3">{t("auth.create_account")}</h1>
        <p className="max-w-[56ch]">
          {t("auth.create_account_desc")}
        </p>
      </div>

      <Card>
        <div className="max-w-[560px] mx-auto">
          {error && (
            <div className="text-[13px] text-excl-ink bg-excl-tint border border-excl-tint rounded-sm px-3.5 py-2.5 mb-6">
              {error}
            </div>
          )}

          {/* Quick Sign Up via OAuth */}
          <div className="space-y-3 mb-6">
            <button
              type="button"
              onClick={handleGoogleLogin}
              disabled={anyLoading}
              className="w-full flex items-center justify-center gap-3 py-2.5 px-4 border border-line rounded-sm bg-white hover:bg-paper text-sm font-medium text-ink transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              <GoogleIcon />
              <span>
                {loadingGoogle ? t("auth.connecting_google") : t("auth.continue_google")}
              </span>
            </button>

            <button
              type="button"
              onClick={handleDigiLockerLogin}
              disabled={anyLoading}
              className="w-full flex items-center justify-center gap-3 py-2.5 px-4 border border-line rounded-sm bg-white hover:bg-paper text-sm font-medium text-ink transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              <DigiLockerIcon />
              <span>
                {loadingDigiLocker ? t("auth.connecting_digilocker") : t("auth.continue_digilocker")}
              </span>
            </button>
          </div>

          <div className="relative my-6 flex items-center justify-center">
            <div className="border-t border-line w-full" />
            <span className="bg-paper-raised px-3 text-xs uppercase font-medium tracking-wider text-ink-soft absolute">
              {t("auth.or_register")}
            </span>
          </div>

          <form onSubmit={submit} noValidate className="space-y-7">
            {/* ── Account credentials ── */}
            <div className="grid md:grid-cols-2 gap-x-5">
              <Input
                id="reg-email"
                label={t("auth.email_address")}
                type="email"
                required
                translate="no"
                value={form.email}
                error={translateValidationError(fieldErrors.email, t)}
                onChange={(event) => {
                  const v = event.target.value;
                  update({ email: v });
                  touch("email", (val) => validateEmail(val, { required: true }), v);
                }}
                autoComplete="email"
              />
              <PasswordInput
                id="reg-password"
                label={t("auth.password")}
                required
                value={form.password}
                error={fieldErrors.password}
                onChange={(event) => {
                  const v = event.target.value;
                  update({ password: v });
                  setFieldErrors((cur) => ({ ...cur, password: v ? null : "Password is required." }));
                }}
                autoComplete="new-password"
                hint="Use a password only you know."
              />
            </div>

            {/* ── Identity / name ── */}
            <div className="border-t border-line pt-6">
              <h2 className="text-xl mb-3">{t("auth.your_profile")}</h2>
              <div className="grid md:grid-cols-3 gap-x-5">
                <Input
                  id="reg-first-name"
                  label={t("profile.first_name")}
                  required
                  translate="no"
                  value={form.firstName}
                  error={translateValidationError(fieldErrors.firstName, t)}
                  onChange={(event) => {
                    const v = event.target.value;
                    update({ firstName: v });
                    touch("firstName", validateFirstName, v);
                  }}
                  autoComplete="given-name"
                />
                <Input
                  id="reg-middle-name"
                  label={t("profile.middle_name")}
                  translate="no"
                  value={form.middleName}
                  error={translateValidationError(fieldErrors.middleName, t)}
                  onChange={(event) => {
                    const v = event.target.value;
                    update({ middleName: v });
                    touch("middleName", validateMiddleName, v);
                  }}
                  autoComplete="additional-name"
                />
                <Input
                  id="reg-last-name"
                  label={t("profile.last_name")}
                  required
                  translate="no"
                  value={form.lastName}
                  error={translateValidationError(fieldErrors.lastName, t)}
                  onChange={(event) => {
                    const v = event.target.value;
                    update({ lastName: v });
                    touch("lastName", validateLastName, v);
                  }}
                  autoComplete="family-name"
                />
              </div>

              <div className="grid md:grid-cols-2 gap-x-5">
                <div>
                  <Input
                    id="reg-dob"
                    label={t("profile.dob", "Date of birth")}
                    required
                    type="date"
                    translate="no"
                    max={new Date().toISOString().slice(0, 10)}
                    value={form.date_of_birth}
                    error={translateValidationError(fieldErrors.date_of_birth, t)}
                    onChange={(event) => {
                      const v = event.target.value;
                      update({ date_of_birth: v });
                      touch("date_of_birth", validateDob, v);
                    }}
                    autoComplete="bday"
                  />
                  {age !== null && !fieldErrors.date_of_birth && (
                    <p className="text-xs text-ink-soft -mt-3 mb-5">
                      {t("reg.age_prefix", "Age:")} <strong className="notranslate" translate="no">{age}</strong> {t("reg.years_unit", "years")}
                    </p>
                  )}
                </div>
                <Select
                  id="reg-gender"
                  label={t("profile.gender", "Gender")}
                  value={form.gender}
                  onChange={(event) => update({ gender: event.target.value })}
                >
                  <option value="">{t("reg.prefer_not_say", "Prefer not to say")}</option>
                  <option value="MALE">{valueLabel("MALE", t)}</option>
                  <option value="FEMALE">{valueLabel("FEMALE", t)}</option>
                  <option value="OTHER">{valueLabel("OTHER", t)}</option>
                </Select>
                <Select
                  id="reg-type"
                  label={t("param.citizen_type", "Citizen type")}
                  value={form.citizen_type}
                  onChange={(event) => update({ citizen_type: event.target.value })}
                >
                  <option value="GENERAL">{valueLabel("GENERAL", t)}</option>
                  <option value="STUDENT">{valueLabel("STUDENT", t)}</option>
                  <option value="FARMER">{valueLabel("FARMER", t)}</option>
                  <option value="SENIOR">{valueLabel("SENIOR", t)}</option>
                </Select>
                <Input
                  id="reg-mobile"
                  label={t("profile.mobile", "Mobile number")}
                  required
                  type="tel"
                  inputMode="numeric"
                  maxLength={10}
                  translate="no"
                  value={form.mobile_number}
                  error={translateValidationError(fieldErrors.mobile_number, t)}
                  onChange={(event) => {
                    // Strip non-digits as the user types.
                    const v = event.target.value.replace(/\D/g, "").slice(0, 10);
                    update({ mobile_number: v });
                    touch("mobile_number", validateMobile, v);
                  }}
                  autoComplete="tel"
                />
                <Input
                  id="reg-email-profile"
                  label={t("reg.email_login", "Email (login)")}
                  type="email"
                  translate="no"
                  value={form.email}
                  readOnly
                  className="opacity-70"
                  hint={t("reg.email_filled_hint", "Filled from the email address above.")}
                />
              </div>
            </div>

            {/* ── Demographic / Financial / Location ── */}
            <div className="border-t border-line pt-6">
              <h2 className="text-xl mb-3">{t("auth.details_share", "Details you want to share")}</h2>
              <div className="grid md:grid-cols-2 gap-x-5">
                <Input
                  id="reg-edu"
                  label={t("param.education_level", "Education level")}
                  value={form.education_level}
                  onChange={(event) => update({ education_level: event.target.value })}
                />
                <Input
                  id="reg-occupation"
                  label={t("reg.occupation", "Occupation")}
                  value={form.occupation}
                  onChange={(event) => update({ occupation: event.target.value })}
                />
                <Input
                  id="reg-family-size"
                  label={t("reg.family_size", "Family size")}
                  type="number"
                  min={1}
                  value={form.family_size}
                  onChange={(event) => update({ family_size: event.target.value })}
                />
                <Select
                  id="reg-marital"
                  label={t("profile.marital_status", "Marital status")}
                  value={form.marital_status}
                  onChange={(event) => update({ marital_status: event.target.value })}
                >
                  <option value="">{t("reg.prefer_not_say", "Prefer not to say")}</option>
                  <option value="SINGLE">{t("marital.SINGLE", "Single")}</option>
                  <option value="MARRIED">{t("marital.MARRIED", "Married")}</option>
                  <option value="WIDOWED">{t("marital.WIDOWED", "Widowed")}</option>
                  <option value="DIVORCED">{t("marital.DIVORCED", "Divorced")}</option>
                </Select>
                <Select
                  id="reg-social"
                  label={t("profile.social_category", "Social category")}
                  value={form.social_category}
                  onChange={(event) => update({ social_category: event.target.value })}
                >
                  <option value="">{t("reg.prefer_not_say", "Prefer not to say")}</option>
                  <option value="GEN">{valueLabel("GEN", t)}</option>
                  <option value="OBC">{valueLabel("OBC", t)}</option>
                  <option value="SC">{valueLabel("SC", t)}</option>
                  <option value="ST">{valueLabel("ST", t)}</option>
                </Select>
                <Select
                  id="reg-disability"
                  label={t("profile.disability_status", "Disability status")}
                  value={form.disability_status}
                  onChange={(event) => update({ disability_status: event.target.value })}
                >
                  <option value="NONE">{valueLabel("NONE", t)}</option>
                  <option value="PHYSICALLY_DISABLED">{valueLabel("PHYSICALLY_DISABLED", t)}</option>
                  <option value="VISUALLY_IMPAIRED">{valueLabel("VISUALLY_IMPAIRED", t)}</option>
                  <option value="HEARING_IMPAIRED">{valueLabel("HEARING_IMPAIRED", t)}</option>
                  <option value="OTHER">{valueLabel("OTHER", t)}</option>
                </Select>
                <Input
                  id="reg-income"
                  label={t("profile.annual_income", "Annual income (₹)")}
                  type="number"
                  min={0}
                  inputMode="numeric"
                  value={form.annual_income}
                  error={translateValidationError(fieldErrors.annual_income, t)}
                  onChange={(event) => {
                    const v = event.target.value;
                    update({ annual_income: v });
                    touch("annual_income", validateIncome, v);
                  }}
                />
                <Select
                  id="reg-emp"
                  label={t("profile.employment_status", "Employment status")}
                  value={form.employment_status}
                  onChange={(event) => update({ employment_status: event.target.value })}
                >
                  <option value="">{t("reg.prefer_not_say", "Prefer not to say")}</option>
                  <option value="EMPLOYED">{valueLabel("EMPLOYED", t)}</option>
                  <option value="UNEMPLOYED">{valueLabel("UNEMPLOYED", t)}</option>
                  <option value="SELF_EMPLOYED">{valueLabel("SELF_EMPLOYED", t)}</option>
                  <option value="FARMER">{valueLabel("FARMER", t)}</option>
                  <option value="STUDENT">{valueLabel("STUDENT", t)}</option>
                  <option value="RETIRED">{valueLabel("RETIRED", t)}</option>
                </Select>
                <Input
                  id="reg-income-source"
                  label={t("reg.income_source", "Income source")}
                  value={form.income_source}
                  onChange={(event) => update({ income_source: event.target.value })}
                />
                <Select
                  id="reg-poverty"
                  label={t("reg.poverty_cat", "Poverty category")}
                  value={form.poverty_category}
                  onChange={(event) => update({ poverty_category: event.target.value })}
                >
                  <option value="">{t("reg.prefer_not_say", "Prefer not to say")}</option>
                  <option value="APL">{valueLabel("APL", t)}</option>
                  <option value="BPL">{valueLabel("BPL", t)}</option>
                  <option value="AAY">{valueLabel("AAY", t)}</option>
                </Select>
                <Input
                  id="reg-land"
                  label={t("sim.land_holding_label", "Land holding size (hectares)")}
                  type="number"
                  min={0}
                  value={form.land_holding_size}
                  onChange={(event) => update({ land_holding_size: event.target.value })}
                />
                <Select
                  id="reg-bpl"
                  label={t("profile.bpl_holder", "BPL card holder")}
                  value={String(form.is_bpl_card_holder)}
                  onChange={(event) =>
                    update({ is_bpl_card_holder: event.target.value === "true" })
                  }
                >
                  <option value="false">{t("common.no", "No")}</option>
                  <option value="true">{t("common.yes", "Yes")}</option>
                </Select>
                <Select
                  id="reg-tax"
                  label={t("reg.tax_payer", "Income-tax payer")}
                  value={String(form.is_income_tax_payer)}
                  onChange={(event) =>
                    update({ is_income_tax_payer: event.target.value === "true" })
                  }
                >
                  <option value="false">{t("common.no", "No")}</option>
                  <option value="true">{t("common.yes", "Yes")}</option>
                </Select>
                <Input
                  id="reg-state"
                  label={t("profile.state", "State")}
                  translate="no"
                  value={form.state}
                  onChange={(event) => update({ state: event.target.value })}
                />
                <Input
                  id="reg-district"
                  label={t("profile.district", "District")}
                  translate="no"
                  value={form.district}
                  onChange={(event) => update({ district: event.target.value })}
                />
                <Input
                  id="reg-village"
                  label={t("reg.village_city", "Village / city")}
                  translate="no"
                  value={form.village_city}
                  onChange={(event) => update({ village_city: event.target.value })}
                />
                <Select
                  id="reg-area"
                  label={t("profile.area_type", "Area type")}
                  value={form.area_type}
                  onChange={(event) => update({ area_type: event.target.value })}
                >
                  <option value="">{t("reg.prefer_not_say", "Prefer not to say")}</option>
                  <option value="RURAL">{valueLabel("RURAL", t)}</option>
                  <option value="URBAN">{valueLabel("URBAN", t)}</option>
                  <option value="SEMI_URBAN">{valueLabel("SEMI_URBAN", t)}</option>
                </Select>
              </div>
            </div>

            {error && (
              <div className="text-[13px] text-excl-ink bg-excl-tint border border-excl-tint rounded-sm px-3 py-2">
                {error}
              </div>
            )}

            <div className="flex justify-end gap-3 pt-2">
              <Link to="/login" className="text-sm text-ink-soft hover:text-ink">
                {t("auth.has_account")}
              </Link>
              <Button type="submit" disabled={loading}>
                {loading ? t("auth.creating_account") : t("auth.create_continue")}
              </Button>
            </div>
          </form>
        </div>
      </Card>

      <p className="mt-8 text-center text-xs text-ink-soft">
        {t("auth.edit_later_note")}
      </p>
    </div>
  );
}