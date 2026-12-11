const LOCALE_MODULES = import.meta.glob("./locales/*.json");
const loadedBundleCache = new Map();

export function getCachedStaticLocaleBundle(lang) {
  return loadedBundleCache.get(lang) || null;
}

export async function loadStaticLocaleBundle(lang) {
  if (!lang || lang === "en") return null;
  if (loadedBundleCache.has(lang)) {
    return loadedBundleCache.get(lang);
  }
  const loader = LOCALE_MODULES[`./locales/${lang}.json`];
  if (!loader) return null;
  try {
    const mod = await loader();
    const data = mod?.default || mod;
    if (data && typeof data === "object" && data.ui && typeof data.ui === "object") {
      loadedBundleCache.set(lang, data);
      return data;
    }
    return null;
  } catch {
    return null;
  }
}
