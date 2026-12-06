"""
Server-controlled translation catalog and allowlisted public content extractors.

Security invariant:
  - Callers NEVER supply arbitrary strings to translate.
  - UI translations are keyed strictly against SERVER_UI_CATALOG.
  - Dynamic content translations are extracted server-side only from
    ACTIVE public schemes and allowlisted public form definitions.
  - Citizen PII, credentials, user inputs, canonical enum/operator tokens,
    and internal IDs are NEVER extracted or sent to any external translator.
"""

from __future__ import annotations

from typing import Any, Dict, List

SUPPORTED_LANGUAGES: tuple[dict[str, str], ...] = (
    {"code": "en", "name": "English", "native_name": "English", "dir": "ltr"},
    {"code": "hi", "name": "Hindi", "native_name": "हिन्दी", "dir": "ltr"},
    {"code": "mr", "name": "Marathi", "native_name": "मराठी", "dir": "ltr"},
    {"code": "gu", "name": "Gujarati", "native_name": "ગુજરાતી", "dir": "ltr"},
    {"code": "bn", "name": "Bengali", "native_name": "বাংলা", "dir": "ltr"},
    {"code": "as", "name": "Assamese", "native_name": "অসমীয়া", "dir": "ltr"},
    {"code": "kn", "name": "Kannada", "native_name": "ಕನ್ನಡ", "dir": "ltr"},
    {"code": "ml", "name": "Malayalam", "native_name": "മലയാളം", "dir": "ltr"},
    {"code": "or", "name": "Odia", "native_name": "ଓଡ଼ିଆ", "dir": "ltr"},
    {"code": "pa", "name": "Punjabi", "native_name": "ਪੰਜਾਬੀ", "dir": "ltr"},
    {"code": "ta", "name": "Tamil", "native_name": "தமிழ்", "dir": "ltr"},
    {"code": "te", "name": "Telugu", "native_name": "తెలుగు", "dir": "ltr"},
    {"code": "ur", "name": "Urdu", "native_name": "اردو", "dir": "rtl"},
)

SUPPORTED_LANGUAGE_CODES: frozenset[str] = frozenset(
    lang["code"] for lang in SUPPORTED_LANGUAGES
)
LANGUAGE_METADATA_BY_CODE: dict[str, dict[str, str]] = {
    lang["code"]: lang for lang in SUPPORTED_LANGUAGES
}

# Official AI4Bharat IndicTrans2 (FLORES-200) language tags for all 13 UI options.
INDICTRANS2_SOURCE_LANG: str = "eng_Latn"
INDICTRANS2_TARGET_LANG_MAP: dict[str, str] = {
    "en": "eng_Latn",
    "hi": "hin_Deva",
    "mr": "mar_Deva",
    "gu": "guj_Gujr",
    "bn": "ben_Beng",
    "as": "asm_Beng",
    "kn": "kan_Knda",
    "ml": "mal_Mlym",
    "or": "ory_Orya",
    "pa": "pan_Guru",
    "ta": "tam_Taml",
    "te": "tel_Telu",
    "ur": "urd_Arab",
}

ALLOWED_PUBLIC_FORM_CODES: frozenset[str] = frozenset({"GENERAL_CITIZEN_PROFILE"})

# Server-controlled UI translation keys (complete public, citizen, and admin UI).
# Keep keys dot-namespaced and deterministic; values are canonical English.
# Placeholders like {name}, {count} are interpolated strictly client-side.
SERVER_UI_CATALOG: dict[str, str] = {
    # App & Brand
    "app.name": "VidyaSetu",
    "app.tagline": "Welfare Intelligence Platform",
    # Navigation & Header
    "nav.home": "Home",
    "nav.dashboard": "Dashboard",
    "nav.schemes": "Schemes",
    "nav.explore": "Explore",
    "nav.explore_schemes": "Explore Schemes",
    "nav.check_eligibility": "Check Eligibility",
    "nav.documents": "Documents",
    "nav.profile": "My Profile",
    "nav.admin": "Admin",
    "nav.admin_console": "Admin Console",
    "nav.help": "Help",
    "nav.login": "Login",
    "nav.citizen_login": "Citizen Login",
    "nav.citizen_login_desc": "Check schemes & manage your profile",
    "nav.admin_login": "Admin Login",
    "nav.admin_login_desc": "Platform administration dashboard",
    "nav.register": "Register",
    "nav.sign_out": "Sign out",
    "nav.account_menu": "Account menu",
    "nav.view_public_site": "View public site",
    "nav.administrator": "Administrator",
    # Language selector
    "lang.label": "Language",
    "lang.select_aria": "Select language",
    "lang.translating": "Translating…",
    "lang.fallback_notice": "Showing English fallback",
    # Common UI & Statuses
    "common.loading": "Loading…",
    "common.something_wrong": "Something went wrong",
    "common.server_error_msg": "We couldn't reach the server. Please check your connection and try again.",
    "common.retry": "Try again",
    "common.nothing_here": "Nothing here yet",
    "common.save": "Save",
    "common.saving": "Saving...",
    "common.cancel": "Cancel",
    "common.confirm": "Confirm",
    "common.working": "Working…",
    "common.close": "Close",
    "common.back": "Back",
    "common.next": "Next",
    "common.edit": "Edit",
    "common.remove": "Remove",
    "common.delete": "Delete",
    "common.submit": "Submit",
    "common.yes": "Yes",
    "common.no": "No",
    "common.not_provided": "Not provided",
    "common.please_select": "Please select",
    "common.optional": "Optional",
    "common.required": "Required",
    "common.back_home": "Back to Home",
    "common.page_not_found": "Page not found",
    "common.page_not_found_desc": "The page you're looking for doesn't exist.",
    # Footer
    "footer.citizen": "VidyaSetu — Welfare Intelligence Platform · Vishwakarma Institute of Technology, Pune",
    "footer.admin": "VidyaSetu Administration · Welfare Intelligence Platform · Vishwakarma Institute of Technology, Pune",
    # Home Page & Discovery Cards
    "home.hero_title": "Know exactly why, not just whether.",
    "home.hero_body": "VidyaSetu helps citizens discover government welfare schemes and checks which ones you qualify for using structured, deterministic scheme rules -- stored in a real database, not estimated. If you don't qualify for a scheme, you can see the specific rule behind that result.",
    "home.cta_check": "Check My Eligibility",
    "home.cta_explore": "Explore Schemes",
    "home.cat_title": "Explore schemes by category",
    "home.cat_subtitle": "Browse welfare schemes tailored to your profile, occupation, or specific eligibility requirements.",
    "home.cat_schemes_count": "{count} Schemes",
    "home.cat.college_student": "College Student",
    "home.cat.college_student_desc": "Higher education, scholarships & course assistance",
    "home.cat.school_student": "School Student",
    "home.cat.school_student_desc": "School education, stipends & student welfare",
    "home.cat.farmer": "Farmer",
    "home.cat.farmer_desc": "Agriculture, crop insurance & landholding support",
    "home.cat.pensioner": "Senior Citizen / Pensioner",
    "home.cat.pensioner_desc": "Old age pension, financial security & assistance",
    "home.cat.divyang": "Divyang / PwD",
    "home.cat.divyang_desc": "Disability assistance, aid & inclusive welfare",
    "home.cat.other": "Other Citizen Schemes",
    "home.cat.other_desc": "General welfare, employment, health & family support",
    "home.citizen_type_title": "What best describes you?",
    "home.citizen_type_note": "Student, Farmer, Senior Citizen and General Citizen start a profile matched to your actual citizen record. The other categories filter schemes by real eligibility factors already in the database (like gender, area type, or employment status) rather than a guaranteed eligibility outcome.",
    "home.rule_matched_singular": "{count} rule-matched scheme",
    "home.rule_matched_plural": "{count} rule-matched schemes",
    "home.no_matching_rules": "No matching rules",
    "home.available_schemes": "Available schemes",
    "home.view_all_schemes": "View all schemes →",
    "home.loading_schemes": "Loading schemes from the database...",
    "home.load_error_title": "Couldn't load schemes",
    "home.load_error_msg": "The scheme catalogue couldn't be reached right now.",
    "home.no_active_title": "No active schemes yet",
    "home.no_active_msg": "Once schemes are added to the database, they'll appear here automatically.",
    "home.view_details": "View details",
    "home.how_it_works": "How it works",
    "home.step1_title": "Tell us about yourself",
    "home.step1_body": "Answer a short structured profile -- the same fields the eligibility engine actually checks.",
    "home.step2_title": "Match against scheme rules",
    "home.step2_body": "Your profile is evaluated against every active scheme's stored rules, deterministically.",
    "home.step3_title": "Understand why you qualify (or don't)",
    "home.step3_body": "See the exact rule, your value, and the required value -- for every eligible and excluded scheme.",
    "home.step4_title": "Continue to official application",
    "home.step4_body": "Apply directly through the scheme's real government portal, with the required documents in hand.",
    "home.trust_title": "Where this data comes from",
    "home.trust_body": "Every scheme's eligibility rules, benefit description, and required documents are stored ahead of time from official government sources -- the same rules are applied to every citizen who checks eligibility, so results are consistent and repeatable.",
    "home.trust_span": "Schemes currently span {categories}.",
    # Citizen Type Selector blurbs
    "ctype.student": "Student",
    "ctype.student_blurb": "Education & course-based schemes",
    "ctype.farmer": "Farmer",
    "ctype.farmer_blurb": "Land holding & agriculture schemes",
    "ctype.senior": "Senior Citizen",
    "ctype.senior_blurb": "Age & pension-based schemes",
    "ctype.worker": "Worker / Labour",
    "ctype.worker_blurb": "Schemes that consider employment status",
    "ctype.women": "Women",
    "ctype.women_blurb": "Schemes that consider gender",
    "ctype.pwd": "PwD",
    "ctype.pwd_blurb": "Schemes that consider disability status",
    "ctype.tribal": "Tribal / Indigenous",
    "ctype.tribal_blurb": "Schemes that consider social category",
    "ctype.rural": "Rural Household",
    "ctype.rural_blurb": "Schemes that consider area type",
    "ctype.general": "General Citizen",
    "ctype.general_blurb": "Income & category-based schemes",
    # Explore & Schemes Pages
    "schemes.title": "Explore schemes",
    "schemes.subtitle": "Search the active welfare scheme catalogue and inspect the rules, documents, and official links recorded for each scheme.",
    "schemes.filter_heading": "Filter schemes",
    "schemes.search_label": "Search by name",
    "schemes.search_placeholder": "Search schemes",
    "schemes.category_label": "Category",
    "schemes.all_categories": "All categories",
    "schemes.relevant_factor": "Relevant factor",
    "schemes.all_citizen_groups": "All citizen groups",
    "schemes.sort_by": "Sort by",
    "schemes.sort_name": "Name A-Z",
    "schemes.sort_category": "Category",
    "schemes.sort_verified": "Last verified",
    "schemes.clear_filters": "Clear filters",
    "schemes.catalogue_title": "Scheme catalogue",
    "schemes.empty_title": "No schemes match your current filters.",
    "schemes.empty_msg": "Try a different search or clear one of the filters.",
    "schemes.loading": "Loading schemes...",
    "schemes.error_title": "Unable to load schemes",
    "schemes.error_msg": "Unable to load schemes. Please try again.",
    "schemes.official_source": "Official source",
    "schemes.application_available": "Application available",
    "explore.title": "Explore Schemes",
    "explore.subtitle": "Discover central and state government schemes tailored to your profile. Filter by persona, income threshold, state, age, and category to explore welfare opportunities before running a formal eligibility evaluation.",
    "explore.filters_title": "Search & Filter Criteria",
    "explore.reset_all": "Reset all",
    "explore.search_label": "Search Keywords",
    "explore.search_placeholder": "Search scheme name, department, or benefits (e.g. Kisan, Scholarship, Housing)...",
    "explore.persona_label": "Target Persona",
    "explore.all_personas": "All Personas",
    "explore.income_label": "Annual Income (₹)",
    "explore.income_placeholder": "e.g. 250000",
    "explore.state_label": "State / Domicile",
    "explore.all_states": "All States (Nationwide)",
    "explore.age_label": "Applicant Age",
    "explore.age_placeholder": "e.g. 28",
    "explore.category_label": "Scheme Category",
    "explore.all_categories": "All Categories",
    "explore.central_note": "* Nationwide central schemes are automatically included when filtering by state.",
    "explore.clear": "Clear",
    "explore.apply_filters": "Apply Filters",
    "explore.active_filters": "Active filters:",
    "explore.discovered_schemes": "Discovered Schemes",
    "explore.filtering": "Filtering scheme catalogue...",
    "explore.error_msg": "An error occurred while querying schemes. Please verify your connection or retry.",
    "explore.empty_title": "No schemes match your selected criteria",
    "explore.empty_msg": "No active government welfare schemes matched your combined filters. Try clearing or widening your income, age, or category parameters.",
    "explore.reset_all_filters": "Reset all filters",
    "explore.direct_benefit": "Direct Benefit:",
    "explore.official_portal": "Official portal",
    "explore.check_eligibility": "Check eligibility",
    "explore.err_age": "Age must be an integer between 0 and 130",
    "explore.filter_search": "Search",
    "explore.filter_persona": "Persona",
    "explore.filter_income": "Income",
    "explore.filter_state": "State",
    "explore.filter_age": "Age",
    "explore.years_short": "yrs",
    "explore.filter_category": "Category",
    "explore.all_factors": "All Factors",
    "explore.sort_default": "Default Order",
    "explore.quick_categories": "Quick Categories",
    "explore.filter_factor": "Factor",
    "explore.remove_filter": "Remove filter {filter}",
    "explore.err_income": "Income must be a valid positive amount",
    "explore.persona.FARMER": "Farmer / Agriculture",
    "explore.persona.STUDENT": "Student / Youth",
    "explore.persona.SENIOR": "Senior Citizen (60+)",
    "explore.persona.BUSINESS": "Self-Employed / Vendor",
    "explore.persona.PWD": "Person with Disability (PWD)",
    "explore.persona.GENERAL": "General Citizen",
    "explore.cat.AGRICULTURE": "Agriculture & Rural",
    "explore.cat.EDUCATION": "Education & Scholarships",
    "explore.cat.HEALTHCARE": "Healthcare & Insurance",
    "explore.cat.HOUSING": "Housing & Shelter",
    "explore.cat.PENSION": "Pension & Social Security",
    "explore.cat.ENERGY": "Energy & Utilities",
    "explore.cat.EMPLOYMENT": "Employment & Skilling",
    # Scheme Detail Page
    "scheme_detail.back": "Back to schemes",
    "scheme_detail.loading": "Loading scheme details...",
    "scheme_detail.not_found_title": "Scheme not found",
    "scheme_detail.not_found_msg": "This scheme is not available in the catalogue.",
    "scheme_detail.error_title": "Unable to load scheme",
    "scheme_detail.error_msg": "We could not load this scheme right now. Please try again.",
    "scheme_detail.what_you_get": "WHAT YOU GET",
    "scheme_detail.overview": "Overview",
    "scheme_detail.criteria": "Eligibility criteria",
    "scheme_detail.criteria_note": "Every condition below is checked against your profile. Rule groups are combined with",
    "scheme_detail.no_rules": "No eligibility rules listed",
    "scheme_detail.rules_operator": "Rules:",
    "scheme_detail.not_met": "Not met?",
    "scheme_detail.required_docs": "Required documents",
    "scheme_detail.no_docs": "No documents listed",
    "scheme_detail.mandatory": "MANDATORY",
    "scheme_detail.supporting": "SUPPORTING",
    "scheme_detail.official_info": "Official information",
    "scheme_detail.application_portal": "Application portal",
    "scheme_detail.last_verified": "Last verified:",
    "scheme_detail.no_official_info": "No official links or verification date are listed.",
    "scheme_detail.for_citizens": "For {persona} citizens",
    # Auth & Gates
    "auth.loading_account": "Loading account…",
    "auth.sign_in": "Sign in",
    "auth.admin_sign_in": "Administrator sign in",
    "auth.sign_in_citizen_desc": "Welcome back. Sign in with the email and password you used when you created your account.",
    "auth.sign_in_admin_desc": "Restricted area for platform administrators. Regular users should use Citizen Login.",
    "auth.continue_google": "Continue with Google",
    "auth.connecting_google": "Connecting to Google…",
    "auth.continue_digilocker": "Continue with DigiLocker",
    "auth.connecting_digilocker": "Connecting to DigiLocker…",
    "auth.or": "OR",
    "auth.or_register": "OR REGISTER WITH EMAIL & PASSWORD",
    "auth.email": "Email",
    "auth.email_address": "Email address",
    "auth.password": "Password",
    "auth.forgot_password": "Forgot password?",
    "auth.forgot_password_msg": "Password reset is disabled in development mode. You can create a new account or sign in with another method.",
    "auth.no_account": "Don't have an account? Sign up",
    "auth.has_account": "Already have an account? Sign in",
    "auth.signing_in": "Signing in...",
    "auth.sign_in_admin_btn": "Sign in as administrator",
    "auth.admin_note": "Administrator accounts are provisioned by an existing admin via the Users dashboard — there is no admin self-registration.",
    "auth.demo_note": "This is a demo welfare portal. Account data is stored only so you can sign in again and see your own profile.",
    "auth.create_account": "Create your account",
    "auth.create_account_desc": "Create an account to save your profile, check your eligibility, and see your results later. Your email and password let you sign back in.",
    "auth.creating_account": "Creating account...",
    "auth.create_continue": "Create account and continue",
    "auth.edit_later_note": "You can edit this information later from your profile page.",
    "auth.your_profile": "Your profile",
    "auth.details_share": "Details you want to share",
    "auth.verifying": "Verifying with {provider}…",
    "auth.verify_wait": "Please wait while we complete your sign-in securely.",
    "auth.failed_title": "Authentication Failed",
    "auth.return_sign_in": "Return to Sign in",
    "auth.not_authorized_title": "Not authorized",
    "auth.not_authorized_msg": "This area is restricted to platform administrators. If you believe you should have access, ask an existing admin to grant your account the ADMIN role.",
    "auth.checking_access": "Checking your access...",
    "gate.complete_profile": "Complete your profile",
    "gate.complete_profile_desc": "You have an account, but your profile is not ready yet. Please fill in your details so we can check your eligibility and save your results.",
    "gate.fill_profile": "Fill in my profile",
    "gate.what_describes": "What best describes you?",
    "gate.what_describes_desc": "Select all that apply. This helps us customize the questions and sections relevant to you.",
    "gate.continue": "Continue",
    "gate.select_one_type": "Please select at least one profile type.",
    # Dashboard & Audit
    "dash.loading": "Loading your dashboard...",
    "dash.error_title": "Unable to load dashboard",
    "dash.error_msg": "Please try again later.",
    "dash.welcome_new": "Welcome to VidyaSetu",
    "dash.welcome_back": "Welcome back, {name}",
    "dash.citizen_fallback": "Citizen",
    "dash.summary_sub": "Here is a summary of your current welfare status and pending actions.",
    "dash.complete_profile_prompt": "You need to create your citizen profile before you can see your dashboard and welfare recommendations.",
    "dash.start_profile": "Start Profile",
    "dash.profile_status": "Profile Status",
    "dash.profile_complete": "Profile Complete",
    "dash.profile_incomplete": "Profile Incomplete",
    "dash.your_domains": "Your Domains",
    "dash.view_edit_profile": "View / Edit Profile",
    "dash.edit_domains": "Edit Domains",
    "dash.eligibility_summary": "Eligibility Summary",
    "dash.not_checked_yet": "Eligibility has not been checked yet. Update your profile to generate recommendations.",
    "dash.eligible_schemes": "Eligible Schemes",
    "dash.not_eligible": "Not Eligible",
    "dash.view_all_results": "View All Results",
    "dash.document_status": "Document Status",
    "dash.no_docs_yet": "No documents uploaded yet.",
    "dash.overall_completion": "Overall Completion",
    "dash.valid": "Valid",
    "dash.invalid": "Invalid",
    "dash.review_required": "Review Required",
    "dash.not_uploaded": "Not Uploaded",
    "dash.all_docs_complete": "All required documents are complete.",
    "dash.docs_attention": "Documents needing attention:",
    "dash.manage_documents": "Manage Documents",
    "dash.recommended_preview": "Recommended Schemes Preview",
    "dash.no_eligible_found": "No eligible schemes found based on the current profile.",
    "dash.eligible": "Eligible",
    "dash.docs_complete": "Documents Complete",
    "dash.docs_pending": "Documents Pending",
    "audit.loading": "Auditing profile consistency and record freshness...",
    "audit.unavailable": "Profile Audit Unavailable",
    "audit.healthy_title": "Profile Consistent & Up-to-Date",
    "audit.healthy_default": "No conflicting records, stale facts, or critical missing information detected.",
    "audit.attention_title": "Profile Attention Required",
    "audit.hide_details": "Hide Details",
    "audit.review_issues": "Review Issues",
    "audit.note": "Audit Note: Findings highlight discrepancies, outdated declarations, or missing attributes across your records. They indicate areas where keeping your profile updated ensures complete and accurate welfare eligibility assessments.",
    "audit.update_profile": "Update Profile in Settings →",
    "audit.confirmed_conflicts": "Confirmed Conflicts",
    "audit.possible_conflicts": "Possible Conflicts",
    "audit.stale_facts": "Outdated / Stale Information",
    "audit.missing_info": "Missing Profile Information",
    "audit.other_findings": "Other Profile Findings",
    "audit.recommended_action": "Recommended Action:",
    # Documents Page
    "docs.title": "Your Documents",
    "docs.subtitle": "Upload documents required for your profile type. The system will automatically verify whether the correct document type was provided.",
    "docs.loading": "Loading your document requirements...",
    "docs.profile_not_found": "Profile not found",
    "docs.create_profile_first": "Please create a citizen profile first.",
    "docs.load_error": "Unable to load document requirements.",
    "docs.summary_title": "Required Documents Summary",
    "docs.summary_total": "{count} total required documents",
    "docs.valid_count": "{count} valid",
    "docs.invalid_count": "{count} invalid",
    "docs.review_count": "{count} review required",
    "docs.not_uploaded_count": "{count} not uploaded",
    "docs.section_suffix": "{domain} Documents",
    "docs.none_required": "No documents required for this section.",
    "docs.status_label": "Status:",
    "docs.status_valid": "Valid",
    "docs.status_invalid": "Incorrect document",
    "docs.status_review": "Review Required",
    "docs.status_uploaded": "Uploaded",
    "docs.detected_type": "Detected type:",
    "docs.validation_msg": "Validation message:",
    "docs.file_label": "File:",
    "docs.replace": "Replace Document",
    "docs.upload": "Upload Document",
    "docs.uploading": "Uploading...",
    "docs.delete": "Delete Document",
    "docs.deleting": "Deleting...",
    "docs.upload_success": "Document uploaded successfully.",
    "docs.upload_failed": "Upload failed. Please check the file and try again.",
    "docs.not_uploaded_label": "Not uploaded",
    "docs.delete_failed": "Failed to delete document.",
    "docs.confirm_delete": "Are you sure you want to delete your uploaded {name}?",
    # Check Eligibility, Results & Why Excluded
    "elig.loading": "Loading your profile & eligibility...",
    "elig.service_error_title": "Unable to load eligibility service",
    "elig.service_error_msg": "The service is currently reconnecting. Please retry.",
    "elig.gate_title": "Check Your Eligibility",
    "elig.gate_desc": "Sign in to securely check which welfare schemes and scholarships you qualify for based on your canonical citizen profile.",
    "elig.login_register": "Login / Register",
    "elig.complete_title": "Complete Your Profile",
    "elig.complete_desc": "Add your education, income, category, and location details so we can accurately evaluate scheme eligibility.",
    "elig.profile_completion": "Profile Completion",
    "elig.required_for_elig": "Required for Scheme Eligibility:",
    "elig.complete_my_profile": "Complete My Profile",
    "elig.page_title": "Check Scheme Eligibility",
    "elig.page_desc": "Instantly evaluate which government welfare schemes and scholarships match your profile.",
    "elig.citizen_profile": "Citizen Profile",
    "elig.last_updated": "Last Updated:",
    "elig.checking": "Checking...",
    "elig.recheck": "Re-check Eligibility",
    "elig.review_profile": "Review My Profile",
    "elig.evaluating_title": "Checking your eligibility...",
    "elig.evaluating_desc": "Evaluating active central and state welfare rules against your canonical profile facts.",
    "elig.eval_error_title": "Evaluation Error",
    "elig.eligible_for_you": "Eligible for You",
    "elig.matching_count": "({count} matching)",
    "elig.view_scheme": "View Scheme",
    "elig.no_matches_title": "No matching schemes found yet",
    "elig.no_matches_desc": "We checked available schemes against your profile. You may not meet specific criteria for currently published schemes.",
    "elig.possible_reasons": "Possible reasons:",
    "elig.reason_missing": "• Missing profile information (e.g. academic marks, farmer type)",
    "elig.reason_edu": "• Required education level or branch criteria",
    "elig.reason_income": "• Income threshold limits",
    "elig.reason_cat": "• Social category or location restrictions",
    "elig.review_update_profile": "Review & Update Profile",
    "elig.why_not_matched": "Why other schemes didn't match ({count})",
    "elig.back_summary": "Back to Profile Summary",
    "elig.submit_evaluate": "Submit & Evaluate",
    "elig.next_section": "Next Section",
    "results.loading": "Loading eligibility results...",
    "results.title": "Your eligibility results",
    "results.subtitle": "These results are based on the eligibility rules currently stored for each evaluated scheme.",
    "results.for_citizen": "Results for",
    "results.evaluated": "EVALUATED",
    "results.eligible": "ELIGIBLE",
    "results.info_needed": "INFORMATION NEEDED",
    "results.not_eligible": "NOT ELIGIBLE",
    "results.total_evaluated_tab": "Total Evaluated",
    "results.eligible_tab": "Eligible",
    "results.info_needed_tab": "Info Needed",
    "results.not_eligible_tab": "Not Eligible",
    "results.reevaluate_all": "Re-evaluate All",
    "results.reevaluating": "Re-evaluating...",
    "results.disclaimer": "Rule match score indicates criteria alignment based on stored profile information. It is not a guarantee of government grant approval or disbursement.",
    "results.stale_badge": "WARNING: STALE RESULT",
    "results.stale_msg": "Scheme rules have changed since your last evaluation. This result may no longer be accurate. Re-evaluate before relying on it.",
    "results.match_score": "Match Score:",
    "results.why_recommended": "Why recommended:",
    "results.doc_readiness": "Document Readiness",
    "results.doc_complete": "COMPLETE",
    "results.doc_missing": "MISSING DOCUMENTS",
    "results.upload_docs": "Upload Documents",
    "results.view_docs": "View Documents",
    "results.eligible_heading": "Eligible schemes",
    "results.info_needed_heading": "Information needed",
    "results.not_eligible_heading": "Not currently eligible",
    "results.provide_missing": "Provide missing info",
    "results.additional_info": "Additional information required:",
    "results.why_excluded": "Why excluded?",
    "results.show_failed_rules": "Show failed eligibility rules",
    "results.check_again": "Check eligibility again",
    "results.failed_rule_count": "Failed rule count:",
    "results.meets_req": "Meets requirement",
    "results.does_not_meet": "Does not meet requirement",
    "results.info_not_provided": "Information not provided",
    "results.parameter": "Parameter",
    "results.your_value": "Your value",
    "results.requirement": "Requirement",
    "results.result": "Result",
    "why_excluded.back": "Back to results",
    "why_excluded.title": "Why excluded?",
    "why_excluded.subtitle": "This explains eligibility-rule exclusion only. It does not diagnose application status or document discrepancies.",
    "gap.title": "Eligibility Gap Analysis",
    "gap.criteria_not_met": "Criteria Not Met",
    "gap.missing_info": "Missing Information",
    "gap.docs_review": "Documents to Review or Provide",
    "gap.disclaimer": "Addressing these gaps helps align your profile criteria with scheme rules. It does not guarantee scheme eligibility, approval, or disbursement.",
    "alt.title": "Suggested Alternative Schemes",
    "alt.subtitle": "Based on your profile, you may be interested in these related schemes.",
    "alt.confirmed_eligible": "Confirmed Eligible",
    "alt.suggested_option": "Suggested Option",
    "alt.disclaimer": "These are suggested alternatives, not a guarantee of eligibility or approval.",
    "sim.title": "What-If Eligibility Simulation",
    "sim.subtitle": "Explore how hypothetical profile changes would affect your eligibility without saving anything to your real profile.",
    "sim.open": "Open Simulation",
    "sim.close": "Close Simulation",
    "sim.run": "Run Simulation",
    "sim.running": "Simulating...",
    "sim.reset": "Reset Overrides",
    "sim.note": "Note: What-If simulation results are purely hypothetical and do not alter your registered citizen profile, official records, or guarantee government scheme approval or grant disbursement.",
    "sim.comparison": "Simulation Comparison",
    "sim.newly_eligible": "Newly Eligible",
    "sim.newly_ineligible": "Newly Ineligible",
    "sim.unaltered": "Unaltered Eligible",
    "sim.improved_score": "Improved Score",
    "sim.baseline": "Baseline",
    "sim.simulated": "Simulated",
    # Help Page
    "help.title": "VidyaSetu Help Center",
    "help.intro": "VidyaSetu is a deterministic welfare intelligence platform designed to help citizens discover government welfare schemes and check eligibility with mathematical certainty — never approximations, unverified estimates, or generative AI guesses.",
    "help.principles_title": "Core Platform Principles",
    "help.principle1_title": "Deterministic Evaluation",
    "help.principle1_body": "Every scheme rule is audited from official government gazettes and evaluated using structured logic trees. The same profile always yields the exact same auditable outcome.",
    "help.principle2_title": "Tri-State Accuracy",
    "help.principle2_body": "We never assume an unstated fact is false. If information is missing, evaluation reports insufficient information rather than disqualifying you prematurely.",
    "help.principle3_title": "Citizen Privacy & Ownership",
    "help.principle3_body": "Your profile is bound directly to your authenticated citizen account. Only you can access or re-evaluate your eligibility records.",
    "help.tristate_title": "Understanding Your Eligibility Results",
    "help.tristate_intro": "VidyaSetu evaluates your profile against both Abstract Syntax Tree (AST) logical rule trees and official baseline criteria. Every assessment outcome falls into one of three distinct statuses:",
    "help.eligible_desc": "All mandatory conditions and criteria defined in the active scheme rule version are satisfied by your stored profile facts. You meet the official criteria to submit an application through the government portal.",
    "help.insufficient_desc": "The scheme requires specific information that is currently missing from your profile (for example, annual family income, land holding size, or caste category).",
    "help.insufficient_action": "Action to take: Look at the highlighted missing fields on the Results card and click \"Provide missing info\" to update your profile questionnaire.",
    "help.not_eligible_desc": "Based on your stored profile facts, one or more mandatory eligibility requirements were not met (such as an income ceiling exceeded, age outside the eligible range, or state jurisdiction mismatch). The card explains the exact criterion that was not satisfied.",
    "help.accounts_title": "Accounts & Dynamic Profile Questionnaires",
    "help.auth_card_title": "User Authentication & Identity",
    "help.auth_card_body": "Citizens create private accounts using email and password. Each account is securely associated with a unique Citizen Identity (citizen_id). Your evaluations and profile details are encrypted and accessible only by you.",
    "help.dynamic_forms_title": "Dynamic Questionnaires",
    "help.dynamic_forms_body": "Questions are loaded dynamically from the platform database rather than hardcoded in the frontend. Answers are normalized into structured profile facts with version-pinned history and audit provenance.",
    "help.explore_title": "Explore Schemes & Multi-Dimensional Filtering",
    "help.explore_intro": "Citizens can browse and discover government welfare schemes across India using our five-dimensional filtering engine:",
    "help.sim_title": "What-If Eligibility Simulation",
    "help.sim_body1": "On your Results page, the What-If Eligibility Simulation tool allows you to test hypothetical profile adjustments (such as simulated annual income, educational enrollment, or marital status) to explore future eligibility opportunities without altering your verified citizen profile.",
    "help.sim_body2": "Simulations execute the deterministic evaluation engine against temporary in-memory overrides, displaying comparative before-and-after results without modifying saved database records.",
    "help.docs_title": "Document Readiness vs. Eligibility Facts",
    "help.disclaimer_title": "Official Disclaimer & Advisory Scope",
    "help.disclaimer_body": "VidyaSetu is an independent pre-application advisory and intelligence platform. We do not process government applications, disburse funds, or grant official statutory approvals. Eligibility assessments are based on published rules and stored profile data. Final scheme benefits are determined exclusively by the respective government departments and implementing agencies following official verification.",
    # Profile Wizard & Fields
    "profile.title_view": "My Profile",
    "profile.title_wizard": "Citizen Profile Wizard",
    "profile.subtitle_view": "Canonical profile record for eligibility evaluation and scheme applications.",
    "profile.subtitle_wizard": "Complete your 7-step profile to unlock and apply for government welfare schemes & scholarships.",
    "profile.edit_profile": "Edit Profile",
    "profile.view_profile": "View Profile",
    "profile.exit": "Exit",
    "profile.save_draft": "Save Draft",
    "profile.saving_draft": "Saving Draft...",
    "profile.draft_saved": "Draft saved successfully.",
    "profile.prev_step": "← Previous Step",
    "profile.next_step": "Next Step →",
    "profile.submit_profile": "Submit Profile ✓",
    "profile.submitting_profile": "Submitting Profile...",
    "profile.loading": "Loading citizen profile...",
    "profile.sign_in_required": "Sign in required",
    "profile.sign_in_msg": "Please sign in or register to access and manage your citizen profile.",
    "profile.add_qualification": "+ Add Qualification",
    "profile.edit_qualification": "Edit Qualification",
    "profile.new_qualification": "Add New Qualification",
    "profile.step_basic": "Basic Info",
    "profile.step_education": "Education",
    "profile.step_financial": "Family & Income",
    "profile.step_social": "Social & Disability",
    "profile.step_location": "Location",
    "profile.step_specifics": "Specifics",
    "profile.step_review": "Review",
    "profile.first_name": "First Name",
    "profile.middle_name": "Middle Name",
    "profile.last_name": "Last Name",
    "profile.full_name": "Full Name",
    "profile.dob": "Date of Birth",
    "profile.gender": "Gender",
    "profile.mobile": "Mobile Number",
    "profile.email": "Registered Email",
    "profile.annual_income": "Annual Family Income (₹)",
    "profile.employment_status": "Employment Status",
    "profile.income_source": "Primary Income Source",
    "profile.poverty_category": "Poverty / Ration Category",
    "profile.family_size": "Total Family Members",
    "profile.land_holding": "Agricultural Land Holding (Hectares)",
    "profile.bpl_holder": "BPL Card Holder",
    "profile.tax_payer": "Income Tax Payer",
    "profile.social_category": "Social Category",
    "profile.marital_status": "Marital Status",
    "profile.disability_status": "Disability Status",
    "profile.permanent_address": "Permanent Address",
    "profile.current_address": "Current Address",
    "profile.area_type": "Area Type",
    "profile.state": "State",
    "profile.district": "District",
    "profile.pincode": "PIN Code",
    # Admin Console
    "admin.manage": "Manage",
    "admin.overview": "Overview",
    "admin.overview_desc": "Platform-wide snapshot. Counts are live from the database — nothing cached or estimated.",
    "admin.users": "Users",
    "admin.users_desc": "Accounts and their platform roles. Granting ADMIN gives full dashboard access on next sign-in.",
    "admin.schemes": "Schemes",
    "admin.schemes_desc": "Full catalogue — active and archived. Metadata editing, rules, required documents, sources and verification live in each scheme's detail view.",
    "admin.submissions": "Submissions",
    "admin.submissions_desc": "Read-only monitoring of citizen form submissions. Answers are shown for inspection only — they are never edited from here.",
    "admin.sources": "Sources",
    "admin.sources_desc": "Authoritative government sources for scheme information. Fetching stores a verbatim raw snapshot with a SHA-256 hash for provenance — it never modifies published scheme rules.",
    "admin.create_scheme": "+ Create scheme",
    "admin.open_detail": "Open detail",
    "admin.archive": "Archive",
    "admin.restore": "Restore",
    "admin.make_admin": "Make admin",
    "admin.revoke_admin": "Revoke admin",
    "admin.fetch_now": "Fetch now",
    "admin.fetching": "Fetching…",
    "admin.register_source": "+ Register source",
    "admin.search": "Search",
    "admin.status": "Status",
    # Form Controls
    "form.add_family_member": "Add family member",
    "form.step_of": "STEP {current} OF {total}",
    "form.pct_complete": "{pct}% complete",
    # Validation Messages (canonical English templates)
    "val.first_name_req": "First name is required.",
    "val.first_name_min": "First name must be at least 2 characters.",
    "val.first_name_alpha": "Please enter a valid first name. Numbers and special characters are not allowed.",
    "val.middle_name_min": "Middle name must be at least 2 characters.",
    "val.middle_name_alpha": "Please enter a valid middle name. Numbers and special characters are not allowed.",
    "val.last_name_req": "Last name is required.",
    "val.last_name_min": "Last name must be at least 2 characters.",
    "val.last_name_alpha": "Please enter a valid last name. Numbers and special characters are not allowed.",
    "val.mobile_req": "Mobile number is required.",
    "val.mobile_valid": "Please enter a valid 10-digit mobile number.",
    "val.email_req": "Email address is required.",
    "val.email_valid": "Please enter a valid email address.",
    "val.dob_req": "Date of birth is required.",
    "val.dob_valid": "Please enter a valid date of birth.",
    "val.dob_future": "Date of birth cannot be in the future.",
    "val.income_valid": "Please enter a valid income amount.",
    "val.income_neg": "Income cannot be negative.",
    "val.pincode_valid": "Please enter a valid 6-digit pincode.",
    # Canonical Category, Parameter & Value Labels
    "cat.AGRICULTURE": "Agriculture",
    "cat.EDUCATION": "Education",
    "cat.HEALTHCARE": "Healthcare",
    "cat.HOUSING": "Housing",
    "cat.PENSION": "Pension",
    "cat.ENERGY": "Energy",
    "cat.EMPLOYMENT": "Employment",
    "cat.OTHER": "Other",
    "status.ACTIVE": "ACTIVE",
    "status.INACTIVE": "INACTIVE",
    "status.EXPIRED": "EXPIRED",
    "param.age": "Age",
    "param.gender": "Gender",
    "param.citizen_type": "Citizen type",
    "param.annual_income": "Annual family income",
    "param.poverty_category": "Poverty category (ration card type)",
    "param.land_holding_size": "Land holding size",
    "param.is_bpl_card_holder": "BPL card",
    "param.is_income_tax_payer": "Income-tax payer status",
    "param.employment_status": "Employment status",
    "param.social_category": "Social category",
    "param.education_level": "Education level",
    "param.disability_status": "Disability status",
    "param.area_type": "Area type",
    "param.state": "State",
    "val_label.FARMER": "Farmer",
    "val_label.STUDENT": "Student",
    "val_label.SENIOR": "Senior Citizen",
    "val_label.GENERAL": "General Citizen",
    "val_label.MALE": "Male",
    "val_label.FEMALE": "Female",
    "val_label.OTHER": "Other",
    "val_label.APL": "APL (Above Poverty Line)",
    "val_label.BPL": "BPL (Below Poverty Line)",
    "val_label.AAY": "AAY (Antyodaya Anna Yojana)",
    "val_label.RURAL": "Rural",
    "val_label.URBAN": "Urban",
    "val_label.SEMI_URBAN": "Semi-Urban",
    "val_label.GEN": "General",
    "val_label.OBC": "OBC",
    "val_label.SC": "SC",
    "val_label.ST": "ST",
    "val_label.NONE": "None",
    "val_label.PHYSICALLY_DISABLED": "Physically disabled",
    "val_label.VISUALLY_IMPAIRED": "Visually impaired",
    "val_label.HEARING_IMPAIRED": "Hearing impaired",
    "val_label.EMPLOYED": "Employed",
    "val_label.UNEMPLOYED": "Unemployed",
    "val_label.SELF_EMPLOYED": "Self-employed",
    "val_label.RETIRED": "Retired",
    "val_label.ILLITERATE": "Illiterate",
    "val_label.PRIMARY": "Primary",
    "val_label.SECONDARY": "Secondary (10th)",
    "val_label.HIGHER_SECONDARY": "Higher Secondary (12th)",
    "val_label.GRADUATE": "Graduate",
    "val_label.POST_GRADUATE": "Post Graduate",
    # Document Types
    "doc_type.IDENTITY_PROOF": "Identity Proof",
    "doc_type.ADDRESS_PROOF": "Address / Domicile Proof",
    "doc_type.10TH_MARKSHEET": "10th Marksheet",
    "doc_type.12TH_MARKSHEET": "12th Marksheet",
    "doc_type.COLLEGE_BONAFIDE": "College Bonafide",
    "doc_type.PREVIOUS_MARKSHEET": "Previous Semester/Year Marksheet",
    "doc_type.INCOME_CERTIFICATE": "Income Certificate",
    "doc_type.CASTE_CERTIFICATE": "Caste Certificate",
    "doc_type.CASTE_VALIDITY": "Caste Validity",
    "doc_type.BANK_PROOF": "Bank/Account Proof",
    "doc_type.LAND_RECORD": "Land Ownership/Land Record",
    "doc_type.FARMER_DOCUMENT": "Relevant Farmer/Land Documents",
    "doc_type.DISABILITY_CERTIFICATE": "Disability Certificate",
    "doc_type.AGE_PROOF": "Age/Date-of-Birth Proof",
    "doc_type.UDYAM_REGISTRATION": "Business Registration/Udyam",
    # Extended page, wizard, eligibility, and admin labels
    "admin.active_schemes": "Active schemes",
    "admin.add_group": "+ Add group",
    "admin.add_requirement": "+ Add requirement",
    "admin.adjust_filters": "Adjust the search or status filter.",
    "admin.all_optional_except_name": "All fields optional except the name",
    "admin.all_schemes_back": "← All schemes",
    "admin.answers_count": "{count} answers",
    "admin.archive_confirm_title": "Archive this scheme?",
    "admin.authority_name": "Authority name",
    "admin.base_url_hint": "Base URL (https://…)",
    "admin.benefit": "Benefit",
    "admin.benefit_desc": "Benefit description",
    "admin.close_editor": "Close editor",
    "admin.col_actions": "Actions",
    "admin.col_created": "Created",
    "admin.col_linked_citizen": "Linked citizen",
    "admin.col_roles": "Roles",
    "admin.completed_prefix": "Completed",
    "admin.create_a_scheme": "Create a scheme",
    "admin.create_first_scheme": "Create the first scheme above.",
    "admin.create_scheme_btn": "Create scheme",
    "admin.create_scheme_note": "Creates curated scheme metadata only — no eligibility rules and no required documents yet. An active scheme with zero rules is evaluated as not eligible for citizens until rules are added in the scheme's detail view. Nothing here claims the scheme was verified against official sources — that is a separate deliberate action.",
    "admin.create_source_btn": "Create source",
    "admin.creating": "Creating…",
    "admin.delete_confirm_title": "Delete this scheme?",
    "admin.department": "Department",
    "admin.description": "Description",
    "admin.dismiss": "Dismiss",
    "admin.edit_metadata": "Edit metadata",
    "admin.err_create_source": "Could not create source.",
    "admin.err_docs_title": "Unable to load documents",
    "admin.err_load_scheme_breakdown": "Scheme breakdown could not be loaded.",
    "admin.err_load_sources": "Could not load sources.",
    "admin.err_load_stats": "Could not load platform statistics.",
    "admin.err_load_submission_detail": "Could not load submission detail.",
    "admin.err_load_submissions": "Could not load submissions.",
    "admin.err_load_users": "Could not load users.",
    "admin.err_overview_title": "Unable to load overview",
    "admin.err_role_update": "Role update failed.",
    "admin.err_rules_title": "Unable to load rules",
    "admin.err_save_failed": "Save failed.",
    "admin.err_sources_title": "Unable to load sources",
    "admin.err_submissions_title": "Unable to load submissions",
    "admin.err_users_title": "Unable to load users",
    "admin.filter_all": "All",
    "admin.finished": "Finished",
    "admin.groups_combine_with": "Groups combine with",
    "admin.hide_detail": "Hide detail",
    "admin.hide_runs": "Hide runs",
    "admin.inactive_schemes": "Inactive / archived",
    "admin.last_verified_on": "last verified on {date}",
    "admin.link_snapshot_heading": "Link an existing source snapshot",
    "admin.linked_snapshots": "Linked source snapshots",
    "admin.loading_answers": "Loading answers…",
    "admin.loading_linked_sources": "Loading linked sources...",
    "admin.loading_req_docs": "Loading required documents...",
    "admin.loading_rule_groups": "Loading rule groups...",
    "admin.loading_snapshot": "Loading snapshot…",
    "admin.loading_sources": "Loading sources...",
    "admin.loading_stats": "Loading platform statistics...",
    "admin.loading_submissions": "Loading submissions...",
    "admin.loading_users": "Loading users...",
    "admin.manage_schemes_btn": "Manage schemes →",
    "admin.need_attention": "need attention",
    "admin.never_verified": "no verification has ever been recorded for this scheme",
    "admin.no_answers_yet": "No answers saved yet.",
    "admin.no_department": "No department",
    "admin.no_raw_snapshot": "No raw snapshot stored for this run.",
    "admin.no_registrations": "No registrations yet.",
    "admin.no_schemes_match": "No schemes match",
    "admin.no_schemes_yet": "No schemes yet",
    "admin.no_sources_yet": "No sources registered yet. Register one to start ingesting.",
    "admin.no_submissions_match": "No submissions match this filter.",
    "admin.not_completed": "Not completed",
    "admin.not_verified_badge": "NOT VERIFIED",
    "admin.nothing_linked_msg": "Fetch a source on the Sources pages, then link its snapshot here so rule citations and provenance can be traced.",
    "admin.nothing_linked_title": "Nothing linked yet",
    "admin.open_citizen_site_title": "Open the citizen site in this tab",
    "admin.operator_desc": "Scheme-level operator: with AND, every group's conditions must pass; with OR, one passing group is enough. Changing it changes eligibility outcomes for every citizen evaluated against this scheme — never part of ordinary metadata editing.",
    "admin.read_only_answers_note": "Read-only — citizen answers can only be changed by the citizen through their own submission flow.",
    "admin.recent_registrations": "Recent registrations",
    "admin.record": "Record",
    "admin.record_verification": "Record verification",
    "admin.records_created": "Records created",
    "admin.register_source_heading": "Register a scheme source",
    "admin.req_docs_desc": "The checklist citizens are asked for. Mandatory documents missing/invalid block a citizen's recommendation; optional ones never do.",
    "admin.restore_confirm_title": "Restore this scheme?",
    "admin.role_granted_msg": "ADMIN role granted to {email}.",
    "admin.role_none": "none",
    "admin.role_removed_msg": "ADMIN role removed from {email}.",
    "admin.rule_groups": "Rule groups",
    "admin.runs": "Runs",
    "admin.save_metadata": "Save metadata",
    "admin.saved_meta_notice": "Saved. This was metadata only — the scheme was NOT verified.",
    "admin.scheme_created_notice": "Scheme “{name}” created — open it to add rules and required documents.",
    "admin.scheme_name": "Scheme name",
    "admin.scheme_search_placeholder": "Name, department, category…",
    "admin.schemes_by_state": "Schemes by state",
    "admin.schemes_no_rules": "Active schemes without rules",
    "admin.search_by_email": "Search by email",
    "admin.source_name": "Source name",
    "admin.source_type": "Source type",
    "admin.started": "Started",
    "admin.switch_to_op": "Switch to {op}",
    "admin.tab_documents": "Required documents",
    "admin.target_persona": "Target persona",
    "admin.unnamed_citizen": "Unnamed citizen",
    "admin.unsaved_changes": "Unsaved changes",
    "admin.updated_prefix": "updated",
    "admin.verification_explain": "Verification means an admin checked this scheme's rules and required documents against the official sources. Ordinary metadata edits (saving the description, URLs, status…) never claim verification and never touch this state.",
    "admin.verification_state": "Verification state",
    "admin.verified_badge": "VERIFIED",
    "admin.verified_prefix": "Verified",
    "admin.verify_this_scheme": "Verify this scheme",
    "admin.via_source": "via",
    "admin.view_answers": "View answers",
    "admin.view_raw_snapshot": "View raw snapshot",
    "alt.match_prefix": "Match:",
    "alt.suggestions_plural": "{count} suggestions",
    "alt.suggestions_singular": "{count} suggestion",
    "alt.view_details": "View scheme details",
    "elig.action_needed_count": "Action Needed ({count} Pending)",
    "elig.all_docs_verified": "All Documents Verified ✓",
    "elig.default_excl_reason": "Eligibility conditions were not satisfied.",
    "elig.dob_prefix": "Date of birth:",
    "elig.doc_invalid": "Invalid",
    "elig.doc_missing": "Missing",
    "elig.doc_pending": "Pending",
    "elig.doc_verified": "Verified",
    "elig.error_title": "Error",
    "elig.eval_failed": "Unable to complete eligibility check. Please try again.",
    "elig.just_now": "Just now",
    "elig.match_pct": "{score}% Match",
    "elig.missing_cat": "Social Category",
    "elig.missing_edu": "Education Details",
    "elig.missing_income": "Annual Income",
    "elig.missing_loc": "State / Location",
    "elig.profile_complete_badge": "Profile Complete ✓",
    "elig.reason_label": "Reason:",
    "elig.required_docs": "Required Documents",
    "elig.rule_match_score": "Rule Match Score",
    "elig.section_of": "Section {current} of {total}",
    "elig.submit_failed": "Failed to submit form answers.",
    "elig.upload_missing_docs": "Upload Missing Documents",
    "form.empty_section": "Nothing to fill in this section right now.",
    "form.file_notice": "Document upload will be available in a future update. You can continue without it for now.",
    "form.member_name": "Name",
    "form.relationship": "Relationship",
    "form.section_of_upper": "SECTION {current} OF {total}",
    "form.select_relationship": "Select relationship",
    "form.step_of_aria": "Step {current} of {total}",
    "gap.gaps_plural": "{count} potential gaps identified",
    "gap.gaps_singular": "{count} potential gap identified",
    "gap.required_prefix": "Required:",
    "marital.DIVORCED": "Divorced",
    "marital.MARRIED": "Married",
    "marital.SINGLE": "Single",
    "marital.WIDOWED": "Widowed",
    "profile.accommodation_short": "Accommodation",
    "profile.accommodation_type": "Accommodation Type",
    "profile.add_qual_btn": "Add Qualification",
    "profile.adding_qual": "Adding...",
    "profile.addr_line1": "Address Line 1 (House No. / Street)",
    "profile.addr_line2": "Address Line 2 (Landmark / Area)",
    "profile.address_location": "Address & Location",
    "profile.admission_quota": "Admission Category / Quota",
    "profile.admission_quota_short": "Admission Quota",
    "profile.annual_income_label": "Annual Family Income",
    "profile.bpl_holder_long": "BPL (Below Poverty Line) Card Holder",
    "profile.business_nature": "Business Nature",
    "profile.business_specifics": "Business & Enterprise Details",
    "profile.citizen_category_label": "Citizen Category",
    "profile.crops_short": "Crops",
    "profile.curr_city": "Current City / Town",
    "profile.curr_pincode_6": "Current PIN Code (6 digits)",
    "profile.current_course_tag": "Current",
    "profile.day_scholar": "Day Scholar",
    "profile.derived_age": "Derived Age:",
    "profile.disability_details": "Disability Details (Divyangjan)",
    "profile.disability_pct": "Disability Percentage (%)",
    "profile.disability_pct_short": "Disability Percentage",
    "profile.disability_type": "Disability Type",
    "profile.drip_sprinkler": "Drip / Sprinkler",
    "profile.edu_qualifications": "Education Qualifications",
    "profile.elig_form_answers": "Eligibility Form Answers",
    "profile.email_hint": "Linked with your sign-in account. Email cannot be changed here.",
    "profile.emp_sector_heading": "Employment Sector",
    "profile.err_highlighted_next": "Please correct the highlighted fields before proceeding.",
    "profile.err_highlighted_submit": "Please fix the highlighted validation errors before submitting.",
    "profile.err_load_msg": "We couldn't load your citizen record. Please try again.",
    "profile.err_load_title": "Unable to load profile",
    "profile.err_save_draft": "Could not save draft.",
    "profile.err_select_edu_level": "Please select an education level.",
    "profile.err_submit_profile": "Failed to submit profile. Please try again.",
    "profile.family_members_label": "Family Members",
    "profile.farmer_category": "Farmer Category",
    "profile.farmer_large": "Large (Above 4 Hectares)",
    "profile.farmer_marginal": "Marginal (Under 1 Hectare)",
    "profile.farmer_semi_med": "Semi-Medium (2 - 4 Hectares)",
    "profile.farmer_small": "Small (1 - 2 Hectares)",
    "profile.farmer_specifics": "Farmer Specifics",
    "profile.financial_household": "Financial & Household",
    "profile.general_occupation": "General Occupation / Designation",
    "profile.govt_hostel": "Government Hostel",
    "profile.hectares": "Hectares",
    "profile.income_hint": "Total gross family income from all sources in ₹",
    "profile.irrigated": "Well / Canal Irrigated",
    "profile.irrigation_short": "Irrigation",
    "profile.irrigation_type": "Irrigation Type",
    "profile.land_holding_short": "Land Holding",
    "profile.major_crops": "Major Crops Grown",
    "profile.mobile_10_digits": "Mobile Number (10 digits)",
    "profile.mobile_hint": "Used for scheme notifications & verification",
    "profile.mobile_short": "Mobile",
    "profile.msme_registered": "Udyam / MSME Registered",
    "profile.msme_short": "MSME Registered",
    "profile.no_edu_added": "No education records added.",
    "profile.no_edu_hint": "Add your 10th (SSC), 12th (HSC), Diploma, or Degree qualifications to match scholarship criteria.",
    "profile.no_edu_records_file": "No education records on file.",
    "profile.no_edu_yet": "No education records added yet.",
    "profile.notice_title": "Notice",
    "profile.perm_address_title": "A. Permanent Address (Domicile)",
    "profile.perm_state": "Permanent State",
    "profile.personal_identity": "Personal & Identity",
    "profile.pincode_6": "PIN Code (6 digits)",
    "profile.poverty_cat_short": "Poverty Category",
    "profile.primary_category": "Primary Citizen Category",
    "profile.primary_category_short": "Primary Category",
    "profile.private_hostel": "Private Hostel / PG",
    "profile.profile_types_heading": "Profile Types (Select all that apply to you)",
    "profile.profile_types_hint": "Selecting multiple roles unlocks cross-category schemes (e.g. Student + PWD, Farmer + Senior Citizen).",
    "profile.profile_types_label": "Profile Types",
    "profile.quota_cap": "CAP Round / Government Merit",
    "profile.quota_mgmt": "Management Quota",
    "profile.quota_sports": "Sports / Special Quota",
    "profile.rain_fed": "Rain-fed (Dryland)",
    "profile.rev_sec1": "1. Basic Information",
    "profile.rev_sec2": "2. Education Qualifications",
    "profile.rev_sec3": "3. Family & Income",
    "profile.rev_sec4": "4. Social & Special Status",
    "profile.rev_sec5": "5. Address & Location",
    "profile.rev_sec6": "6. Specifics",
    "profile.review_edit_answers": "Review & Edit Answers",
    "profile.same_as_permanent": "Same as permanent address",
    "profile.sector_govt": "State / Central Government",
    "profile.sector_label": "Sector",
    "profile.sector_private": "Organized Private Sector",
    "profile.sector_psu": "Public Sector Undertaking (PSU)",
    "profile.sector_unorg": "Unorganized / Contractual",
    "profile.select_accommodation": "Select Accommodation",
    "profile.select_category": "Select Category",
    "profile.select_disability_type": "Select Disability Type",
    "profile.select_emp_status": "Select Employment Status",
    "profile.select_gender": "Select Gender",
    "profile.select_income_source": "Select Income Source",
    "profile.select_irrigation": "Select Irrigation",
    "profile.select_marital": "Select Marital Status",
    "profile.select_quota": "Select Admission Quota",
    "profile.select_sector": "Select Sector",
    "profile.select_social_cat": "Select Social Category",
    "profile.social_cat_caste": "Social Category / Caste Group",
    "profile.social_special": "Social & Special Categories",
    "profile.specify_social_cat": "Specify Social Category",
    "profile.specify_social_placeholder": "Enter social category name",
    "profile.step1_desc": "Enter your legal identity and demographic details.",
    "profile.step1_heading": "Step 1 — Basic Information",
    "profile.step2_desc": "Canonical educational records (SSC, HSC, Diploma, Degree, etc.). Add multiple qualifications.",
    "profile.step2_heading": "Step 2 — Education History",
    "profile.step3_desc": "Financial criteria for scholarships and welfare entitlement.",
    "profile.step3_heading": "Step 3 — Family & Income",
    "profile.step4_desc": "Reservation, category, and disability benefits.",
    "profile.step4_heading": "Step 4 — Social & Special Categories",
    "profile.step5_desc": "Permanent domicile and current communication addresses.",
    "profile.step5_heading": "Step 5 — Address & Location",
    "profile.step6_desc": "Contextual details based on your selected profile roles (Student, Farmer, Business, etc.).",
    "profile.step6_heading": "Step 6 — Additional & Category Specifics",
    "profile.step7_desc": "Verify all information before final submission. Click “Edit” on any section to make changes.",
    "profile.step7_heading": "Step 7 — Review & Submit Profile",
    "profile.student_specifics": "Student Specifics",
    "profile.tax_payer_family": "Income Tax Payer in Family",
    "profile.udid_no": "UDID / Certificate No.",
    "profile.udid_short": "UDID Number",
    "profile.update_qual": "Update Qualification",
    "profile.updating_qual": "Updating...",
    "profile.village_town_city": "Village / Town / City",
    "profile.wizard_pct_completed": "{pct}% Completed",
    "profile.wizard_step_of": "Step {current} of {total}:",
    "profile.yes_udyam": "Yes (Udyam Registered)",
    "reg.age_prefix": "Age:",
    "reg.email_filled_hint": "Filled from the email address above.",
    "reg.email_login": "Email (login)",
    "reg.family_size": "Family size",
    "reg.income_source": "Income source",
    "reg.occupation": "Occupation",
    "reg.poverty_cat": "Poverty category",
    "reg.prefer_not_say": "Prefer not to say",
    "reg.tax_payer": "Income-tax payer",
    "reg.village_city": "Village / city",
    "reg.years_unit": "years",
    "rel.DAUGHTER": "Daughter",
    "rel.FATHER": "Father",
    "rel.MOTHER": "Mother",
    "rel.OTHER": "Other",
    "rel.SELF": "Self",
    "rel.SON": "Son",
    "rel.SPOUSE": "Spouse",
    "results.view_scheme": "View scheme",
    "rule_eval.and_hint": "All of these conditions must be satisfied.",
    "rule_eval.or_hint": "At least one of these conditions must be satisfied.",
    "sim.age_label": "Age (Years)",
    "sim.bpl_no": "No (Not a BPL Card Holder)",
    "sim.bpl_yes": "Yes (BPL Card Holder)",
    "sim.changed_conditions": "Changed Conditions:",
    "sim.citizen_type_label": "Citizen Type / Primary Role",
    "sim.err_citizen_required": "Citizen profile ID is required to simulate eligibility.",
    "sim.err_empty_payload": "Please specify at least one hypothetical profile attribute to simulate.",
    "sim.err_failed": "Simulation request failed. Please check your inputs and try again.",
    "sim.ineligible": "Ineligible",
    "sim.keep_current": "Keep current profile value",
    "sim.land_holding_label": "Land holding size (hectares)",
    "sim.non_tax_payer": "No (Non-tax payer)",
    "sim.schemes_evaluated_count": "{count} schemes evaluated",
    "sim.score_decreased": "Score Decreased",
    "sim.tax_payer_yes": "Yes (Tax payer)",
    "sim.unchanged": "Unchanged",
    "why_excluded.empty_title": "No exclusion details available",
    "why_excluded.error_msg": "We couldn't load the backend eligibility explanation for this scheme.",
    "why_excluded.error_title": "Unable to load exclusion details",
    "why_excluded.kicker": "V1 ELIGIBILITY EXPLANATION",
    "why_excluded.loading": "Loading eligibility explanation...",
    "why_excluded.missing_info_msg": "A citizen ID and scheme ID are required to explain an exclusion.",
    "why_excluded.missing_info_title": "Missing result information",
    "why_excluded.no_rule_details_msg": "The backend returned no evaluation details for this assessment.",
    "why_excluded.no_rule_details_title": "No rule details available",
    "why_excluded.not_eligible_banner": "You are not currently eligible because this eligibility condition was not satisfied.",
    "why_excluded.not_found_msg": "This scheme is not present in the citizen’s ineligible recommendation list.",
    "why_excluded.not_found_title": "Scheme not found in results",
    "help.annual_income_title": "Annual Income",
    "help.explore_all_schemes": "Explore All Schemes",
    "results.retry_evaluation": "Retry Evaluation",
    "help.disqualified_badge": "Disqualified",
    "help.docs_eligible_note_post": "indicates that your profile qualifies. You may still need to gather or verify mandatory documents before final submission.",
    "help.docs_eligible_note_pre": "A scheme marked",
    "help.docs_facts_body": "Criteria such as income, age, land ownership, and state residence that determine whether you qualify under the published scheme rules.",
    "help.docs_facts_label": "Eligibility Facts:",
    "help.docs_intro": "In VidyaSetu, eligibility facts and document readiness are strictly separate:",
    "help.docs_readiness_body": "Uploading the required physical proofs (e.g. Aadhaar card, 7/12 Land Record, Income Certificate) at the Document Center to ensure you are ready when applying.",
    "help.docs_readiness_label": "Document Readiness:",
    "help.explore_age_desc": "Ensure your age satisfies the minimum and maximum eligibility limits.",
    "help.explore_cat_desc": "Browse by sector: Agriculture, Education, Health, Social Welfare, and Housing.",
    "help.explore_income_desc": "Match schemes where your annual family income falls within the threshold.",
    "help.explore_persona_desc": "Filter schemes tailored for Farmers, Students, Women, Seniors, and more.",
    "help.explore_search_desc": "Search scheme names, descriptions, and official program codes.",
    "help.explore_state_desc": "Find schemes specific to your state as well as nationwide Central schemes.",
    "help.insufficient_heading": "INSUFFICIENT INFORMATION",
    "help.qualified_badge": "Qualified",
    "profile.cgpa_scale": "Max Scale (Base)",
    "profile.cgpa_score": "CGPA / SGPA Score",
    "profile.currently_pursuing": "Currently Pursuing this Qualification",
    "profile.edu_level_label": "Education Level",
    "profile.eval_cgpa": "CGPA / SGPA (Grading Scale)",
    "profile.eval_percentage": "Percentage (%) / Marks",
    "profile.eval_type_label": "Academic Performance Evaluation Type",
    "profile.expected_grad_year": "Expected Year of Graduation",
    "profile.passing_year": "Passing Year",
    "profile.percentage_score": "Percentage Score (%)",
    "profile.result_status": "Result Status",
    "results.complete_questionnaire": "Complete Profile Questionnaire",
    "results.eligible_meets_req": "Your information meets the stored eligibility requirements.",
    "results.empty_msg": "The backend returned no eligibility results for this citizen.",
    "results.empty_title": "No evaluated schemes currently match...",
    "results.err_load_msg": "The backend recommendation service could not be loaded. Please try again.",
    "results.err_load_title": "Unable to load your eligibility results.",
    "results.err_missing_citizen_msg": "We need a citizen profile ID to load eligibility results.",
    "results.err_missing_citizen_title": "Missing citizen ID",
    "results.err_not_found_msg": "No citizen profile exists for this evaluation result.",
    "results.err_not_found_title": "Citizen not found",
    "results.eval_paused": "Evaluation Paused: Missing Information",
    "results.eval_paused_desc": "The eligibility engine requires the following mandatory profile fields to accurately determine scheme qualifications.",
    "results.incomplete_default_msg": "Your citizen profile is incomplete. Please complete all required profile fields before running eligibility evaluation.",
    "results.missing_required_fields": "Missing Required Fields:",
    "results.no_ineligible_title": "All evaluated schemes match your current information.",
    "results.no_info_needed_msg": "Your profile has sufficient information to evaluate all available schemes.",
    "results.no_info_needed_title": "No information needed for other schemes",
    "results.profile_incomplete_title": "Profile Incomplete",
    "results.stale_ineligible_msg": "Your previous evaluation found that you did not meet the stored eligibility requirements. Because the scheme rules have changed, this result may no longer be accurate.",
    "results.system_notice_body": "Evaluation could not be completed due to a rule configuration or diagnostic issue. This is a technical system notice and does not indicate you are disqualified.",
    "results.reason_meets_all": "You meet the stored eligibility conditions for this scheme.",
    "results.reason_missing_info": "More profile information is needed to determine eligibility.",
    "results.reason_not_met": "One or more stored eligibility conditions were not met.",
    "results.reason_rule_config": "The eligibility result could not be completed because of a scheme rule configuration issue.",
    "results.system_notice_title": "System Evaluation Notice:",
    "results.view_profile_details": "View Profile Details",
    "docs.ocr_intro": "Upload your Aadhaar, 10th/12th marksheets, or Income/Caste certificates—even before creating a profile. OCR extracts and merges your highest-confidence details so your profile form fills automatically.",
    "docs.ocr_status_label": "Text Extraction (OCR):",
    "docs.ocr_completed": "OCR COMPLETED",
    "docs.ocr_processing": "PROCESSING...",
    "docs.ocr_failed": "OCR FAILED",
    "docs.ocr_not_extracted": "NOT EXTRACTED",
    "docs.view": "View",
    "docs.opening": "Opening...",
    "docs.download": "Download",
    "docs.downloading": "Downloading...",
    "docs.view_extracted_text": "View Extracted Text",
    "docs.loading_text": "Loading Text...",
    "docs.extract_text": "Extract Text",
    "docs.extracting": "Extracting...",
    "docs.retry_extraction": "Retry Text Extraction",
    "docs.collected_summary_title": "Collected Profile Summary ({count} docs scanned)",
    "docs.collected_summary_sub": "Merged automatically using highest confidence across your uploaded documents.",
    "docs.clear_draft": "Clear Draft",
    "docs.continue_profile_autofill": "Continue to Profile with Auto-Filled Data",
    "docs.profile_vault_hint_pre": "Once you save your profile on",
    "docs.profile_vault_hint_post": "your permanent document vault and scheme-specific document requirements will appear here.",
    "docs.ocr_table_title": "Upload & Verify Documents (Multi-Document OCR)",
    "docs.ocr_table_subtitle": "Upload your documents row by row. You can preview any file, edit extracted values, and continue to your pre-filled profile.",
    "docs.ocr_col_document": "Document",
    "docs.ocr_col_status": "File / Status",
    "docs.ocr_col_confidence": "Confidence",
    "docs.ocr_col_extracted": "Extracted Details",
    "docs.ocr_col_actions": "Actions",
    "docs.ocr_row_aadhaar": "Aadhaar Card",
    "docs.ocr_hint_aadhaar": "Name, DOB, Gender, Address",
    "docs.ocr_row_m10": "10th Marksheet",
    "docs.ocr_hint_m10": "Board, Passing Year, % / Marks",
    "docs.ocr_row_m12": "12th Marksheet",
    "docs.ocr_hint_m12": "Stream, Board, % / Marks",
    "docs.ocr_row_income": "Income Certificate",
    "docs.ocr_hint_income": "Annual Family Income",
    "docs.ocr_row_caste": "Caste / NCL Certificate",
    "docs.ocr_hint_caste": "Social Category (SEBC/OBC/SC/ST)",
    "docs.ocr_row_pan": "PAN / Voter ID",
    "docs.ocr_hint_pan": "Identity, Name, DOB",
    "docs.ocr_extracting_short": "Extracting OCR...",
    "docs.ocr_saved_vault": "Saved in DB vault",
    "docs.ocr_upload_to_extract": "Upload file to extract",
    "docs.ocr_processing_short": "Processing...",
    "docs.ocr_btn_upload": "Upload",
    "docs.ocr_btn_replace": "Replace",
    "docs.ocr_btn_preview": "Preview",
    "docs.ocr_btn_edit": "Edit",
    "docs.ocr_btn_save": "Save",
    "docs.ocr_score_label": "Score:",
    "chat.ask_ai": "Ask VidyaSetu AI",
    "chat.title": "VidyaSetu AI Assistant",
    "chat.subtitle": "Grounded in verified scheme rules & your profile",
    "chat.expand": "Expand",
    "chat.collapse": "Collapse",
    "chat.placeholder": "Ask in English, Hindi, or Marathi...",
    "chat.placeholder_file": "Ask about this file...",
    "chat.placeholder_listening": "Listening... speak now",
    "chat.send": "Send",
    "state.Andhra Pradesh": "Andhra Pradesh",
    "state.Arunachal Pradesh": "Arunachal Pradesh",
    "state.Assam": "Assam",
    "state.Bihar": "Bihar",
    "state.Chhattisgarh": "Chhattisgarh",
    "state.Goa": "Goa",
    "state.Gujarat": "Gujarat",
    "state.Haryana": "Haryana",
    "state.Himachal Pradesh": "Himachal Pradesh",
    "state.Jharkhand": "Jharkhand",
    "state.Karnataka": "Karnataka",
    "state.Kerala": "Kerala",
    "state.Madhya Pradesh": "Madhya Pradesh",
    "state.Maharashtra": "Maharashtra",
    "state.Manipur": "Manipur",
    "state.Meghalaya": "Meghalaya",
    "state.Mizoram": "Mizoram",
    "state.Nagaland": "Nagaland",
    "state.Odisha": "Odisha",
    "state.Punjab": "Punjab",
    "state.Rajasthan": "Rajasthan",
    "state.Sikkim": "Sikkim",
    "state.Tamil Nadu": "Tamil Nadu",
    "state.Telangana": "Telangana",
    "state.Tripura": "Tripura",
    "state.Uttar Pradesh": "Uttar Pradesh",
    "state.Uttarakhand": "Uttarakhand",
    "state.West Bengal": "West Bengal",
    "state.Andaman and Nicobar Islands": "Andaman and Nicobar Islands",
    "state.Chandigarh": "Chandigarh",
    "state.Dadra and Nagar Haveli and Daman and Diu": "Dadra and Nagar Haveli and Daman and Diu",
    "state.Delhi": "Delhi",
    "state.Jammu and Kashmir": "Jammu and Kashmir",
    "state.Ladakh": "Ladakh",
    "state.Lakshadweep": "Lakshadweep",
    "state.Puducherry": "Puducherry",
}

def extract_scheme_translatable_fields(scheme: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract ONLY allowlisted public descriptive fields from a serialized scheme.

    Explicitly excludes: scheme_id, status, target_persona, scheme_category,
    URLs, dates, parameter_name, operator, required_value, and internal metadata.
    """
    extracted: Dict[str, Any] = {}

    for field in ("scheme_name", "department_name", "description", "benefit_description"):
        val = scheme.get(field)
        if isinstance(val, str) and val.strip():
            extracted[field] = val

    rule_groups: List[Dict[str, Any]] = []
    for group in scheme.get("rule_groups") or []:
        if not isinstance(group, dict):
            continue
        group_entry: Dict[str, Any] = {
            "group_id": str(group.get("group_id", "")),
        }
        group_name = group.get("group_name")
        if isinstance(group_name, str) and group_name.strip():
            group_entry["group_name"] = group_name

        rules_out: List[Dict[str, Any]] = []
        for rule in group.get("rules") or []:
            if not isinstance(rule, dict):
                continue
            rule_entry: Dict[str, Any] = {
                "rule_id": str(rule.get("rule_id", "")),
            }
            for rfield in ("rule_description", "remedy_template"):
                rval = rule.get(rfield)
                if isinstance(rval, str) and rval.strip():
                    rule_entry[rfield] = rval
            if len(rule_entry) > 1:
                rules_out.append(rule_entry)

        if rules_out:
            group_entry["rules"] = rules_out
        if len(group_entry) > 1:
            rule_groups.append(group_entry)

    if rule_groups:
        extracted["rule_groups"] = rule_groups

    docs_out: List[Dict[str, Any]] = []
    for doc in scheme.get("documents") or []:
        if not isinstance(doc, dict):
            continue
        desc = doc.get("description")
        if isinstance(desc, str) and desc.strip():
            docs_out.append({
                "document_id": str(doc.get("document_id", "")),
                "description": desc,
            })
    if docs_out:
        extracted["documents"] = docs_out

    return extracted


def extract_form_translatable_fields(form_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract ONLY allowlisted public label/question/option fields from a form.

    Explicitly excludes: form_code, question_code, option_code, profile_field,
    fact_code, data_type, question_type, conditions, and any citizen answers.
    """
    extracted: Dict[str, Any] = {
        "form_code": str(form_data.get("form_code", "")),
        "version": form_data.get("version"),
    }

    for field in ("form_name", "description"):
        val = form_data.get(field)
        if isinstance(val, str) and val.strip():
            extracted[field] = val

    sections_out: List[Dict[str, Any]] = []
    for sec in form_data.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        sec_entry: Dict[str, Any] = {
            "section_id": str(sec.get("section_id", "")),
        }
        for sfield in ("section_name", "description"):
            sval = sec.get(sfield)
            if isinstance(sval, str) and sval.strip():
                sec_entry[sfield] = sval

        questions_out: List[Dict[str, Any]] = []
        for q in sec.get("questions") or []:
            if not isinstance(q, dict):
                continue
            q_entry: Dict[str, Any] = {
                "question_id": str(q.get("question_id", "")),
            }
            for qfield in ("question_text", "help_text", "placeholder"):
                qval = q.get(qfield)
                if isinstance(qval, str) and qval.strip():
                    q_entry[qfield] = qval

            opts_out: List[Dict[str, Any]] = []
            for opt in q.get("options") or []:
                if not isinstance(opt, dict):
                    continue
                olabel = opt.get("option_label")
                if isinstance(olabel, str) and olabel.strip():
                    opts_out.append({
                        "option_id": str(opt.get("option_id", "")),
                        "option_label": olabel,
                    })
            if opts_out:
                q_entry["options"] = opts_out
            if len(q_entry) > 1:
                questions_out.append(q_entry)

        if questions_out:
            sec_entry["questions"] = questions_out
        if len(sec_entry) > 1:
            sections_out.append(sec_entry)

    if sections_out:
        extracted["sections"] = sections_out

    return extracted


def collect_strings_from_scheme_extract(
    scheme_extract: Dict[str, Any], out: List[str]
) -> None:
    """Collect unique text values from an extracted scheme payload into `out`."""
    for field in ("scheme_name", "department_name", "description", "benefit_description"):
        val = scheme_extract.get(field)
        if isinstance(val, str):
            out.append(val)
    for grp in scheme_extract.get("rule_groups") or []:
        if isinstance(grp.get("group_name"), str):
            out.append(grp["group_name"])
        for rule in grp.get("rules") or []:
            for rf in ("rule_description", "remedy_template"):
                if isinstance(rule.get(rf), str):
                    out.append(rule[rf])
    for doc in scheme_extract.get("documents") or []:
        if isinstance(doc.get("description"), str):
            out.append(doc["description"])


def apply_translations_to_scheme_extract(
    scheme_extract: Dict[str, Any], lookup: Dict[str, str]
) -> Dict[str, Any]:
    """Return a copy of `scheme_extract` with strings replaced from `lookup`."""
    res: Dict[str, Any] = {}
    for field in ("scheme_name", "department_name", "description", "benefit_description"):
        if field in scheme_extract:
            res[field] = lookup.get(scheme_extract[field], scheme_extract[field])

    if "rule_groups" in scheme_extract:
        groups_out: List[Dict[str, Any]] = []
        for grp in scheme_extract["rule_groups"]:
            g_out: Dict[str, Any] = {"group_id": grp["group_id"]}
            if "group_name" in grp:
                g_out["group_name"] = lookup.get(grp["group_name"], grp["group_name"])
            if "rules" in grp:
                r_list: List[Dict[str, Any]] = []
                for rule in grp["rules"]:
                    r_out: Dict[str, Any] = {"rule_id": rule["rule_id"]}
                    for rf in ("rule_description", "remedy_template"):
                        if rf in rule:
                            r_out[rf] = lookup.get(rule[rf], rule[rf])
                    r_list.append(r_out)
                g_out["rules"] = r_list
            groups_out.append(g_out)
        res["rule_groups"] = groups_out

    if "documents" in scheme_extract:
        res["documents"] = [
            {
                "document_id": doc["document_id"],
                "description": lookup.get(doc["description"], doc["description"]),
            }
            for doc in scheme_extract["documents"]
        ]

    return res


def collect_strings_from_form_extract(
    form_extract: Dict[str, Any], out: List[str]
) -> None:
    """Collect unique text values from an extracted form payload into `out`."""
    for field in ("form_name", "description"):
        val = form_extract.get(field)
        if isinstance(val, str):
            out.append(val)
    for sec in form_extract.get("sections") or []:
        for sf in ("section_name", "description"):
            if isinstance(sec.get(sf), str):
                out.append(sec[sf])
        for q in sec.get("questions") or []:
            for qf in ("question_text", "help_text", "placeholder"):
                if isinstance(q.get(qf), str):
                    out.append(q[qf])
            for opt in q.get("options") or []:
                if isinstance(opt.get("option_label"), str):
                    out.append(opt["option_label"])


def apply_translations_to_form_extract(
    form_extract: Dict[str, Any], lookup: Dict[str, str]
) -> Dict[str, Any]:
    """Return a copy of `form_extract` with strings replaced from `lookup`."""
    res: Dict[str, Any] = {
        "form_code": form_extract.get("form_code", ""),
        "version": form_extract.get("version"),
    }
    for field in ("form_name", "description"):
        if field in form_extract:
            res[field] = lookup.get(form_extract[field], form_extract[field])

    if "sections" in form_extract:
        sections_out: List[Dict[str, Any]] = []
        for sec in form_extract["sections"]:
            s_out: Dict[str, Any] = {"section_id": sec["section_id"]}
            for sf in ("section_name", "description"):
                if sf in sec:
                    s_out[sf] = lookup.get(sec[sf], sec[sf])
            if "questions" in sec:
                q_list: List[Dict[str, Any]] = []
                for q in sec["questions"]:
                    q_out: Dict[str, Any] = {"question_id": q["question_id"]}
                    for qf in ("question_text", "help_text", "placeholder"):
                        if qf in q:
                            q_out[qf] = lookup.get(q[qf], q[qf])
                    if "options" in q:
                        q_out["options"] = [
                            {
                                "option_id": opt["option_id"],
                                "option_label": lookup.get(
                                    opt["option_label"], opt["option_label"]
                                ),
                            }
                            for opt in q["options"]
                        ]
                    q_list.append(q_out)
                s_out["questions"] = q_list
            sections_out.append(s_out)
        res["sections"] = sections_out

    return res
