import { useEffect, useMemo } from "react";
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

/**
 * Automatically fetches & merges translated public scheme fields for a list of
 * schemes whenever `language` changes, without mutating canonical scheme_id,
 * status, target_persona, category, URLs, or rule logic.
 */
export function useTranslatedSchemes(schemes) {
  const { language, schemeTranslations, translatePublicSchemes } = useLanguage();

  const idsKey = useMemo(() => {
    if (!Array.isArray(schemes) || schemes.length === 0) return "";
    return schemes
      .map((s) => s?.scheme_id)
      .filter(Boolean)
      .join(",");
  }, [schemes]);

  useEffect(() => {
    if (language === DEFAULT_LANGUAGE || !idsKey) return;
    const ids = idsKey.split(",").filter(Boolean);
    translatePublicSchemes({ schemeIds: ids });
  }, [language, idsKey, translatePublicSchemes]);

  return useMemo(() => {
    if (!Array.isArray(schemes) || language === DEFAULT_LANGUAGE) return schemes;
    return schemes.map((scheme) =>
      mergeSchemeWithTranslation(scheme, schemeTranslations[String(scheme?.scheme_id)])
    );
  }, [schemes, language, schemeTranslations]);
}

/**
 * Translates a single scheme detail object (used on SchemeDetailPage).
 */
export function useTranslatedScheme(scheme) {
  const { language, schemeTranslations, translatePublicSchemes } = useLanguage();
  const schemeId = scheme?.scheme_id;

  useEffect(() => {
    if (language === DEFAULT_LANGUAGE || !schemeId) return;
    translatePublicSchemes({ schemeIds: [schemeId] });
  }, [language, schemeId, translatePublicSchemes]);

  return useMemo(() => {
    if (!scheme || language === DEFAULT_LANGUAGE) return scheme;
    return mergeSchemeWithTranslation(scheme, schemeTranslations[String(schemeId)]);
  }, [scheme, language, schemeId, schemeTranslations]);
}

/**
 * Translates an allowlisted dynamic form definition (`GENERAL_CITIZEN_PROFILE`)
 * while preserving all canonical codes, profile_field names, and conditions.
 */
export function useTranslatedForm(form) {
  const { language, formTranslations, translatePublicForm } = useLanguage();
  const formCode = form?.form_code;

  useEffect(() => {
    if (language === DEFAULT_LANGUAGE || !formCode) return;
    translatePublicForm(formCode);
  }, [language, formCode, translatePublicForm]);

  return useMemo(() => {
    if (!form || language === DEFAULT_LANGUAGE || !formTranslations) return form;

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
  }, [form, language, formTranslations]);
}
