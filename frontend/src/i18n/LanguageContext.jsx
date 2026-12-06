import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { translationService } from "../services/api";
import {
  DEFAULT_UI_CATALOG,
  UI_CATALOG_KEYS,
  UI_CATALOG_VERSION,
} from "./defaultCatalog";
import {
  DEFAULT_LANGUAGE,
  LANGUAGE_STORAGE_KEY,
  SUPPORTED_LANGUAGES,
  getLanguageMeta,
  isSupportedLanguage,
  loadStoredLanguage,
  saveStoredLanguage,
} from "./languages";

const CACHE_PREFIX = "vidyasetu.i18n_cache.";
const SCHEME_CACHE_PREFIX = "vidyasetu.i18n_schemes.";
const FORM_CACHE_PREFIX = "vidyasetu.i18n_form.";
const CACHE_TTL_MS = 24 * 60 * 60 * 1000; // 24 hours

function hasAllCatalogKeys(cached) {
  if (!cached || typeof cached !== "object") return false;
  return UI_CATALOG_KEYS.every((k) => Object.prototype.hasOwnProperty.call(cached, k));
}

function readJsonCache(storageKey, expectedVersion = null) {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed.expiresAt !== "number" || Date.now() > parsed.expiresAt) {
      return null;
    }
    if (expectedVersion && parsed.version !== expectedVersion) {
      return null;
    }
    return parsed.data ?? null;
  } catch {
    return null;
  }
}

function writeJsonCache(storageKey, data, version = null) {
  try {
    window.localStorage.setItem(
      storageKey,
      JSON.stringify({
        version,
        expiresAt: Date.now() + CACHE_TTL_MS,
        data,
      })
    );
  } catch {
    // ignore storage quota errors
  }
}

async function resolveWithRetry(payload, { timeout = 20000, retries = 1 } = {}) {
  let lastErr;
  for (let attempt = 0; attempt <= retries; attempt += 1) {
    try {
      return await translationService.resolve(payload, { timeout });
    } catch (err) {
      lastErr = err;
      if (attempt < retries) {
        await new Promise((r) => setTimeout(r, 350));
      }
    }
  }
  throw lastErr;
}

function interpolate(template, vars) {
  if (!vars || typeof template !== "string") return template;
  return template.replace(/\{(\w+)\}/g, (match, name) =>
    Object.prototype.hasOwnProperty.call(vars, name) && vars[name] !== undefined && vars[name] !== null
      ? String(vars[name])
      : match
  );
}

const FALLBACK_CONTEXT = {
  language: DEFAULT_LANGUAGE,
  languageMeta: getLanguageMeta(DEFAULT_LANGUAGE),
  direction: "ltr",
  isRtl: false,
  supportedLanguages: SUPPORTED_LANGUAGES,
  setLanguage: () => {},
  t: (key, fallbackOrVars, maybeVars) => {
    const vars =
      typeof fallbackOrVars === "object" && fallbackOrVars !== null
        ? fallbackOrVars
        : maybeVars;
    const fallback = typeof fallbackOrVars === "string" ? fallbackOrVars : undefined;
    const raw = fallback ?? DEFAULT_UI_CATALOG[key] ?? key;
    return interpolate(raw, vars);
  },
  translating: false,
  fallbackUsed: false,
  fallbackReason: null,
  schemeTranslations: {},
  formTranslations: null,
  translatePublicSchemes: async () => ({ schemes: {}, fallbackUsed: true }),
  translatePublicForm: async () => ({ form: null, fallbackUsed: true }),
};

const LanguageContext = createContext(FALLBACK_CONTEXT);

export function LanguageProvider({ children, initialLanguage }) {
  const [language, setLanguageState] = useState(() =>
    isSupportedLanguage(initialLanguage) ? initialLanguage : loadStoredLanguage()
  );
  const activeLanguageRef = useRef(language);
  activeLanguageRef.current = language;

  const [catalogByLang, setCatalogByLang] = useState(() => {
    const initial = new Map([[DEFAULT_LANGUAGE, DEFAULT_UI_CATALOG]]);
    if (isSupportedLanguage(language) && language !== DEFAULT_LANGUAGE) {
      const cached = readJsonCache(`${CACHE_PREFIX}${language}`, UI_CATALOG_VERSION);
      if (hasAllCatalogKeys(cached)) initial.set(language, cached);
    }
    return initial;
  });

  const [schemesByLang, setSchemesByLang] = useState(() => new Map());
  const [formsByLang, setFormsByLang] = useState(() => new Map());
  const [translating, setTranslating] = useState(false);
  const [fallbackState, setFallbackState] = useState({ used: false, reason: null });

  const inFlightUiRef = useRef(new Map());
  const inFlightSchemesRef = useRef(new Map());
  const inFlightFormRef = useRef(new Map());

  const languageMeta = useMemo(() => getLanguageMeta(language), [language]);
  const direction = languageMeta.dir;
  const isRtl = direction === "rtl";

  // Sync <html lang="..." dir="..."> for accessibility, fonts, and Urdu RTL.
  useEffect(() => {
    if (typeof document !== "undefined" && document.documentElement) {
      document.documentElement.lang = language;
      document.documentElement.dir = direction;
    }
  }, [language, direction]);

  // Persist across tabs without being affected by auth-change/login/logout.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onStorage = (event) => {
      if (event.key === LANGUAGE_STORAGE_KEY && isSupportedLanguage(event.newValue)) {
        setLanguageState(event.newValue);
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  // Fetch server-controlled UI translations whenever non-English language is selected.
  useEffect(() => {
    const reqLang = language;
    if (reqLang === DEFAULT_LANGUAGE) {
      setTranslating(false);
      setFallbackState({ used: false, reason: null });
      return;
    }

    if (hasAllCatalogKeys(catalogByLang.get(reqLang))) {
      setTranslating(false);
      return;
    }

    const cached = readJsonCache(`${CACHE_PREFIX}${reqLang}`, UI_CATALOG_VERSION);
    if (hasAllCatalogKeys(cached)) {
      setCatalogByLang((prev) => {
        const next = new Map(prev);
        next.set(reqLang, { ...DEFAULT_UI_CATALOG, ...cached });
        return next;
      });
      setTranslating(false);
      return;
    }

    if (inFlightUiRef.current.has(reqLang)) {
      return;
    }

    setTranslating(true);

    const request = resolveWithRetry(
      {
        target_lang: reqLang,
        keys: UI_CATALOG_KEYS,
      },
      { timeout: 20000, retries: 1 }
    )
      .then((res) => {
        const data = res?.data || {};
        const translations = data.translations || DEFAULT_UI_CATALOG;
        const usedFallback = Boolean(data.fallback_used);
        if (!usedFallback) {
          writeJsonCache(`${CACHE_PREFIX}${reqLang}`, translations, UI_CATALOG_VERSION);
        }
        setCatalogByLang((prev) => {
          const next = new Map(prev);
          next.set(reqLang, { ...DEFAULT_UI_CATALOG, ...translations });
          return next;
        });
        if (activeLanguageRef.current === reqLang) {
          setFallbackState({
            used: usedFallback,
            reason: data.fallback_reason || null,
          });
        }
      })
      .catch(() => {
        if (activeLanguageRef.current === reqLang) {
          setFallbackState({ used: true, reason: "network_or_unavailable" });
        }
      })
      .finally(() => {
        inFlightUiRef.current.delete(reqLang);
        if (activeLanguageRef.current === reqLang) {
          setTranslating(false);
        }
      });

    inFlightUiRef.current.set(reqLang, request);
  }, [language, catalogByLang]);

  const setLanguage = useCallback((nextLang) => {
    const persisted = saveStoredLanguage(nextLang);
    setLanguageState(persisted);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("language-change", { detail: persisted }));
    }
  }, []);

  const t = useCallback(
    (key, fallbackOrVars, maybeVars) => {
      const vars =
        typeof fallbackOrVars === "object" && fallbackOrVars !== null
          ? fallbackOrVars
          : maybeVars;
      const fallback = typeof fallbackOrVars === "string" ? fallbackOrVars : undefined;
      const langDict = catalogByLang.get(language);
      const raw =
        langDict && typeof langDict[key] === "string" && langDict[key].length > 0
          ? langDict[key]
          : fallback ?? DEFAULT_UI_CATALOG[key] ?? key;
      return interpolate(raw, vars);
    },
    [catalogByLang, language]
  );

  // Only allowlisted public scheme IDs are sent — never citizen PII or user input.
  const translatePublicSchemes = useCallback(
    async ({ schemeIds = [], includeAllActive = false } = {}) => {
      const reqLang = language;
      if (reqLang === DEFAULT_LANGUAGE) {
        return { schemes: {}, fallbackUsed: false, fallbackReason: null };
      }

      const existingMap = schemesByLang.get(reqLang) || readJsonCache(`${SCHEME_CACHE_PREFIX}${reqLang}`) || {};
      const missingIds = includeAllActive
        ? []
        : schemeIds.filter((id) => id && !existingMap[id]);

      if (!includeAllActive && missingIds.length === 0 && Object.keys(existingMap).length > 0) {
        if (!schemesByLang.has(reqLang)) {
          setSchemesByLang((prev) => new Map(prev).set(reqLang, existingMap));
        }
        return { schemes: existingMap, fallbackUsed: false, fallbackReason: null };
      }

      const flightKey = `${reqLang}:${includeAllActive ? "ALL" : missingIds.join(",")}`;
      if (inFlightSchemesRef.current.has(flightKey)) {
        return inFlightSchemesRef.current.get(flightKey);
      }

      const promise = translationService
        .resolve({
          target_lang: reqLang,
          scheme_ids: includeAllActive ? [] : missingIds,
          include_all_active_schemes: includeAllActive,
        })
        .then((res) => {
          const data = res?.data || {};
          const incoming = data.schemes || {};
          const usedFallback = Boolean(data.fallback_used);
          const merged = { ...existingMap, ...incoming };
          if (!usedFallback && Object.keys(incoming).length > 0) {
            writeJsonCache(`${SCHEME_CACHE_PREFIX}${reqLang}`, merged);
          }
          setSchemesByLang((prev) => new Map(prev).set(reqLang, merged));
          return {
            schemes: merged,
            fallbackUsed: usedFallback,
            fallbackReason: data.fallback_reason || null,
          };
        })
        .catch(() => ({
          schemes: existingMap,
          fallbackUsed: true,
          fallbackReason: "network_or_unavailable",
        }))
        .finally(() => {
          inFlightSchemesRef.current.delete(flightKey);
        });

      inFlightSchemesRef.current.set(flightKey, promise);
      return promise;
    },
    [language, schemesByLang]
  );

  // Only allowlisted public form codes are sent — never citizen answers.
  const translatePublicForm = useCallback(
    async (formCode = "GENERAL_CITIZEN_PROFILE") => {
      const reqLang = language;
      if (reqLang === DEFAULT_LANGUAGE) {
        return { form: null, fallbackUsed: false, fallbackReason: null };
      }

      const cacheKey = `${reqLang}:${formCode}`;
      const existing = formsByLang.get(cacheKey) || readJsonCache(`${FORM_CACHE_PREFIX}${cacheKey}`);
      if (existing) {
        if (!formsByLang.has(cacheKey)) {
          setFormsByLang((prev) => new Map(prev).set(cacheKey, existing));
        }
        return { form: existing, fallbackUsed: false, fallbackReason: null };
      }

      if (inFlightFormRef.current.has(cacheKey)) {
        return inFlightFormRef.current.get(cacheKey);
      }

      const promise = translationService
        .resolve({
          target_lang: reqLang,
          form_code: formCode,
        })
        .then((res) => {
          const data = res?.data || {};
          const formData = data.form || null;
          const usedFallback = Boolean(data.fallback_used);
          if (!usedFallback && formData) {
            writeJsonCache(`${FORM_CACHE_PREFIX}${cacheKey}`, formData);
          }
          if (formData) {
            setFormsByLang((prev) => new Map(prev).set(cacheKey, formData));
          }
          return {
            form: formData,
            fallbackUsed: usedFallback,
            fallbackReason: data.fallback_reason || null,
          };
        })
        .catch(() => ({
          form: null,
          fallbackUsed: true,
          fallbackReason: "network_or_unavailable",
        }))
        .finally(() => {
          inFlightFormRef.current.delete(cacheKey);
        });

      inFlightFormRef.current.set(cacheKey, promise);
      return promise;
    },
    [language, formsByLang]
  );

  const schemeTranslations = useMemo(
    () => schemesByLang.get(language) || {},
    [schemesByLang, language]
  );

  const formTranslations = useMemo(
    () => formsByLang.get(`${language}:GENERAL_CITIZEN_PROFILE`) || null,
    [formsByLang, language]
  );

  const value = useMemo(
    () => ({
      language,
      languageMeta,
      direction,
      isRtl,
      supportedLanguages: SUPPORTED_LANGUAGES,
      setLanguage,
      t,
      translating,
      fallbackUsed: fallbackState.used,
      fallbackReason: fallbackState.reason,
      schemeTranslations,
      formTranslations,
      translatePublicSchemes,
      translatePublicForm,
    }),
    [
      language,
      languageMeta,
      direction,
      isRtl,
      setLanguage,
      t,
      translating,
      fallbackState,
      schemeTranslations,
      formTranslations,
      translatePublicSchemes,
      translatePublicForm,
    ]
  );

  return (
    <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>
  );
}

export function useLanguage() {
  return useContext(LanguageContext);
}
