const SCHEME_ART = [
  { terms: ["kisan", "agriculture", "pm-kisan", "pm kisan"], file: "01_agriculture_pm_kisan_samman_nidhi.png" },
  { terms: ["awas", "housing", "pmay"], file: "02_housing_pm_awas_yojana_gramin_pmayg.png" },
  { terms: ["nsp", "post matric scholarship sc"], file: "03_education_nsp_post_matric_scholarship_sc.png" },
  { terms: ["old age pension", "ignoaps", "indira gandhi"], file: "04_pension_indira_gandhi_old_age_pension_ignoaps.png" },
  { terms: ["ujjwala", "pmuy"], file: "05_energy_pm_ujjwala_yojana_pmuy.png" },
  { terms: ["svanidhi", "street vendor"], file: "06_employment_pm_svanidhi.png" },
  { terms: ["ayushman", "pmjay", "healthcare"], file: "07_healthcare_ayushman_bharat_pmjay.png" },
  { terms: ["obc maharashtra", "post matric scholarship obc"], file: "08_education_post_matric_scholarship_obc_maharashtra.png" },
  { terms: ["tuition", "exam fee reimbursement"], file: "09_education_tuition_exam_fee_reimbursement_obc_girls_maharashtra.png" },
  { terms: ["rajarshi shahu", "ebc", "ews"], file: "10_education_rajarshi_shahu_maharaj_ebc_ews_maharashtra.png" },
  { terms: ["top class education sc"], file: "11_education_top_class_education_sc.png" },
  { terms: ["top class education st"], file: "12_education_top_class_education_st.png" },
  { terms: ["scholarship", "education", "student"], file: "13_education_scholarships_general_banner.png" },
];

const CATEGORY_ART = {
  agriculture: "agriculture_farmer_sickle_harvest.png",
  education: "education_stack_of_books_graduation_cap.png",
  healthcare: "civic_finance_housing_icons_banner.png",
  housing: "civic_finance_housing_icons_banner.png",
  pension: "senior_citizens_active_group_walking.png",
  energy: "environment_eco_leaf_emblem_logo.png",
  employment: "business_professional_women_lineup.png",
  disability: "disabilities_diverse_people_lineup.png",
};

export function getSchemeArtwork(scheme) {
  const name = `${scheme?.scheme_name || ""} ${scheme?.canonical_scheme_name || ""} ${scheme?.scheme_category || ""}`.toLowerCase();
  const match = SCHEME_ART.find(({ terms }) => terms.some((term) => name.includes(term)));
  if (match) return `/assets/schemes/${match.file}`;
  const category = String(scheme?.scheme_category || "").toLowerCase();
  const fallback = Object.entries(CATEGORY_ART).find(([key]) => category.includes(key));
  return fallback ? `/assets/illustrations/${fallback[1]}` : "/assets/illustrations/civic_finance_housing_icons_banner.png";
}

export function getIllustration(name) {
  return `/assets/illustrations/${name}`;
}
