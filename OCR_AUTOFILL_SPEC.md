# OCR Document Auto-Fill Specification

> **Design specification with implemented portions.** This document began as
> a proposal; citizen document upload/OCR and profile OCR preview now exist in
> the application. Treat API details here as design history and verify current
> behavior in `backend/app/api/v1/documents.py`, its services, and
> `frontend/src/components/profile/DocumentAutofillPanel.jsx` before relying on
> a contract.

This document defines the end-to-end architecture, API contract, structured extraction schemas, marksheet calculation rules, and edge-case handling for **stateless OCR document auto-fill** on the Profile Wizard (`/profile`).

---

## 1. Problem Statement
Currently, `/documents` requires an existing `citizen_id` before a user can upload documents. For new users on `/profile` (Step 1), they should be able to upload an ID or academic document **before** saving their profile, extract structured fields, review/edit them, and auto-fill the form.

---

## 2. End-to-End Flow

```text
[User on /profile Step 1]
   │  Clicks "Auto-fill from Document (OCR)"
   │  Selects file (PDF / JPG / PNG / WebP, max 10 MB) + optional doc_type
   ▼
[POST /api/v1/documents/ocr-preview]  (Stateless — no citizen_id required)
   │
   ├─► 1. File validation (MIME type, size <= 10 MB, page count <= 5)
   ├─► 2. Text Extraction:
   │       • Digital PDF  -> pdfplumber / pypdf (fast native text)
   │       • Scanned PDF  -> pdf2image + image preprocessing -> OCR
   │       • Image        -> deskew/denoise/contrast -> OCR
   ├─► 3. Document Classification (if doc_type == "auto")
   ├─► 4. Hybrid Structured Extraction:
   │       • Regex/Rules  -> Aadhaar, PAN, DOB, Pincode, Gender, Voter ID
   │       • LLM JSON     -> Name splitting, Address, College ID, Marksheet tables
   ├─► 5. Marksheet Math & Cross-Validation
   └─► 6. Cleanup temp file in `finally` block (no PII persisted)
   │
   ▼
[Frontend Preview & Confirm Modal]
   │  Displays extracted fields + confidence/warnings (editable)
   │  User clicks "Apply to Profile"
   ▼
[Profile Wizard State Updated]
   └─► Populates Step 1 (Basic Info) + Location + Education + Income/Category
```

---

## 3. Backend API Contract

### Endpoint
`POST /api/v1/documents/ocr-preview`

- **Auth:** Optional or authenticated user (does **not** require `citizen_id`).
- **Content-Type:** `multipart/form-data`
- **Form Fields:**
  - `file`: UploadFile (`.pdf`, `.jpg`, `.jpeg`, `.png`, `.webp`, max 10 MB)
  - `doc_type` *(optional, default `"auto"`)*: `"auto" | "aadhaar" | "pan" | "voter_id" | "college_id" | "marksheet" | "income_certificate" | "caste_certificate"`

### Response Schema (`200 OK`)
```json
{
  "detected_doc_type": "marksheet",
  "confidence": 0.92,
  "warnings": [
    "Printed total (440) differs from sum of subject marks (435)."
  ],
  "profile_fields": {
    "first_name": "Hemant",
    "middle_name": "Shivaji",
    "last_name": "Lakhane",
    "dob": "2006-04-05",
    "gender": "Male",
    "mobile": null,
    "address": "123 MG Road, Pune",
    "district": "Pune",
    "state": "Maharashtra",
    "pincode": "411001",
    "education_level": "12th",
    "institution_name": "ABC Junior College",
    "annual_income": null,
    "social_category": null
  },
  "marksheet_data": {
    "board": "Maharashtra State Board",
    "passing_year": 2024,
    "subjects": [
      { "name": "English", "marks_obtained": 85, "max_marks": 100, "grade": "A" },
      { "name": "Mathematics", "marks_obtained": 92, "max_marks": 100, "grade": "A+" }
    ],
    "computed_total_marks": 435,
    "printed_total_marks": 440,
    "max_marks": 500,
    "percentage": 87.0,
    "cgpa": null,
    "marks_verified": false
  }
}
```

---

## 4. Document-Specific Field Mapping

| Document Type | Key Fields to Extract |
| :--- | :--- |
| **Aadhaar** | `first_name`, `middle_name`, `last_name`, `dob` (`YYYY-MM-DD`), `gender`, `address`, `district`, `state`, `pincode` |
| **PAN** | `first_name`, `middle_name`, `last_name`, `dob` (`YYYY-MM-DD`), `pan_number` (regex: `[A-Z]{5}[0-9]{4}[A-Z]`) |
| **Voter ID** | `first_name`, `last_name`, `dob` or `age`, `gender`, `address`, `state`, `district` |
| **College ID** | `first_name`, `last_name`, `institution_name`, `course`, `education_level` |
| **10th / 12th Marksheet** | `first_name`, `last_name`, `dob`, `board`, `passing_year`, `subjects[]`, `total_marks`, `max_marks`, `percentage`, `cgpa` |
| **Income / Caste Cert.** | `first_name`, `last_name`, `annual_income`, `social_category`, `state`, `district` |

---

## 5. Marksheet Calculation & Validation Rules

1. **Subject-Level Extraction:**
   - Extract each subject row as `{ name, marks_obtained, max_marks, grade }`.
2. **Total & Percentage Verification:**
   - Compute `computed_total = sum(s.marks_obtained for s in subjects)`.
   - Compute `computed_max = sum(s.max_marks for s in subjects)`.
   - If `printed_total_marks` is present:
     - Compare `computed_total` vs `printed_total_marks`.
     - If they match → `marks_verified = true`.
     - If they differ (e.g., "Best of 5" rule vs. all 6 subjects, or OCR misread) → `marks_verified = false` and add a warning so the user can choose which total to use.
   - If `printed_total_marks` is missing → use `computed_total` and calculate `percentage = round((computed_total / computed_max) * 100, 2)`.
3. **CGPA Handling:**
   - If only `cgpa` is present (e.g., CBSE 10-point scale), store `cgpa` and optionally compute `percentage = round(cgpa * 9.5, 2)` with a note.

---

## 6. Edge Cases & Error Handling

- **Blurry / Low-Res / Skewed Photos:**
  - Apply OpenCV/PIL preprocessing (auto-orient via EXIF, deskew, grayscale, adaptive threshold).
  - If extracted text has `< 20` alphanumeric characters, return `422 Unprocessable Entity` with: `"Could not read text clearly. Please upload a clearer photo or PDF."`
- **Multi-word Indian Names:**
  - Use LLM structured extraction to split full names into `first_name`, `middle_name`, `last_name`, and always let the user edit them in the preview modal.
- **Privacy & Statelessness:**
  - Never save the uploaded file or extracted PII to disk/DB during `ocr-preview`. Always delete temp files in a `finally` block.
- **File Limits:**
  - Reject files `> 10 MB` (`413 Payload Too Large`) and unsupported extensions (`415 Unsupported Media Type`).
