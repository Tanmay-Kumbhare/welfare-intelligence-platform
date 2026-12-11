import axios from "axios";

import {
  AUTH_CHANGE_EVENT,
  AUTH_CLEARED_EVENT,
  attachAuthHeaders,
  clearAuth,
  getToken,
  hasActiveSession,
} from "./auth";

const DEFAULT_PROD_API_URL =
  "https://welfare-intelligence-platform.onrender.com/api/v1";
const API_URL =
  import.meta.env.VITE_API_URL ||
  (import.meta.env.PROD ? DEFAULT_PROD_API_URL : "/api/v1");

const api = axios.create({
  baseURL: API_URL,
  withCredentials: true,
  headers: {
    "Content-Type": "application/json",
  },
});

// Auto-attach auth headers to any request that goes through the main api client.
api.interceptors.request.use(attachAuthHeaders);

// Clear stale local auth state automatically if an authenticated API call gets 401.
// Guard against recursive logout calls or public auth endpoints (authApi is separate).
api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status;
    const url = error?.config?.url || "";
    const hadAuth = Boolean(
      error?.config?.headers?.Authorization ||
        error?.config?.headers?.authorization ||
        hasActiveSession()
    );
    if (status === 401 && hadAuth && !url.includes("/auth/logout")) {
      clearAuth();
    }
    return Promise.reject(error);
  }
);

// Auth-specific client keeps its own interceptors separate so login/register
// requests never get polluted by a stale token.
export const authApi = axios.create({
  baseURL: API_URL,
  withCredentials: true,
  headers: {
    "Content-Type": "application/json",
  },
});

// ---------------------------------------------------------------------------
// Client-Side TTL Cache & In-Flight Request Deduplication
// ---------------------------------------------------------------------------

const clientCache = new Map();
const inFlightRequests = new Map();
let lastObservedToken = getToken();

// TTL configurations in milliseconds
const CACHE_RULES = [
  { pattern: /^\/schemes/, ttl: 300_000 },       // 5 minutes
  { pattern: /^\/forms\/[^/]+$/, ttl: 300_000 },  // 5 minutes for form definitions
  { pattern: /^\/auth\/me$/, ttl: 30_000 },       // 30 seconds for current user
  { pattern: /^\/citizens\/[^/]+$/, ttl: 60_000 },// 1 minute for citizen profile
];

function getCacheTTL(url) {
  const matched = CACHE_RULES.find((rule) => rule.pattern.test(url));
  return matched ? matched.ttl : 0;
}

export function invalidateClientCache(urlPattern = null) {
  if (!urlPattern) {
    clientCache.clear();
    inFlightRequests.clear();
    return;
  }
  for (const key of clientCache.keys()) {
    if (typeof urlPattern === "string" && key.includes(urlPattern)) {
      clientCache.delete(key);
    } else if (urlPattern instanceof RegExp && urlPattern.test(key)) {
      clientCache.delete(key);
    }
  }
}

// Clear client cache only on explicit auth-clear or actual token change
// (so enriching user metadata for the same valid token preserves cache hits).
if (typeof window !== "undefined") {
  window.addEventListener(AUTH_CLEARED_EVENT, () => {
    lastObservedToken = null;
    clientCache.clear();
    inFlightRequests.clear();
  });
  window.addEventListener(AUTH_CHANGE_EVENT, () => {
    const nextToken = getToken();
    if (nextToken !== lastObservedToken) {
      lastObservedToken = nextToken;
      clientCache.clear();
      inFlightRequests.clear();
    }
  });
  window.addEventListener("storage", () => {
    const nextToken = getToken();
    if (nextToken !== lastObservedToken) {
      lastObservedToken = nextToken;
      clientCache.clear();
      inFlightRequests.clear();
    }
  });
}

/**
 * Deduplicated, cached GET request helper for axios.
 */
async function cachedGet(client, url, config = {}) {
  const token = getToken() || "anon";
  const paramsKey = config.params ? JSON.stringify(config.params) : "";
  const cacheKey = `${token}:${url}:${paramsKey}`;
  const now = Date.now();

  // 1. Check client memory cache
  const cached = clientCache.get(cacheKey);
  if (cached && now < cached.expiresAt) {
    return Promise.resolve({ data: cached.data, status: 200, statusText: "OK", headers: {}, config });
  }

  // 2. In-flight request deduplication
  if (inFlightRequests.has(cacheKey)) {
    return inFlightRequests.get(cacheKey);
  }

  // 3. Dispatch fresh network request
  const requestPromise = client.get(url, config)
    .then((response) => {
      const ttl = getCacheTTL(url);
      if (ttl > 0 && response.status === 200) {
        clientCache.set(cacheKey, {
          data: response.data,
          expiresAt: Date.now() + ttl,
        });
      }
      return response;
    })
    .finally(() => {
      inFlightRequests.delete(cacheKey);
    });

  inFlightRequests.set(cacheKey, requestPromise);
  return requestPromise;
}

// ---------------------------------------------------------------------------
// Service Definitions
// ---------------------------------------------------------------------------

export const citizenService = {
  register: async (data) => {
    const res = await api.post("/citizens/", data);
    invalidateClientCache("/citizens");
    invalidateClientCache("/auth/me");
    return res;
  },
  get: (id) => {
    if (!id || id === "null" || id === "undefined") {
      return Promise.reject(new Error("Invalid citizen ID"));
    }
    return cachedGet(api, `/citizens/${id}`);
  },
  update: async (id, data, config) => {
    if (!id || id === "null" || id === "undefined") {
      return Promise.reject(new Error("Invalid citizen ID"));
    }
    // step-by-step wizard saves pass config = { params: { skip_fact_sync: true } }
    const res = await api.put(`/citizens/${id}`, data, config);
    invalidateClientCache(`/citizens/${id}`);
    invalidateClientCache("/auth/me");
    return res;
  },
  audit: (citizenId) => {
    if (!citizenId) {
      return Promise.reject(new Error("Citizen ID is required for profile audit"));
    }
    return api.get(`/citizens/audit/${citizenId}`);
  },
  getEducation: (citizenId) => api.get(`/citizens/${citizenId}/education`),
  addEducation: async (citizenId, data, config) => {
    const res = await api.post(`/citizens/${citizenId}/education`, data, config);
    invalidateClientCache(`/citizens/${citizenId}`);
    return res;
  },
  updateEducation: async (citizenId, recordId, data, config) => {
    const res = await api.put(`/citizens/${citizenId}/education/${recordId}`, data, config);
    invalidateClientCache(`/citizens/${citizenId}`);
    return res;
  },
  deleteEducation: async (citizenId, recordId, config) => {
    const res = await api.delete(`/citizens/${citizenId}/education/${recordId}`, config);
    invalidateClientCache(`/citizens/${citizenId}`);
    return res;
  },
  // Phase 4: Citizen Profile Facts & Document Provenance
  getProfileFacts: (citizenId) => {
    if (!citizenId) return Promise.reject(new Error("Citizen ID required"));
    return api.get(`/citizens/${citizenId}/facts`);
  },
  getExtractedPrefill: (citizenId) => {
    if (!citizenId) return Promise.reject(new Error("Citizen ID required"));
    return api.get(`/citizens/${citizenId}/extracted-prefill`);
  },
  getFactConflicts: (citizenId) => {
    if (!citizenId) return Promise.reject(new Error("Citizen ID required"));
    return api.get(`/citizens/${citizenId}/facts/conflicts`);
  },
  getFactHistory: (citizenId, factId) => {
    if (!citizenId || !factId) return Promise.reject(new Error("Citizen ID and Fact ID required"));
    return api.get(`/citizens/${citizenId}/facts/${factId}/history`);
  },
};

export const adminService = {
  stats: () => api.get("/admin/stats"),
  analytics: () => api.get("/admin/analytics"),
  listSchemes: () => api.get("/admin/schemes"),
  schemeDetail: (schemeId) => api.get(`/admin/schemes/${schemeId}`),
  createScheme: (data) => api.post("/admin/schemes", data),
  updateScheme: (schemeId, data) => api.patch(`/admin/schemes/${schemeId}`, data),
  archiveScheme: (schemeId) => api.post(`/admin/schemes/${schemeId}/archive`),
  restoreScheme: (schemeId) => api.post(`/admin/schemes/${schemeId}/restore`),
  deleteScheme: (schemeId) => api.delete(`/admin/schemes/${schemeId}`),
  verifyScheme: (schemeId, verifiedOn) =>
    api.post(`/admin/schemes/${schemeId}/verify`, { verified_on: verifiedOn }),
  listRuleGroups: (schemeId) => api.get(`/admin/schemes/${schemeId}/rule-groups`),
  createRuleGroup: (schemeId, data) =>
    api.post(`/admin/schemes/${schemeId}/rule-groups`, data),
  updateRuleGroup: (schemeId, groupId, data) =>
    api.patch(`/admin/schemes/${schemeId}/rule-groups/${groupId}`, data),
  deleteRuleGroup: (schemeId, groupId) =>
    api.delete(`/admin/schemes/${schemeId}/rule-groups/${groupId}`),
  setGroupCombiningOperator: (schemeId, groupCombiningOperator) =>
    api.patch(`/admin/schemes/${schemeId}/group-combining-operator`, {
      group_combining_operator: groupCombiningOperator,
    }),
  createRule: (schemeId, data) => api.post(`/admin/schemes/${schemeId}/rules`, data),
  updateRule: (schemeId, ruleId, data) =>
    api.patch(`/admin/schemes/${schemeId}/rules/${ruleId}`, data),
  deleteRule: (schemeId, ruleId) =>
    api.delete(`/admin/schemes/${schemeId}/rules/${ruleId}`),
  listDocuments: (schemeId) => api.get(`/admin/schemes/${schemeId}/documents`),
  createDocument: (schemeId, data) =>
    api.post(`/admin/schemes/${schemeId}/documents`, data),
  updateDocument: (schemeId, documentId, data) =>
    api.patch(`/admin/schemes/${schemeId}/documents/${documentId}`, data),
  deleteDocument: (schemeId, documentId) =>
    api.delete(`/admin/schemes/${schemeId}/documents/${documentId}`),
  listSchemeSourceDocuments: (schemeId) =>
    api.get(`/admin/schemes/${schemeId}/source-documents`),
  linkSchemeSourceDocument: (schemeId, sourceDocumentId) =>
    api.put(`/admin/schemes/${schemeId}/source-documents/${sourceDocumentId}`),
  unlinkSchemeSourceDocument: (schemeId, sourceDocumentId) =>
    api.delete(`/admin/schemes/${schemeId}/source-documents/${sourceDocumentId}`),
  rulesWithProvenance: (schemeId) =>
    api.get(`/admin/schemes/${schemeId}/rules-with-provenance`),
  latestDocumentSentences: (schemeId, query) =>
    api.get(`/admin/provenance/schemes/${schemeId}/latest-document-sentences`, {
      params: query ? { query } : {},
    }),
  documentSentences: (sourceDocumentId, query) =>
    api.get(`/admin/provenance/documents/${sourceDocumentId}/sentences`, {
      params: query ? { query } : {},
    }),
  linkRuleProvenance: (ruleId, sourceDocumentId, sentenceIndex) =>
    api.post(`/admin/provenance/rules/${ruleId}/link`, {}, {
      params: { source_document_id: sourceDocumentId, sentence_index: sentenceIndex },
    }),
  verifyRuleProvenance: (ruleId, provenanceId) =>
    api.post(`/admin/provenance/rules/${ruleId}/links/${provenanceId}/verify`),
  updateFormQuestion: async (questionId, data) => {
    const res = await api.patch(`/admin/forms/questions/${questionId}`, data);
    invalidateClientCache("/forms");
    return res;
  },
  listAuditLogs: (params) => api.get("/admin/audit-logs", { params }),
  getAuditLog: (auditId) => api.get(`/admin/audit-logs/${auditId}`),
  extractRulesFromSnapshot: (snapshotId, data) =>
    api.post(`/admin/snapshots/${snapshotId}/extract-rules`, data || {}),
  listSnapshotCandidates: (snapshotId, params) =>
    api.get(`/admin/snapshots/${snapshotId}/candidates`, { params }),
  listRuleCandidates: (params) => api.get("/admin/rule-candidates", { params }),
  getRuleCandidate: (candidateId) => api.get(`/admin/rule-candidates/${candidateId}`),
  updateRuleCandidate: (candidateId, data) =>
    api.patch(`/admin/rule-candidates/${candidateId}`, data),
  reviewRuleCandidate: (candidateId, data) =>
    api.post(`/admin/rule-candidates/${candidateId}/review`, data),
  getRuleCandidateDiff: (candidateId) =>
    api.get(`/admin/rule-candidates/${candidateId}/diff`),
  publishRuleCandidate: (candidateId, data) =>
    api.post(`/admin/rule-candidates/${candidateId}/publish`, data),
  listSchemeRuleVersions: (schemeId, params) =>
    api.get(`/admin/schemes/${schemeId}/rule-versions`, { params }),
  getSchemeRuleVersion: (schemeId, versionId) =>
    api.get(`/admin/schemes/${schemeId}/rule-versions/${versionId}`),
  rollbackSchemeRuleVersion: (schemeId, versionId, data) =>
    api.post(`/admin/schemes/${schemeId}/rule-versions/${versionId}/rollback`, data),
  linkSchemeCandidates: (data) => api.post("/admin/scheme-review-bundles/link", data),
  listSchemeReviewBundles: (params) => api.get("/admin/scheme-review-bundles", { params }),
  getSchemeReviewBundle: (bundleId) => api.get(`/admin/scheme-review-bundles/${bundleId}`),
  reviewSchemeBundle: (bundleId, data) => api.post(`/admin/scheme-review-bundles/${bundleId}/review`, data),
  previewSchemePublication: (bundleId, data) => api.post(`/admin/scheme-review-bundles/${bundleId}/publish-preview`, data),
  publishSchemeBundle: (bundleId, data) => api.post(`/admin/scheme-review-bundles/${bundleId}/publish`, data),
  listSchemePublications: (schemeId, params) => api.get(`/admin/schemes/${schemeId}/publications`, { params }),
  rollbackSchemePublication: (schemeId, publicationId, data) => api.post(`/admin/schemes/${schemeId}/publications/${publicationId}/rollback`, data),
  listSourceMonitoringSummary: () => api.get("/admin/monitoring/summary"),
  listSourceMonitoringChanges: (params) => api.get("/admin/monitoring/changes", { params }),
  getSourceChangeComparison: (changeId) => api.get(`/admin/monitoring/changes/${changeId}/comparison`),
  reviewSourceChange: (changeId, status) => api.patch(`/admin/monitoring/changes/${changeId}`, { status }),
  monitorSource: (sourceId) => api.post(`/admin/sources/${sourceId}/monitor`),
  extractDiscoveryCandidate: (candidateId) => api.post(`/admin/discovery-candidates/${candidateId}/extract-intelligence`, {}),
};

export const authService = {
  register: (data) => authApi.post("/auth/register", data),
  requestAdminAccess: (data) => authApi.post("/auth/admin-access-requests", data),
  login: (data) => authApi.post("/auth/login", data),
  getGoogleAuthUrl: (redirectPath = "/") =>
    authApi.get("/auth/google/url", { params: { redirect_path: redirectPath } }),
  googleCallback: (data) => authApi.post("/auth/google/callback", data),
  getDigiLockerAuthUrl: (redirectPath = "/") =>
    authApi.get("/auth/digilocker/url", { params: { redirect_path: redirectPath } }),
  digilockerCallback: (data) => authApi.post("/auth/digilocker/callback", data),
  me: () => cachedGet(api, "/auth/me"),
  logout: async () => {
    try {
      return await api.post("/auth/logout");
    } finally {
      invalidateClientCache();
    }
  },
};

export const schemeService = {
  getAll: (params) => cachedGet(api, "/schemes/", { params }),
  explore: (params) => cachedGet(api, "/schemes/explore", { params }),
  get: (id) => cachedGet(api, `/schemes/${id}`),
};

export const eligibilityService = {
  evaluate: (citizenId) => api.post(`/eligibility/evaluate/${citizenId}`),
  simulate: (citizenId, payload) => {
    if (!citizenId) {
      return Promise.reject(new Error("Citizen ID is required for simulation"));
    }
    return api.post(`/eligibility/simulate/${citizenId}`, payload);
  },
};

export const recommendationService = {
  getForCitizen: (citizenId) => api.get(`/recommendations/${citizenId}`),
};

export const documentService = {
  getRequirements: (citizenId) => {
    if (!citizenId || citizenId === "null" || citizenId === "undefined") {
      return Promise.reject(new Error("Citizen ID is required to get document requirements"));
    }
    return api.get(`/documents/requirements/${citizenId}`);
  },
  upload: async (citizenId, data) => {
    if (!citizenId || citizenId === "null" || citizenId === "undefined") {
      return Promise.reject(new Error("Citizen ID is required to upload a document"));
    }
    const res = await api.post(`/documents/upload/${citizenId}`, data);
    invalidateClientCache(`/citizens/${citizenId}`);
    return res;
  },
  delete: async (citizenId, documentId) => {
    if (!citizenId || !documentId) {
      return Promise.reject(new Error("Citizen ID and Document ID are required to delete a document"));
    }
    const res = await api.delete(`/documents/${citizenId}/${documentId}`);
    invalidateClientCache(`/citizens/${citizenId}`);
    return res;
  },
  download: async (citizenId, documentId, disposition = "inline") => {
    if (!citizenId || !documentId) {
      return Promise.reject(new Error("Citizen ID and Document ID are required to retrieve a document"));
    }
    return api.get(`/documents/${citizenId}/${documentId}`, {
      params: { disposition },
      responseType: "blob",
    });
  },
  triggerOCR: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to process OCR"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/ocr`
      : `/documents/${documentId}/ocr`;
    return api.post(path);
  },
  getOCR: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to retrieve OCR result"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/ocr`
      : `/documents/${documentId}/ocr`;
    return api.get(path);
  },
  ocrPreview: (file, docType = "auto") => {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("doc_type", docType);
    return api.post("/documents/ocr-preview", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  extractData: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to extract structured data"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/extract`
      : `/documents/${documentId}/extract`;
    return api.post(path);
  },
  getExtraction: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to retrieve extraction"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/extraction`
      : `/documents/${documentId}/extraction`;
    return api.get(path);
  },
  compareWithProfile: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to compare with profile"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/compare`
      : `/documents/${documentId}/compare`;
    return api.post(path);
  },
  getComparison: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to retrieve comparison"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/comparison`
      : `/documents/${documentId}/comparison`;
    return api.get(path);
  },
  // Phase 4: Fact Integration
  integrateFacts: async (citizenId, documentId) => {
    if (!documentId) {
      return Promise.reject(new Error("Document ID is required to integrate facts"));
    }
    const path = citizenId
      ? `/documents/${citizenId}/${documentId}/integrate-facts`
      : `/documents/${documentId}/integrate-facts`;
    return api.post(path);
  },
};

// Phase 2C: database-driven dynamic form
export const formService = {
  getActive: (formCode) => cachedGet(api, `/forms/${formCode}`),
  getPrefill: (formCode) => api.get(`/forms/${formCode}/prefill`),
  getSavedAnswers: (formCode) => api.get(`/forms/${formCode}/saved-answers`),
};

export const formSubmissionService = {
  create: (formCode, data) => api.post(`/forms/${formCode}/submissions`, data),
  get: (submissionId, citizenId) =>
    api.get(`/forms/submissions/${submissionId}`, { params: { citizen_id: citizenId } }),
  update: (submissionId, data) => api.put(`/forms/submissions/${submissionId}`, data),
  complete: async (submissionId, data) => {
    const res = await api.post(`/forms/submissions/${submissionId}/complete`, data);
    invalidateClientCache("/citizens");
    invalidateClientCache("/forms");
    return res;
  },
  normalize: async (submissionId, data) => {
    const res = await api.post(`/forms/submissions/${submissionId}/normalize`, data);
    invalidateClientCache("/citizens");
    return res;
  },
};

export const translationService = {
  getLanguages: () => cachedGet(api, "/translate/languages"),
  resolve: (payload, config = {}) =>
    api.post("/translate/resolve", payload, { timeout: 20_000, ...config }),
};

export const chatService = {
  sendMessage: (message, history = [], citizenId = null) =>
    api.post("/chat", { message, history, citizen_id: citizenId || null }),
  sendWithFile: (file, message = "", history = [], citizenId = null) => {
    const formData = new FormData();
    formData.append("file", file);
    if (message) formData.append("message", message);
    formData.append("history", JSON.stringify(history || []));
    if (citizenId) formData.append("citizen_id", citizenId);
    return api.post("/chat/upload", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
};

export { api };
export default api;
