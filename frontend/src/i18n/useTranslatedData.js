import { useEffect, useMemo, useRef } from "react";
import { useLanguage } from "./LanguageContext";
import { DEFAULT_LANGUAGE } from "./languages";

function mergeSchemeWithTranslation(scheme, translated) {
  if (!scheme || !translated) return scheme;
  const merged = {
    ...scheme,
    canonical_scheme_name: scheme.canonical_scheme_name || scheme.scheme_name,
    scheme_name: translated.scheme_name || scheme.scheme_name,
    department_name: translated.department_name || scheme.department_name,
    description: translated.description || scheme.description,
    benefit_description: translated.benefit_description || scheme.benefit_description,
  };

  if (Array.isArray(scheme.rule_groups) && Array.isArray(translated.rule_groups)) {
    const groupMap = new Map(
      translated.rule_groups.map((g) => [String(g.group_id), g])
    );
    merged.rule_groups = scheme.rule_groups.map((grp) => {
      const tGrp = groupMap.get(String(grp.group_id));
      if (!tGrp) return grp;
      const ruleMap = new Map(
        (tGrp.rules || []).map((r) => [String(r.rule_id), r])
      );
      return {
        ...grp,
        group_name: tGrp.group_name || grp.group_name,
        rules: Array.isArray(grp.rules)
          ? grp.rules.map((r) => {
              const tRule = ruleMap.get(String(r.rule_id));
              if (!tRule) return r;
              return {
                ...r,
                rule_description: tRule.rule_description || r.rule_description,
                remedy_template: tRule.remedy_template || r.remedy_template,
              };
            })
          : grp.rules,
      };
    });
  }

  if (Array.isArray(scheme.documents) && Array.isArray(translated.documents)) {
    const docMap = new Map(
      translated.documents.map((d) => [String(d.document_id), d])
    );
    merged.documents = scheme.documents.map((doc) => {
      const tDoc = docMap.get(String(doc.document_id));
      return tDoc
        ? { ...doc, description: tDoc.description || doc.description }
        : doc;
    });
  }

  return merged;
}

function lookupStaticString(stringsMap, val) {
  if (!stringsMap || typeof val !== "string" || !val) return val;
  return typeof stringsMap[val] === "string" && stringsMap[val].length > 0
    ? stringsMap[val]
    : val;
}

function isSchemeCoveredByStrings(scheme, stringsMap) {
  if (!scheme || !stringsMap) return false;
  const check = (v) =>
    typeof v !== "string" ||
    v.trim().length === 0 ||
    (typeof stringsMap[v] === "string" && stringsMap[v].length > 0);

  if (
    !check(scheme.scheme_name) ||
    !check(scheme.department_name) ||
    !check(scheme.description) ||
    !check(scheme.benefit_description)
  ) {
    return false;
  }
  for (const grp of scheme.rule_groups || []) {
    if (!check(grp?.group_name)) return false;
    for (const r of grp?.rules || []) {
      if (!check(r?.rule_description) || !check(r?.remedy_template)) return false;
    }
  }
  for (const doc of scheme.documents || []) {
    if (!check(doc?.description)) return false;
  }
  return true;
}

function mergeSchemeWithStaticStrings(scheme, stringsMap) {
  if (!scheme || !stringsMap) return scheme;
  const merged = {
    ...scheme,
    canonical_scheme_name: scheme.canonical_scheme_name || scheme.scheme_name,
    scheme_name: lookupStaticString(stringsMap, scheme.scheme_name),
    department_name: lookupStaticString(stringsMap, scheme.department_name),
    description: lookupStaticString(stringsMap, scheme.description),
    benefit_description: lookupStaticString(stringsMap, scheme.benefit_description),
  };

  if (Array.isArray(scheme.rule_groups)) {
    merged.rule_groups = scheme.rule_groups.map((grp) => ({
      ...grp,
      group_name: lookupStaticString(stringsMap, grp.group_name),
      rules: Array.isArray(grp.rules)
        ? grp.rules.map((r) => ({
            ...r,
            rule_description: lookupStaticString(stringsMap, r.rule_description),
            remedy_template: lookupStaticString(stringsMap, r.remedy_template),
          }))
        : grp.rules,
    }));
  }

  if (Array.isArray(scheme.documents)) {
    merged.documents = scheme.documents.map((doc) => ({
      ...doc,
      description: lookupStaticString(stringsMap, doc.description),
    }));
  }

  return merged;
}

function isFormCoveredByStrings(form, stringsMap) {
  if (!form || !stringsMap) return false;
  const check = (v) =>
    typeof v !== "string" ||
    v.trim().length === 0 ||
    (typeof stringsMap[v] === "string" && stringsMap[v].length > 0);

  if (!check(form.form_name) || !check(form.description)) return false;
  for (const sec of form.sections || []) {
    if (!check(sec?.section_name) || !check(sec?.description)) return false;
    for (const q of sec?.questions || []) {
      if (!check(q?.question_text) || !check(q?.help_text) || !check(q?.placeholder)) {
        return false;
      }
      for (const opt of q?.options || []) {
        if (!check(opt?.option_label)) return false;
      }
    }
  }
  return true;
}

function mergeFormWithStaticStrings(form, stringsMap) {
  if (!form || !stringsMap) return form;
  return {
    ...form,
    form_name: lookupStaticString(stringsMap, form.form_name),
    description: lookupStaticString(stringsMap, form.description),
    sections: Array.isArray(form.sections)
      ? form.sections.map((sec) => ({
          ...sec,
          section_name: lookupStaticString(stringsMap, sec.section_name),
          description: lookupStaticString(stringsMap, sec.description),
          questions: Array.isArray(sec.questions)
            ? sec.questions.map((q) => ({
                ...q,
                question_text: lookupStaticString(stringsMap, q.question_text),
                help_text: lookupStaticString(stringsMap, q.help_text),
                placeholder: lookupStaticString(stringsMap, q.placeholder),
                options: Array.isArray(q.options)
                  ? q.options.map((opt) => ({
                      ...opt,
                      option_label: lookupStaticString(stringsMap, opt.option_label),
                    }))
                  : q.options,
              }))
            : sec.questions,
        }))
      : form.sections,
  };
}

function getSchemeVersionToken(scheme) {
  if (!scheme) return "";
  return String(scheme.last_updated_at || scheme.scheme_version || "");
}

function isSchemeTranslationFresh(scheme, apiTrans) {
  if (!apiTrans) return false;
  const ver = getSchemeVersionToken(scheme);
  return !ver || apiTrans._sourceVersion === ver;
}

/**
 * Automatically fetches & merges translated public scheme fields for a list of
 * schemes whenever `language` changes, without mutating canonical scheme_id,
 * status, target_persona, category, URLs, or rule logic.
 * Checks static lazy bundle strings first so seeded schemes render with zero API calls.
 */
export function useTranslatedSchemes(schemes) {
  const {
    language,
    schemeTranslations,
    staticStrings,
    staticBundleReady = true,
    translatePublicSchemes,
  } = useLanguage();
  const attemptedKeysRef = useRef(new Set());

  const missingSchemes = useMemo(() => {
    if (
      language === DEFAULT_LANGUAGE ||
      !staticBundleReady ||
      !Array.isArray(schemes) ||
      schemes.length === 0
    ) {
      return [];
    }
    return schemes.filter(
      (s) =>
        s?.scheme_id &&
        !isSchemeTranslationFresh(s, schemeTranslations[String(s.scheme_id)]) &&
        !isSchemeCoveredByStrings(s, staticStrings)
    );
  }, [schemes, language, schemeTranslations, staticStrings, staticBundleReady]);

  const missingIdsKey = useMemo(
    () => missingSchemes.map((s) => s.scheme_id).join(","),
    [missingSchemes]
  );

  useEffect(() => {
    if (language === DEFAULT_LANGUAGE || !staticBundleReady || !missingIdsKey) return;
    const unattempted = missingSchemes.filter((s) => {
      const attemptKey = `${language}:${s.scheme_id}:${getSchemeVersionToken(s)}`;
      return !attemptedKeysRef.current.has(attemptKey);
    });
    if (unattempted.length === 0) return;
    const ids = [];
    const schemeVersions = {};
    for (const s of unattempted) {
      const attemptKey = `${language}:${s.scheme_id}:${getSchemeVersionToken(s)}`;
      attemptedKeysRef.current.add(attemptKey);
      ids.push(s.scheme_id);
      const ver = getSchemeVersionToken(s);
      if (ver) schemeVersions[String(s.scheme_id)] = ver;
    }
    translatePublicSchemes({ schemeIds: ids, schemeVersions });
  }, [language, staticBundleReady, missingIdsKey, missingSchemes, translatePublicSchemes]);

  return useMemo(() => {
    if (!Array.isArray(schemes) || language === DEFAULT_LANGUAGE) return schemes;
    return schemes.map((scheme) => {
      const apiTrans = schemeTranslations[String(scheme?.scheme_id)];
      if (isSchemeTranslationFresh(scheme, apiTrans)) {
        return mergeSchemeWithTranslation(scheme, apiTrans);
      }
      if (staticStrings) return mergeSchemeWithStaticStrings(scheme, staticStrings);
      return scheme;
    });
  }, [schemes, language, schemeTranslations, staticStrings]);
}

/**
 * Translates a single scheme detail object (used on SchemeDetailPage).
 */
export function useTranslatedScheme(scheme) {
  const {
    language,
    schemeTranslations,
    staticStrings,
    staticBundleReady = true,
    translatePublicSchemes,
  } = useLanguage();
  const schemeId = scheme?.scheme_id;
  const covered = useMemo(
    () =>
      (schemeId && isSchemeTranslationFresh(scheme, schemeTranslations[String(schemeId)])) ||
      isSchemeCoveredByStrings(scheme, staticStrings),
    [scheme, schemeId, schemeTranslations, staticStrings]
  );

  useEffect(() => {
    if (language === DEFAULT_LANGUAGE || !staticBundleReady || !schemeId || covered) return;
    const ver = getSchemeVersionToken(scheme);
    translatePublicSchemes({
      schemeIds: [schemeId],
      schemeVersions: ver ? { [String(schemeId)]: ver } : undefined,
    });
  }, [language, staticBundleReady, scheme, schemeId, covered, translatePublicSchemes]);

  return useMemo(() => {
    if (!scheme || language === DEFAULT_LANGUAGE) return scheme;
    const apiTrans = schemeTranslations[String(schemeId)];
    if (isSchemeTranslationFresh(scheme, apiTrans)) {
      return mergeSchemeWithTranslation(scheme, apiTrans);
    }
    if (staticStrings) return mergeSchemeWithStaticStrings(scheme, staticStrings);
    return scheme;
  }, [scheme, language, schemeId, schemeTranslations, staticStrings]);
}

/**
 * Translates an allowlisted dynamic form definition (`GENERAL_CITIZEN_PROFILE`)
 * while preserving all canonical codes, profile_field names, and conditions.
 */
export function useTranslatedForm(form) {
  const {
    language,
    formTranslations,
    staticStrings,
    staticBundleReady = true,
    translatePublicForm,
  } = useLanguage();
  const formCode = form?.form_code;
  const formVersion = form?.version ?? null;
  const formFresh = Boolean(
    formTranslations &&
      (formVersion == null ||
        formTranslations.version == null ||
        String(formTranslations.version) === String(formVersion))
  );
  const covered = useMemo(
    () => formFresh || isFormCoveredByStrings(form, staticStrings),
    [form, formFresh, staticStrings]
  );

  useEffect(() => {
    if (language === DEFAULT_LANGUAGE || !staticBundleReady || !formCode || covered) return;
    translatePublicForm(formCode, formVersion);
  }, [language, staticBundleReady, formCode, formVersion, covered, translatePublicForm]);

  return useMemo(() => {
    if (!form || language === DEFAULT_LANGUAGE) return form;
    if (formFresh && formTranslations) {
      const sectionMap = new Map(
        (formTranslations.sections || []).map((s) => [String(s.section_id), s])
      );

      return {
        ...form,
        form_name: formTranslations.form_name || form.form_name,
        description: formTranslations.description || form.description,
        sections: Array.isArray(form.sections)
          ? form.sections.map((sec) => {
              const tSec = sectionMap.get(String(sec.section_id));
              if (!tSec) return sec;
              const qMap = new Map(
                (tSec.questions || []).map((q) => [String(q.question_id), q])
              );
              return {
                ...sec,
                section_name: tSec.section_name || sec.section_name,
                description: tSec.description || sec.description,
                questions: Array.isArray(sec.questions)
                  ? sec.questions.map((q) => {
                      const tQ = qMap.get(String(q.question_id));
                      if (!tQ) return q;
                      const optMap = new Map(
                        (tQ.options || []).map((o) => [String(o.option_id), o])
                      );
                      return {
                        ...q,
                        question_text: tQ.question_text || q.question_text,
                        help_text: tQ.help_text || q.help_text,
                        placeholder: tQ.placeholder || q.placeholder,
                        options: Array.isArray(q.options)
                          ? q.options.map((opt) => {
                              const tOpt = optMap.get(String(opt.option_id));
                              return tOpt
                                ? { ...opt, option_label: tOpt.option_label || opt.option_label }
                                : opt;
                            })
                          : q.options,
                      };
                    })
                  : sec.questions,
              };
            })
          : form.sections,
      };
    }
    if (staticStrings) return mergeFormWithStaticStrings(form, staticStrings);
    return form;
  }, [form, language, formTranslations, staticStrings]);
}
