// Centralized announcement configuration structured for future admin-managed
// or API-backed announcements. Empty or inactive items are skipped gracefully.
export const ANNOUNCEMENTS = [
  {
    id: "explore-unified",
    active: true,
    priority: 1,
    textKey: "updates.item_explore",
    text: "Explore all welfare schemes in one place using search, categories, and eligibility filters.",
    to: "/explore",
    linkLabelKey: "updates.item_explore_link",
    linkLabel: "Browse schemes",
  },
  {
    id: "check-eligibility",
    active: true,
    priority: 2,
    textKey: "updates.item_eligibility",
    text: "Check which government schemes you qualify for and see clear reasons for every result.",
    to: "/check-eligibility",
    linkLabelKey: "updates.item_eligibility_link",
    linkLabel: "Check eligibility",
  },
  {
    id: "complete-profile",
    active: true,
    priority: 3,
    textKey: "updates.item_profile",
    text: "Complete your citizen profile to get faster, personalized scheme recommendations.",
    to: "/profile",
    linkLabelKey: "updates.item_profile_link",
    linkLabel: "Update profile",
  },
  {
    id: "required-documents",
    active: true,
    priority: 4,
    textKey: "updates.item_documents",
    text: "Review the required documents for each scheme before you apply.",
    to: "/documents",
    linkLabelKey: "updates.item_documents_link",
    linkLabel: "View documents",
  },
];

export function getActiveAnnouncements(items = ANNOUNCEMENTS) {
  if (!Array.isArray(items)) return [];
  return items
    .filter((item) => item && item.active !== false && (item.text || item.textKey))
    .sort((a, b) => (a.priority ?? 999) - (b.priority ?? 999));
}
