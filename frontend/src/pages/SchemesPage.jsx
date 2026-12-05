import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowUpRight, SlidersHorizontal } from "lucide-react";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import Badge from "../components/ui/Badge";
import Input from "../components/ui/Input";
import Select from "../components/ui/Select";
import SectionHeader from "../components/ui/SectionHeader";
import { EmptyState, ErrorState, LoadingState } from "../components/ui/StatusStates";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
import { schemeService } from "../services/api";
import {
  DISCOVERY_FILTERS,
  matchesDiscoveryFilter,
} from "../utils/schemeInsights";
import { categoryLabel } from "../utils/ruleFormat";

export default function SchemesPage() {
  const { t } = useLanguage();
  const [searchParams] = useSearchParams();
  const [schemes, setSchemes] = useState([]);
  const [details, setDetails] = useState(new Map());
  const [status, setStatus] = useState("loading");
  const [query, setQuery] = useState(searchParams.get("search") || "");
  const [category, setCategory] = useState(searchParams.get("category") || "");
  const [discovery, setDiscovery] = useState(searchParams.get("discovery") || "");
  const [sort, setSort] = useState("name");
  const translatedSchemes = useTranslatedSchemes(schemes);

  useEffect(() => {
    const urlDiscovery = searchParams.get("discovery");
    if (urlDiscovery !== null) setDiscovery(urlDiscovery);
    const urlCategory = searchParams.get("category");
    if (urlCategory !== null) setCategory(urlCategory);
    const urlSearch = searchParams.get("search");
    if (urlSearch !== null) setQuery(urlSearch);
  }, [searchParams]);

  const mountedRef = useRef(true);

  const loadSchemes = () => {
    Promise.resolve(schemeService.getAll())
      .then(async (response) => {
        if (!mountedRef.current) return;
        const list = Array.isArray(response.data) ? response.data : [];
        const detailResponses = await Promise.all(
          list.map((scheme) => schemeService.get(scheme.scheme_id))
        );
        if (!mountedRef.current) return;
        const detailMap = new Map(
          detailResponses.map((responseItem) => [responseItem.data.scheme_id, responseItem.data])
        );
        setSchemes(list);
        setDetails(detailMap);
        setStatus("ready");
      })
      .catch(() => {
        if (mountedRef.current) setStatus("error");
      });
  };

  useEffect(() => {
    mountedRef.current = true;
    loadSchemes();
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const categories = useMemo(
    () => [...new Set(schemes.map((scheme) => scheme.scheme_category).filter(Boolean))].sort(),
    [schemes]
  );

  const translatedById = useMemo(
    () => new Map((translatedSchemes || []).map((s) => [s.scheme_id, s])),
    [translatedSchemes]
  );

  const filteredSchemes = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    const result = schemes.filter((scheme) => {
      const tScheme = translatedById.get(scheme.scheme_id);
      const matchesQuery =
        !normalizedQuery ||
        scheme.scheme_name.toLowerCase().includes(normalizedQuery) ||
        (tScheme?.scheme_name || "").toLowerCase().includes(normalizedQuery);
      const matchesCategory = !category || scheme.scheme_category === category;
      const matchesDiscovery = !discovery || matchesDiscoveryFilter(
        scheme,
        details.get(scheme.scheme_id),
        discovery
      );
      return matchesQuery && matchesCategory && matchesDiscovery;
    });

    return result
      .map((s) => translatedById.get(s.scheme_id) || s)
      .sort((first, second) => {
        if (sort === "category") {
          return (first.scheme_category || "").localeCompare(second.scheme_category || "") ||
            first.scheme_name.localeCompare(second.scheme_name);
        }
        if (sort === "verified") {
          return (second.last_verified_at || "").localeCompare(first.last_verified_at || "") ||
            first.scheme_name.localeCompare(second.scheme_name);
        }
        return first.scheme_name.localeCompare(second.scheme_name);
      });
  }, [category, details, discovery, query, schemes, sort, translatedById]);

  const clearFilters = () => {
    setQuery("");
    setCategory("");
    setDiscovery("");
    setSort("name");
  };

  if (status === "loading") return <LoadingState label={t("schemes.loading")} />;
  if (status === "error") {
    return (
      <ErrorState
        title={t("schemes.error_title")}
        message={t("schemes.error_msg")}
        onRetry={() => {
          setStatus("loading");
          loadSchemes();
        }}
      />
    );
  }

  return (
    <div>
      <div className="mb-8">
        <h1 className="text-[30px] mb-3">{t("schemes.title")}</h1>
        <p className="max-w-[68ch] mb-0">
          {t("schemes.subtitle")}
        </p>
      </div>

      <section aria-label={t("schemes.filter_heading")} className="border-y border-line py-5 mb-9">
        <div className="flex items-center gap-2 mb-4">
          <SlidersHorizontal className="h-4 w-4 text-accent-ink" aria-hidden="true" />
          <h2 className="text-lg mb-0">{t("schemes.filter_heading")}</h2>
        </div>
        <div className="grid md:grid-cols-2 lg:grid-cols-4 gap-x-4">
          <Input
            id="scheme-search"
            label={t("schemes.search_label")}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("schemes.search_placeholder")}
            type="search"
          />
          <Select
            id="scheme-category"
            label={t("schemes.category_label")}
            value={category}
            onChange={(event) => setCategory(event.target.value)}
          >
            <option value="">{t("schemes.all_categories")}</option>
            {categories.map((value) => <option key={value} value={value}>{categoryLabel(value, t)}</option>)}
          </Select>
          <Select
            id="scheme-discovery"
            label={t("schemes.relevant_factor")}
            value={discovery}
            onChange={(event) => setDiscovery(event.target.value)}
          >
            <option value="">{t("schemes.all_citizen_groups")}</option>
            {DISCOVERY_FILTERS.map((filter) => (
              <option key={filter.value} value={filter.value}>{filter.label}</option>
            ))}
          </Select>
          <Select id="scheme-sort" label={t("schemes.sort_by")} value={sort} onChange={(event) => setSort(event.target.value)}>
            <option value="name">{t("schemes.sort_name")}</option>
            <option value="category">{t("schemes.sort_category")}</option>
            <option value="verified">{t("schemes.sort_verified")}</option>
          </Select>
        </div>
        <Button variant="ghost" size="sm" onClick={clearFilters} className="px-0">
          {t("schemes.clear_filters")}
        </Button>
      </section>

      <SectionHeader title={t("schemes.catalogue_title")} count={filteredSchemes.length} />
      {filteredSchemes.length === 0 ? (
        <EmptyState
          title={t("schemes.empty_title")}
          message={t("schemes.empty_msg")}
          action={<Button variant="secondary" size="sm" onClick={clearFilters}>{t("schemes.clear_filters")}</Button>}
        />
      ) : (
        <div className="grid md:grid-cols-2 gap-4">
          {filteredSchemes.map((scheme) => (
            <Card key={scheme.scheme_id} className="flex flex-col">
              <div className="flex items-start justify-between gap-3 mb-3">
                <Badge variant="neutral">{categoryLabel(scheme.scheme_category, t)}</Badge>
                <Badge variant={scheme.status === "ACTIVE" ? "ok" : "excl"}>
                  {t(`status.${scheme.status}`, scheme.status)}
                </Badge>
              </div>
              <h2 className="text-xl mb-1">
                <Link to={`/schemes/${scheme.scheme_id}`} className="hover:text-accent-ink">
                  {scheme.scheme_name}
                </Link>
              </h2>
              {scheme.department_name && <p className="text-xs mb-3">{scheme.department_name}</p>}
              {scheme.benefit_description && <p className="text-sm mb-2">{scheme.benefit_description}</p>}
              {scheme.description && <p className="text-sm mb-4">{scheme.description}</p>}
              <div className="mt-auto flex flex-wrap items-center gap-3 pt-3 border-t border-line">
                <Link to={`/schemes/${scheme.scheme_id}`} className="text-sm font-medium">{t("home.view_details")}</Link>
                {scheme.official_source_url && (
                  <a href={scheme.official_source_url} target="_blank" rel="noreferrer" className="text-xs inline-flex items-center gap-1">
                    {t("schemes.official_source")} <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                  </a>
                )}
                {scheme.application_url && <span className="text-xs text-ok-ink">{t("schemes.application_available")}</span>}
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
