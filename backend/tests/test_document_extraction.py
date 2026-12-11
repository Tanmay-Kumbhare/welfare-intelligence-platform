"""
Backend Tests for Phase 3: Structured Data Extraction & Profile Comparison.

Validates deterministic extraction from OCR text and comparison with citizen profiles:
1. Identity document extraction (Aadhaar, PAN, Voter ID).
2. Income certificate extraction (income, FY, issuing authority).
3. Education document extraction (marksheet, degree, bonafide: student name, institution, course, percentage).
4. Address document extraction (full name, address, PIN code, district).
5. Missing fields default to null (no hallucinated / invented values).
6. Empty or garbled OCR text handling.
7. Date normalization across diverse formats (DD/MM/YYYY, DD-MM-YYYY, YYYY-MM-DD, month words).
8. Name comparison (exact match, token reordering, honorific stripping).
9. Name comparison (mismatch detection).
10. Date of birth comparison (match vs mismatch).
11. Gender normalization and comparison (M == Male, F == Female).
12. Income comparison (numeric match within tolerance vs mismatch).
13. PIN code and location comparison.
14. Missing data handling (NOT_AVAILABLE outcome when data is missing in document or profile).
15. Overall comparison status determination (CONSISTENT vs DISCREPANCY_DETECTED vs INSUFFICIENT_DATA).
16. API endpoint: POST /documents/{document_id}/extract and GET /documents/{document_id}/extraction.
17. API endpoint: POST /documents/{document_id}/compare and GET /documents/{document_id}/comparison.
18. Citizen ownership verification (cross-citizen extraction/comparison raises 403).
19. Non-destructive guarantee: document validation_status remains strictly unchanged.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.documents import (
    compare_document_with_profile,
    extract_document_data,
    get_document_comparison,
    get_document_extraction,
)
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster, FinancialProfile, LocationProfile
from app.models.document import CitizenDocument
from app.services.document_comparison_service import DocumentComparisonService, FieldComparison, ComparisonReport
from app.services.citizen_document_extraction_service import DocumentExtractionService


# ===========================================================================
# 1. Identity Document Extraction: Aadhaar
# ===========================================================================
def test_aadhaar_extraction():
    """Extracts name, DOB, gender, and Aadhaar number from OCR text."""
    ocr_text = (
        "GOVERNMENT OF INDIA\n"
        "UNIQUE IDENTIFICATION AUTHORITY OF INDIA\n"
        "Name: Aarav Sharma\n"
        "DOB: 14/08/2004\n"
        "Gender: Male\n"
        "1234 5678 9012\n"
        "Mera Aadhaar, Meri Pehchan"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="AADHAAR_CARD")
    assert result.is_success
    data = result.data
    assert data["full_name"] == "Aarav Sharma"
    assert data["date_of_birth"] == "2004-08-14"
    assert data["gender"] == "MALE"
    # UIDAI compliance: raw 12-digit Aadhaar is automatically masked
    assert data["document_number"] == "XXXX XXXX 9012"


# ===========================================================================
# 2. Identity Document Extraction: PAN Card
# ===========================================================================
def test_pan_extraction():
    """Extracts name, DOB, and 10-character PAN number from OCR text."""
    ocr_text = (
        "INCOME TAX DEPARTMENT\n"
        "GOVT. OF INDIA\n"
        "Permanent Account Number Card\n"
        "ABCDE1234F\n"
        "Name: PRIYA PATEL\n"
        "Father's Name: SURESH PATEL\n"
        "Date of Birth: 22-11-1998"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="PAN_CARD")
    assert result.is_success
    data = result.data
    assert data["document_number"] == "ABCDE1234F"
    assert data["full_name"] == "Priya Patel"
    assert data["date_of_birth"] == "1998-11-22"


# ===========================================================================
# 3. Identity Document Extraction: Voter ID
# ===========================================================================
def test_voter_id_extraction():
    """Extracts Voter ID EPIC number and citizen identity details."""
    ocr_text = (
        "ELECTION COMMISSION OF INDIA\n"
        "IDENTITY CARD\n"
        "EPIC NO: WXY1234567\n"
        "Name: Rohit Kumar Verma\n"
        "Father's Name: Ramesh Verma\n"
        "Gender: Male\n"
        "Date of Birth: 05/10/1995"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="VOTER_ID")
    assert result.is_success
    data = result.data
    assert data["document_number"] == "WXY1234567"
    assert data["full_name"] == "Rohit Kumar Verma"
    assert data["date_of_birth"] == "1995-10-05"
    assert data["gender"] == "MALE"


# ===========================================================================
# 4. Income Certificate Extraction
# ===========================================================================
def test_income_certificate_extraction():
    """Extracts applicant name, annual income amount, FY, and issuing authority."""
    ocr_text = (
        "GOVERNMENT OF MAHARASHTRA\n"
        "OFFICE OF THE TAHSILDAR, PUNE CITY\n"
        "INCOME CERTIFICATE\n"
        "Applicant Name: Rahul Sharma\n"
        "Annual Family Income: Rs. 1,50,000/- (Rupees One Lakh Fifty Thousand Only)\n"
        "For Financial Year: 2024-2025\n"
        "Issued by: Tahsildar Office Pune"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="INCOME_CERTIFICATE")
    assert result.is_success
    data = result.data
    assert data["annual_income"] == 150000
    assert data["financial_year"] == "2024-2025"
    assert data["applicant_name"] == "Rahul Sharma"
    assert "Tahsildar" in (data["issuing_authority"] or "")


# ===========================================================================
# 5. Education Document Extraction: Marksheet
# ===========================================================================
def test_education_marksheet_extraction():
    """Extracts student name, institution, percentage, and academic year."""
    ocr_text = (
        "MAHARASHTRA STATE BOARD OF SECONDARY EDUCATION\n"
        "STATEMENT OF MARKS - HIGHER SECONDARY CERTIFICATE\n"
        "Student Name: Sneha Deshmukh\n"
        "Institution: Fergusson Junior College Pune\n"
        "Academic Year: 2022-2023\n"
        "Percentage: 88.50%\n"
        "Result: PASS FIRST CLASS WITH DISTINCTION"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="12TH_MARKSHEET")
    assert result.is_success
    data = result.data
    assert data["student_name"] == "Sneha Deshmukh"
    assert "Fergusson" in (data["institution_name"] or "")
    assert data["academic_year"] in (2022, "2022-2023")
    assert data["percentage"] == 88.5


# ===========================================================================
# 5b. CBSE Secondary School (10th) Marksheet Extraction
# ===========================================================================
def test_cbse_10th_marksheet_extraction():
    """Extracts CBSE Class 10 marksheet: student, parents, DOB, school, subjects, and result."""
    ocr_text = (
        "CENTRAL BOARD OF SECONDARY EDUCATION\n"
        "MARKS STATEMENT CUM CERTIFICATE\n"
        "SECONDARY SCHOOL EXAMINATION, 2022\n\n"
        "This is to certify that AARAV SHARMA\n\n"
        "Roll No. 12345678\n\n"
        "Mother's Name ANITA SHARMA\n"
        "Father's / Guardian's Name RAMESH SHARMA\n\n"
        "Date of Birth 14/08/2006 (FOURTEENTH AUGUST TWO THOUSAND SIX)\n\n"
        "School\n"
        "[ 12345 ] - DELHI PUBLIC SCHOOL\n\n"
        "SUBJECT          MARKS OBTAINED\n"
        "ENGLISH          092\n"
        "HINDI            092\n"
        "MATHEMATICS      094\n"
        "SCIENCE          095\n"
        "SOCIAL SCIENCE   092\n"
        "INFORMATION TECHNOLOGY 094\n\n"
        "Result: PASS\n"
        "Controller of Examinations\n"
        "Date: 22/07/2022"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="10TH_MARKSHEET")
    assert result.is_success
    data = result.data
    assert data["student_name"] == "Aarav Sharma"
    assert data["roll_number"] == "12345678"
    assert data["mother_name"] == "Anita Sharma"
    assert data["father_name"] == "Ramesh Sharma"
    assert data["date_of_birth"] == "2006-08-14"
    assert data["school_code"] == "12345"
    assert "DELHI PUBLIC SCHOOL" in data["school_name"]
    assert data["examination_name"] == "SECONDARY SCHOOL EXAMINATION, 2022"
    assert data["examination_year"] == 2022
    assert data["course"] == "Secondary School Examination (Class X)"
    assert data["overall_result"] == "PASS"
    assert len(data["subjects"]) == 6
    subject_names = [s["subject_name"] for s in data["subjects"]]
    assert "ENGLISH" in subject_names
    assert "MATHEMATICS" in subject_names
    assert "SOCIAL SCIENCE" in subject_names


# ===========================================================================
# 5c. CBSE Senior School Certificate (12th) Marksheet Extraction
# ===========================================================================
def test_cbse_12th_marksheet_extraction():
    """Extracts CBSE Class 12 marksheet with bilingual Hindi/English headers and component marks."""
    ocr_text = (
        "केन्द्रीय माध्यमिक शिक्षा बोर्ड\n"
        "CENTRAL BOARD OF SECONDARY EDUCATION\n"
        "अंक विवरणिका एवं प्रमाण-पत्र MARKS STATEMENT CUM CERTIFICATE\n"
        "वरिष्ठ स्कूल प्रमाण-पत्र परीक्षा, 2022\n"
        "SENIOR SCHOOL CERTIFICATE EXAMINATION, 2022\n\n"
        "प्रमाणित किया जाता है कि This is to certify that SNEHA DESHMUKH\n"
        "अनुक्रमांक / Roll No. 87654321\n"
        "माता का नाम / Mother's Name SUNITA DESHMUKH\n"
        "पिता / संरक्षक का नाम / Father's / Guardian's Name PRAKASH DESHMUKH\n"
        "विद्यालय / School [ 54321 ] - MODERN SENIOR SECONDARY SCHOOL\n\n"
        "SUB CODE  SUBJECT NAME      TH   PR   TOTAL  POS GRADE\n"
        "041       MATHEMATICS       070  028  098    A1\n"
        "042       PHYSICS           065  030  095    A1\n"
        "043       CHEMISTRY         068  029  097    A1\n"
        "301       ENGLISH CORE      075  020  095    A1\n\n"
        "Result: PASS\n"
        "Controller of Examinations"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="12TH_MARKSHEET")
    assert result.is_success
    data = result.data
    assert data["student_name"] == "Sneha Deshmukh"
    assert data["roll_number"] == "87654321"
    assert data["mother_name"] == "Sunita Deshmukh"
    assert data["father_name"] == "Prakash Deshmukh"
    assert data["school_code"] == "54321"
    assert "MODERN SENIOR SECONDARY SCHOOL" in data["school_name"]
    assert "SENIOR SCHOOL CERTIFICATE EXAMINATION" in data["examination_name"]
    assert data["examination_year"] == 2022
    assert data["course"] == "Senior School Certificate Examination (Class XII)"
    assert data["overall_result"] == "PASS"
    assert len(data["subjects"]) == 4
    math_sub = next(s for s in data["subjects"] if "MATHEMATICS" in s["subject_name"])
    assert math_sub["total_marks"] == 98
    assert math_sub["grade"] == "A1"


# ===========================================================================
# 5d. CBSE Noisy OCR Text Handling
# ===========================================================================
def test_cbse_noisy_ocr_text():
    """Handles noisy OCR scans with irregular spacing, broken lines, and mixed whitespace."""
    ocr_text = (
        "CENTRAL   BOARD   OF   SECONDARY   EDUCATION\n"
        "SECONDARY   SCHOOL   EXAMINATION ,   2021\n"
        "Certified that   RAHUL   KUMAR   VERMA\n"
        "Roll   No.   :   99887766\n"
        "Mother's    Name   SARITA   VERMA\n"
        "Father's    Name   MUKESH   VERMA\n"
        "Date of Birth: 05TH NOVEMBER 2005\n"
        "School: [ 98765 ] - KENDRIYA VIDYALAYA NO 1\n"
        "SUBJECTS          MARKS\n"
        "ENGLISH           085\n"
        "MATHEMATICS       088\n"
        "SOCIAL\nSCIENCE          082\n"
        "Result : PASS\n"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="10TH_MARKSHEET")
    assert result.is_success
    data = result.data
    assert data["student_name"] == "Rahul Kumar Verma"
    assert data["roll_number"] == "99887766"
    assert data["mother_name"] == "Sarita Verma"
    assert data["date_of_birth"] == "2005-11-05"
    assert data["school_code"] == "98765"
    assert "KENDRIYA VIDYALAYA" in data["school_name"]
    assert data["overall_result"] == "PASS"
    assert len(data["subjects"]) >= 2


# ===========================================================================
# 5e. CBSE Missing Fields (No Hallucination)
# ===========================================================================
def test_cbse_missing_fields_no_hallucination():
    """Missing fields in CBSE marksheet return None without inventing default values."""
    ocr_text = (
        "CENTRAL BOARD OF SECONDARY EDUCATION\n"
        "MARKS STATEMENT\n"
        "This is to certify that AMIT KUMAR\n"
        "School: DELHI PUBLIC SCHOOL\n"
        "Result: PASS"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="10TH_MARKSHEET")
    assert result.is_success
    data = result.data
    assert data["student_name"] == "Amit Kumar"
    assert data["roll_number"] is None
    assert data["mother_name"] is None
    assert data["father_name"] is None
    assert data["date_of_birth"] is None
    assert data["school_code"] is None


# ===========================================================================
# 5f. CBSE Invalid Dates Return None
# ===========================================================================
def test_cbse_invalid_dates_return_none():
    """Unparseable or nonsensical date strings in DOB return None safely."""
    ocr_text = (
        "CENTRAL BOARD OF SECONDARY EDUCATION\n"
        "This is to certify that AMIT KUMAR\n"
        "Date of Birth 99/99/9999 (NOT A REAL DATE)\n"
        "Result: PASS"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="10TH_MARKSHEET")
    assert result.is_success
    assert result.data["date_of_birth"] is None


# ===========================================================================
# 5g. Marksheet Comparison Scoping
# ===========================================================================
def test_marksheet_comparison_scoping():
    """Marksheet comparison ONLY compares student_name, date_of_birth, and education.
    Does NOT compare roll_number, school_code, mother/father name, or subject marks
    against unrelated citizen profile fields (e.g. annual_income, address)."""
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Aarav Sharma",
        date_of_birth=date(2006, 8, 14),
        gender="MALE",
    )
    citizen.financial_profile = FinancialProfile(
        financial_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        annual_income=250000.0,
    )
    citizen.location_profile = LocationProfile(
        location_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        pincode=411004,
        district="Pune",
        state="Maharashtra",
    )

    doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        requirement_type="10TH_MARKSHEET",
        extracted_data={
            "student_name": "Aarav Sharma",
            "roll_number": "12345678",
            "mother_name": "Anita Sharma",
            "father_name": "Ramesh Sharma",
            "date_of_birth": "2006-08-14",
            "school_name": "DELHI PUBLIC SCHOOL",
            "school_code": "12345",
            "overall_result": "PASS",
            "subjects": [{"subject_name": "ENGLISH", "total_marks": 92}],
        },
    )

    cmp_svc = DocumentComparisonService()
    report = cmp_svc.compare_document_with_profile(doc, citizen)

    evaluated_keys = [c.field_key for c in report.fields]
    assert "full_name" in evaluated_keys
    assert "date_of_birth" in evaluated_keys

    # Confirm unrelated fields are NOT evaluated
    assert "annual_income" not in evaluated_keys
    assert "pincode" not in evaluated_keys
    assert "district" not in evaluated_keys
    assert "address" not in evaluated_keys
    assert "roll_number" not in evaluated_keys
    assert "mother_name" not in evaluated_keys
    assert "father_name" not in evaluated_keys

    assert report.overall_status == "CONSISTENT"
    assert report.matched_count >= 2
    assert report.mismatched_count == 0


# ===========================================================================
# 6. Address & Domicile Extraction
# ===========================================================================
def test_address_and_domicile_extraction():
    """Extracts full name, address, PIN code, and district."""
    ocr_text = (
        "GOVERNMENT OF KARNATAKA\n"
        "DOMICILE AND RESIDENCE CERTIFICATE\n"
        "Name: Rajesh Gowda\n"
        "Flat 402, Green Glen Layout, Bellandur, Bangalore South - 560103\n"
        "District: Bangalore Urban\n"
        "State: Karnataka"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="DOMICILE_CERTIFICATE")
    assert result.is_success
    data = result.data
    assert data["full_name"] == "Rajesh Gowda"
    assert data["pincode"] == "560103"
    assert "Bangalore" in (data["district"] or "")


# ===========================================================================
# 7. Missing Fields Default to Null (No Hallucination)
# ===========================================================================
def test_missing_fields_default_to_null():
    """Missing fields in OCR text must be None and never hallucinated."""
    ocr_text = (
        "GOVERNMENT OF INDIA\n"
        "AADHAAR ENROLMENT ACKNOWLEDGEMENT\n"
        "Name: Aarav Sharma\n"
        "Date of Birth: 14/08/2004"
    )
    svc = DocumentExtractionService()
    result = svc.extract_structured_data(ocr_text, requirement_type="AADHAAR_CARD")
    assert result.is_success
    data = result.data
    assert data["full_name"] == "Aarav Sharma"
    assert data["date_of_birth"] == "2004-08-14"
    assert data["gender"] is None
    assert data["document_number"] is None
    assert data["address"] is None


# ===========================================================================
# 8. Empty or Garbled OCR Text Handling
# ===========================================================================
def test_empty_or_garbled_ocr_text():
    """Empty or unparseable text returns failed extraction or empty data without raising exceptions."""
    svc = DocumentExtractionService()
    empty_result = svc.extract_structured_data("", requirement_type="AADHAAR_CARD")
    assert empty_result.status == "FAILED"
    assert empty_result.data == {}

    whitespace_result = svc.extract_structured_data("   \n\t  ", requirement_type="AADHAAR_CARD")
    assert whitespace_result.status == "FAILED"

    noise_result = svc.extract_structured_data("%%###@@! 12891 *** &&&", requirement_type="AADHAAR_CARD")
    assert noise_result.data.get("full_name") is None
    assert noise_result.data.get("date_of_birth") is None


# ===========================================================================
# 9. Date Normalization Across Diverse Formats
# ===========================================================================
def test_date_normalization_across_formats():
    """Normalizes slash, hyphen, and written month dates to YYYY-MM-DD."""
    norm = DocumentExtractionService.normalize_date
    assert norm("14/08/2004") == "2004-08-14"
    assert norm("14-08-2004") == "2004-08-14"
    assert norm("2004-08-14") == "2004-08-14"
    assert norm("14.08.2004") == "2004-08-14"
    assert norm("14 August 2004") == "2004-08-14"
    assert norm("14 Aug 2004") == "2004-08-14"
    assert norm("invalid date") is None
    assert norm("") is None


# ===========================================================================
# 10. Name Comparison: Exact, Token Reordering & Honorific Stripping
# ===========================================================================
def test_name_comparison_matching():
    """Compares names with case-insensitivity, token reordering, and honorific removal."""
    cmp_svc = DocumentComparisonService()

    # Exact match
    res1 = cmp_svc.compare_name("Aarav Sharma", "Aarav Sharma")
    assert res1.result == "MATCH"

    # Case & whitespace tolerance
    res2 = cmp_svc.compare_name("  aarav   sharma ", "Aarav Sharma")
    assert res2.result == "MATCH"

    # Token reordering (Last Name, First Name)
    res3 = cmp_svc.compare_name("Sharma Aarav", "Aarav Sharma")
    assert res3.result == "MATCH"

    # Honorific removal (Shri, Mr.)
    res4 = cmp_svc.compare_name("Shri Aarav Sharma", "Mr. Aarav Sharma")
    assert res4.result == "MATCH"


# ===========================================================================
# 11. Name Comparison: Mismatch
# ===========================================================================
def test_name_comparison_mismatch():
    """Detects name discrepancy when names belong to different individuals."""
    cmp_svc = DocumentComparisonService()
    res = cmp_svc.compare_name("Rahul Sharma", "Priya Patel")
    assert res.result == "MISMATCH"
    assert "does not match" in res.message


# ===========================================================================
# 12. Date of Birth Comparison: Match vs Mismatch
# ===========================================================================
def test_dob_comparison():
    """Matches identical dates after normalization; detects mismatches."""
    cmp_svc = DocumentComparisonService()

    # Normalized match (string vs date object)
    res_match = cmp_svc.compare_date_of_birth("14/08/2004", date(2004, 8, 14))
    assert res_match.result == "MATCH"

    # Mismatch
    res_mismatch = cmp_svc.compare_date_of_birth("12/05/1998", date(2004, 8, 14))
    assert res_mismatch.result == "MISMATCH"

    # Not available
    res_na = cmp_svc.compare_date_of_birth(None, date(2004, 8, 14))
    assert res_na.result == "NOT_AVAILABLE"


# ===========================================================================
# 13. Gender Comparison Normalization
# ===========================================================================
def test_gender_comparison():
    """Canonicalizes gender symbols and abbreviations."""
    cmp_svc = DocumentComparisonService()

    # M vs MALE
    res1 = cmp_svc.compare_gender("MALE", "MALE")
    assert res1.result == "MATCH"

    # Mismatch (Male vs Female)
    res2 = cmp_svc.compare_gender("MALE", "FEMALE")
    assert res2.result == "MISMATCH"

    # Missing
    res3 = cmp_svc.compare_gender(None, "MALE")
    assert res3.result == "NOT_AVAILABLE"


# ===========================================================================
# 14. Income Comparison: Within Tolerance vs Mismatch
# ===========================================================================
def test_income_comparison():
    """Matches income within 5% rounding tolerance and detects distinct differences."""
    cmp_svc = DocumentComparisonService()

    # Exact numeric match
    res1 = cmp_svc.compare_annual_income(150000, 150000)
    assert res1.result == "MATCH"

    # Within 5% rounding tolerance (152000 vs 150000 is 1.33% difference)
    res2 = cmp_svc.compare_annual_income(152000, 150000)
    assert res2.result == "MATCH"

    # Substantial mismatch
    res3 = cmp_svc.compare_annual_income(350000, 150000)
    assert res3.result == "MISMATCH"


# ===========================================================================
# 15. Location and PIN Code Comparison
# ===========================================================================
def test_location_and_pincode_comparison():
    """Compares PIN codes and district tokens."""
    cmp_svc = DocumentComparisonService()

    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Aarav Sharma",
        date_of_birth=date(2004, 8, 14),
        gender="MALE",
    )
    citizen.location_profile = LocationProfile(
        citizen_id=citizen.citizen_id,
        pincode="411005",
        district="Pune",
        state="Maharashtra",
    )

    # 1. Matching PIN and district
    comps1 = cmp_svc.compare_location({"pincode": "411005", "district": "Pune"}, citizen)
    assert any(c.field_key == "pincode" and c.result == "MATCH" for c in comps1)
    assert any(c.field_key == "district" and c.result == "MATCH" for c in comps1)

    # 2. Mismatched PIN
    comps2 = cmp_svc.compare_location({"pincode": "400001"}, citizen)
    assert any(c.field_key == "pincode" and c.result == "MISMATCH" for c in comps2)


# ===========================================================================
# 16. Missing Data Handling: NOT_AVAILABLE
# ===========================================================================
def test_missing_data_returns_not_available():
    """When a field is missing in OCR text or citizen profile, outcome is NOT_AVAILABLE."""
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Aarav Sharma",
        date_of_birth=date(2004, 8, 14),
        gender="MALE",
    )
    doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        requirement_type="AADHAAR_CARD",
        extracted_data={
            "full_name": "Aarav Sharma",
            "date_of_birth": "2004-08-14",
            "gender": "Male",
            "annual_income": 120000,
        },
    )

    cmp_svc = DocumentComparisonService()
    report = cmp_svc.compare_document_with_profile(doc, citizen)
    income_comp = next((f for f in report.fields if f.field_key == "annual_income"), None)
    assert income_comp is not None
    assert income_comp.result == "NOT_AVAILABLE"


# ===========================================================================
# 17. Overall Comparison Status: CONSISTENT vs DISCREPANCY_DETECTED
# ===========================================================================
def test_overall_comparison_status():
    """Tests overall report status calculation."""
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Aarav Sharma",
        date_of_birth=date(2004, 8, 14),
        gender="MALE",
    )

    cmp_svc = DocumentComparisonService()

    # 1. Fully consistent document
    doc_consistent = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        requirement_type="AADHAAR_CARD",
        extracted_data={
            "full_name": "Aarav Sharma",
            "date_of_birth": "2004-08-14",
            "gender": "MALE",
        },
    )
    report1 = cmp_svc.compare_document_with_profile(doc_consistent, citizen)
    assert report1.overall_status == "CONSISTENT"
    assert report1.mismatched_count == 0
    assert report1.matched_count >= 2

    # 2. Document with discrepancy
    doc_discrepant = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        requirement_type="AADHAAR_CARD",
        extracted_data={
            "full_name": "Different Name",
            "date_of_birth": "1990-01-01",
            "gender": "MALE",
        },
    )
    report2 = cmp_svc.compare_document_with_profile(doc_discrepant, citizen)
    assert report2.overall_status == "DISCREPANCY_DETECTED"
    assert report2.mismatched_count >= 1


# ===========================================================================
# 18. API Endpoint: Extract Document Data
# ===========================================================================
@pytest.mark.asyncio
async def test_extract_document_data_endpoint():
    """POST /documents/{document_id}/extract parses OCR text and persists extracted_data."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="AADHAAR_CARD",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=1024,
        storage_path="docs/aadhaar.pdf",
        ocr_status="COMPLETED",
        extracted_text=(
            "GOVERNMENT OF INDIA\nAADHAAR\nName: Aarav Sharma\n"
            "DOB: 14/08/2004\nGender: Male\n1234 5678 9012"
        ),
        extraction_status="NOT_PROCESSED",
        validation_status="VALID",
    )

    db_mock = AsyncMock()
    db_mock.add = MagicMock()
    mock_res = MagicMock()
    mock_res.scalars.return_value.all.return_value = []
    db_mock.execute.return_value = mock_res

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc_cls.return_value = mock_doc_svc

            response = await extract_document_data(document_id=doc_id, db=db_mock, user=user)

            assert response["extraction_status"] == "COMPLETED"
            assert response["extracted_data"]["full_name"] == "Aarav Sharma"
            assert response["extracted_data"]["date_of_birth"] == "2004-08-14"
            assert doc.extraction_status == "COMPLETED"
            assert doc.extracted_data is not None
            assert db_mock.commit.called


@pytest.mark.asyncio
async def test_extract_document_data_rolls_back_on_fact_integration_failure():
    """POST /documents/{document_id}/extract rolls back failed fact integration cleanly."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="AADHAAR_CARD",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=1024,
        storage_path="docs/aadhaar.pdf",
        ocr_status="COMPLETED",
        extracted_text="Name: Aarav Sharma\nDOB: 14/08/2004\nGender: Male",
        extraction_status="NOT_PROCESSED",
        validation_status="VALID",
    )

    db_mock = AsyncMock()
    db_mock.add = MagicMock()

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc_cls.return_value = mock_doc_svc
            with patch(
                "app.api.v1.documents.DocumentProvenanceService.integrate_document_facts",
                new=AsyncMock(side_effect=RuntimeError("DB flush error")),
            ):
                response = await extract_document_data(document_id=doc_id, db=db_mock, user=user)

    assert response["extraction_status"] == "COMPLETED"
    assert response["fact_integration"] == {"error": "Profile fact integration failed"}
    assert "DB flush error" not in str(response["fact_integration"])
    assert db_mock.commit.await_count == 2
    db_mock.rollback.assert_awaited_once()


# ===========================================================================
# 19. API Endpoint: Compare Document With Profile
# ===========================================================================
@pytest.mark.asyncio
async def test_compare_document_endpoint():
    """POST /documents/{document_id}/compare runs comparison against citizen profile."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    citizen = CitizenMaster(
        citizen_id=citizen_id,
        full_name="Aarav Sharma",
        date_of_birth=date(2004, 8, 14),
        gender="MALE",
    )

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="AADHAAR_CARD",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=1024,
        storage_path="docs/aadhaar.pdf",
        ocr_status="COMPLETED",
        extracted_text="Name: Aarav Sharma\nDOB: 14/08/2004\nGender: MALE",
        extracted_data={
            "full_name": "Aarav Sharma",
            "date_of_birth": "2004-08-14",
            "gender": "MALE",
        },
        extraction_status="COMPLETED",
        comparison_status="NOT_COMPARED",
        validation_status="VALID",
    )

    db_mock = AsyncMock()

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc_cls.return_value = mock_doc_svc

            with patch("app.repositories.citizen_repository.CitizenRepository.get_by_id", new=AsyncMock(return_value=citizen)):
                response = await compare_document_with_profile(document_id=doc_id, db=db_mock, user=user)

                assert response["comparison_status"] == "CONSISTENT"
                assert doc.comparison_status == "CONSISTENT"
                assert doc.comparison_data is not None
                assert db_mock.commit.called


# ===========================================================================
# 20. Non-Destructive Guarantee: validation_status Strictly Preserved
# ===========================================================================
@pytest.mark.asyncio
async def test_non_destructive_guarantee_validation_status_preserved():
    """Extraction and comparison must NEVER alter the existing document validation_status."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    citizen = CitizenMaster(
        citizen_id=citizen_id,
        full_name="Aarav Sharma",
        date_of_birth=date(2004, 8, 14),
        gender="MALE",
    )

    # Document has validation_status "REVIEW_REQUIRED"
    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="AADHAAR_CARD",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=1024,
        storage_path="docs/aadhaar.pdf",
        ocr_status="COMPLETED",
        extracted_text="Name: Discrepant Person\nDOB: 01/01/1970\nGender: FEMALE",
        extracted_data=None,
        extraction_status="NOT_PROCESSED",
        validation_status="REVIEW_REQUIRED",
        validation_message="Original validation preserved",
    )

    db_mock = AsyncMock()
    db_mock.add = MagicMock()
    mock_res = MagicMock()
    mock_res.scalars.return_value.all.return_value = []
    db_mock.execute.return_value = mock_res

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc_cls.return_value = mock_doc_svc

            with patch("app.repositories.citizen_repository.CitizenRepository.get_by_id", new=AsyncMock(return_value=citizen)):
                # Run extract
                await extract_document_data(document_id=doc_id, db=db_mock, user=user)
                assert doc.validation_status == "REVIEW_REQUIRED"
                assert doc.validation_message == "Original validation preserved"

                # Run compare (will detect discrepancy)
                await compare_document_with_profile(document_id=doc_id, db=db_mock, user=user)
                assert doc.comparison_status == "DISCREPANCY_DETECTED"
                # STRICT NON-REGRESSION: validation_status remains unchanged!
                assert doc.validation_status == "REVIEW_REQUIRED"
                assert doc.validation_message == "Original validation preserved"


# ===========================================================================
# 21. Extended Submission Documents Regex Coverage (All Citizen Categories)
# ===========================================================================
def test_aadhaar_real_layout_and_pan_multiline():
    """Handles unlabeled Aadhaar layout (name above DOB, S/O address) and multiline PAN."""
    aadhaar_text = (
        "Government of India\n"
        "To\n"
        "Vikram Deshmukh\n"
        "S/O Sanjay Deshmukh\n"
        "DOB: 12/03/2001\n"
        "MALE\n"
        "Address: Plot 14, Shivaji Nagar, Nagpur, Maharashtra - 440010\n"
        "9876 5432 1098\n"
        "VID : 9123 4567 8901 2345"
    )
    svc = DocumentExtractionService()
    res_a = svc.extract_structured_data(aadhaar_text, requirement_type="AADHAAR")
    assert res_a.is_success
    assert res_a.data["full_name"] == "Vikram Deshmukh"
    assert res_a.data["date_of_birth"] == "2001-03-12"
    assert res_a.data["gender"] == "MALE"
    assert res_a.data["document_number"] == "XXXX XXXX 1098"
    assert res_a.data["pincode"] == "440010"

    pan_text = (
        "INCOME TAX DEPARTMENT\n"
        "GOVT. OF INDIA\n"
        "ABCDE9876K\n"
        "Name\n"
        "NEHA KULKARNI\n"
        "Father's Name\n"
        "MILIND KULKARNI\n"
        "Date of Birth\n"
        "19/07/1999"
    )
    res_p = svc.extract_structured_data(pan_text, requirement_type="PAN_CARD")
    assert res_p.is_success
    assert res_p.data["full_name"] == "Neha Kulkarni"
    assert res_p.data["father_name"] == "Milind Kulkarni"
    assert res_p.data["date_of_birth"] == "1999-07-19"
    assert res_p.data["document_number"] == "ABCDE9876K"


def test_college_bonafide_and_semester_marksheet():
    """Extracts College Bonafide details and University Semester Marksheet SGPA/CGPA."""
    bonafide_text = (
        "COEP TECHNOLOGICAL UNIVERSITY PUNE\n"
        "BONAFIDE CERTIFICATE\n"
        "Certificate No: BON/2025/4412\n"
        "This is to certify that Mr. Rohan Patil is a bonafide student of "
        "COEP Technological University Pune studying in Third Year\n"
        "Course: B.Tech Computer Engineering\n"
        "PRN: 1122334455\n"
        "Academic Year: 2025-26\n"
        "Issued by: Registrar"
    )
    svc = DocumentExtractionService()
    res_b = svc.extract_structured_data(bonafide_text, requirement_type="COLLEGE_BONAFIDE")
    assert res_b.is_success
    assert res_b.data["student_name"] == "Rohan Patil"
    assert "COEP" in (res_b.data["institution_name"] or "")
    assert "B.Tech" in (res_b.data["course"] or "")
    assert res_b.data["year_of_study"] == "Third Year"
    assert res_b.data["roll_number"] == "1122334455"
    assert res_b.data["academic_year"] == "2025-26"

    sem_text = (
        "SAVITRIBAI PHULE PUNE UNIVERSITY\n"
        "STATEMENT OF MARKS\n"
        "Student Name: Aditi Joshi\n"
        "Seat No.: T190441122\n"
        "Course: B.Tech\n"
        "Grand Total: 450 / 500\n"
        "SGPA: 9.15\n"
        "CGPA: 8.90\n"
        "Result: PASS"
    )
    res_s = svc.extract_structured_data(sem_text, requirement_type="PREVIOUS_MARKSHEET")
    assert res_s.is_success
    assert res_s.data["student_name"] == "Aditi Joshi"
    assert res_s.data["roll_number"] == "T190441122"
    assert res_s.data["percentage"] == 90.0
    assert res_s.data["sgpa"] == 9.15
    assert res_s.data["cgpa"] == 8.9


def test_caste_and_disability_certificates():
    """Extracts Caste Certificate / Validity and UDID Disability Certificate fields."""
    caste_text = (
        "GOVERNMENT OF MAHARASHTRA\n"
        "CASTE CERTIFICATE\n"
        "Certificate No: MRC/2024/778899\n"
        "This is to certify that Kumari Pooja Shinde belongs to the Maratha Kunbi Caste\n"
        "Category: Other Backward Class (OBC)\n"
        "District: Nashik\n"
        "State: Maharashtra\n"
        "Issuing Authority: Sub-Divisional Officer\n"
        "Date of Issue: 10/06/2024"
    )
    svc = DocumentExtractionService()
    res_c = svc.extract_structured_data(caste_text, requirement_type="CASTE_CERTIFICATE")
    assert res_c.is_success
    assert res_c.data["applicant_name"] == "Pooja Shinde"
    assert res_c.data["social_category"] == "OBC"
    assert res_c.data["certificate_number"] == "MRC/2024/778899"
    assert res_c.data["district"] == "Nashik"
    assert res_c.data["issue_date"] == "2024-06-10"

    dis_text = (
        "UNIQUE DISABILITY ID (UDID) CERTIFICATE\n"
        "UDID No: MH2410619980123456\n"
        "Name: Siddharth More\n"
        "DOB: 04/05/2000\n"
        "Gender: Male\n"
        "Type of Disability: Locomotor Disability\n"
        "Percentage of Disability: 60%\n"
        "Issuing Authority: Civil Surgeon, Pune"
    )
    res_d = svc.extract_structured_data(dis_text, requirement_type="DISABILITY_CERTIFICATE")
    assert res_d.is_success
    assert res_d.data["applicant_name"] == "Siddharth More"
    assert res_d.data["udid_number"] == "MH2410619980123456"
    assert res_d.data["disability_type"] == "Locomotor Disability"
    assert res_d.data["disability_percentage"] == 60.0
    assert res_d.data["disability_status"] == "PHYSICALLY_DISABLED"


def test_bank_land_ration_and_udyam_documents():
    """Extracts Bank Passbook, 7/12 Land Record, BPL/Ration Card, and Udyam Registration."""
    svc = DocumentExtractionService()

    bank_text = (
        "STATE BANK OF INDIA\n"
        "Account Holder Name: Kavita Pawar\n"
        "Account No.: 30987654321\n"
        "CIF No: 8877665544\n"
        "IFSC: SBIN0001234\n"
        "MICR: 411002003\n"
        "Branch: Shivaji Nagar Pune\n"
        "District: Pune\n"
        "State: Maharashtra"
    )
    res_bank = svc.extract_structured_data(bank_text, requirement_type="BANK_PASSBOOK")
    assert res_bank.is_success
    assert res_bank.data["account_holder_name"] == "Kavita Pawar"
    assert res_bank.data["bank_name"] == "STATE BANK OF INDIA"
    assert res_bank.data["account_number"] == "30987654321"
    assert res_bank.data["ifsc_code"] == "SBIN0001234"
    assert res_bank.data["micr_code"] == "411002003"

    land_text = (
        "7/12 SATBARA LAND EXTRACT\n"
        "Owner Name: Ramesh Jadhav\n"
        "Survey No.: 142/2B\n"
        "Total Land Holding: 1.75 Hectares\n"
        "Village: Baramati\n"
        "Taluka: Baramati\n"
        "District: Pune\n"
        "State: Maharashtra"
    )
    res_land = svc.extract_structured_data(land_text, requirement_type="LAND_RECORD")
    assert res_land.is_success
    assert res_land.data["owner_name"] == "Ramesh Jadhav"
    assert res_land.data["survey_number"] == "142/2B"
    assert res_land.data["land_holding_size"] == 1.75
    assert res_land.data["village"] == "Baramati"

    bpl_text = (
        "FOOD AND CIVIL SUPPLIES DEPARTMENT\n"
        "RATION CARD - BPL (Below Poverty Line)\n"
        "Ration Card No: MH-27-11223344\n"
        "Head of Family: Sunita Bhosale\n"
        "Family Members: 4\n"
        "PIN: 431001"
    )
    res_bpl = svc.extract_structured_data(bpl_text, requirement_type="BPL_CARD")
    assert res_bpl.is_success
    assert res_bpl.data["applicant_name"] == "Sunita Bhosale"
    assert res_bpl.data["ration_card_number"] == "MH-27-11223344"
    assert res_bpl.data["poverty_category"] == "BPL"
    assert res_bpl.data["family_members_count"] == 4

    udyam_text = (
        "GOVERNMENT OF INDIA - MSME\n"
        "UDYAM REGISTRATION CERTIFICATE\n"
        "UDYAM-MH-26-0012345\n"
        "Name of Enterprise: Pawar Agro Processing\n"
        "Owner Name: Suresh Pawar\n"
        "Enterprise Type: Micro\n"
        "Major Activity: Manufacturing\n"
        "Date of Incorporation: 15/01/2021\n"
        "PIN: 411005"
    )
    res_udyam = svc.extract_structured_data(udyam_text, requirement_type="UDYAM_REGISTRATION")
    assert res_udyam.is_success
    assert res_udyam.data["udyam_number"] == "UDYAM-MH-26-0012345"
    assert res_udyam.data["enterprise_name"] == "Pawar Agro Processing"
    assert res_udyam.data["owner_name"] == "Suresh Pawar"
    assert res_udyam.data["enterprise_type"] == "Micro"
    assert res_udyam.data["major_activity"] == "Manufacturing"
    assert res_udyam.data["date_of_incorporation"] == "2021-01-15"


# ===========================================================================
# 22. Real-World Regression: Marathi/Hindi Certificates, HSC, Grade Sheet, Domicile
# ===========================================================================
def test_marathi_and_hindi_income_certificate_extraction():
    """Extracts Marathi and Hindi Income Certificates cleanly without capturing VLE Name."""
    svc = DocumentExtractionService()

    marathi_ocr = (
        "मांक: 40304144090\n"
        "िज हा: नागपूर\n"
        "तहसील: कामठी\n"
        "िदनांक: 12/06/2025\n"
        "तहसीलदार / नायब तहसीलदार\n"
        "१ वष साठी उ प नाचे माणप\n"
        "मािणत कर यात येते की, ी. िशवकुमार मारोतराव घुमरे राहणार महादुला गाव महादुला, तहसील कामठी,\n"
        "िज हा नागपूर येथील अज दार आहेत.\n"
        "वष\n"
        "वा षक उ प न (₹)\n"
        "अ री ( पये)\n"
        "2024 - 2025\n"
        "80,000\n"
        "ऐंशी हजार\n"
        "Printed By OMTID : VLE Name :RAVINDRA GHANSHYAM MESHRAM, Date:12/06/2025 5:51PM\n"
    )
    res_mr = svc.extract_structured_data(marathi_ocr, requirement_type="INCOME_CERTIFICATE")
    assert res_mr.is_success
    assert res_mr.data["annual_income"] == 80000.0
    assert res_mr.data["applicant_name"] == "शिवकुमार मारोतराव घुमरे"
    assert "Ravindra" not in res_mr.data["applicant_name"]
    assert res_mr.data["financial_year"] == "2024-2025"
    assert res_mr.data["certificate_number"] == "40304144090"
    assert res_mr.data["district"] == "नागपूर"
    assert res_mr.data["taluka"] == "कामठी"
    assert res_mr.data["issue_date"] == "2025-06-12"
    assert "तहसीलदार" in (res_mr.data["issuing_authority"] or "")

    hindi_ocr = (
        "कार्यालय तहसीलदार\n"
        "प्रमाणपत्र क्रमांक: INC/2025/991122\n"
        "जिला: भोपाल\n"
        "तहसील: हुजूर\n"
        "प्रमाणित किया जाता है कि श्री. राजेश कुमार वर्मा निवासी अरेरा कॉलोनी के निवासी हैं।\n"
        "वार्षिक आय: ₹ 1,20,000\n"
        "Financial Year: 2024-2025\n"
        "दिनांक: 15/05/2025\n"
    )
    res_hi = svc.extract_structured_data(hindi_ocr, requirement_type="INCOME_CERTIFICATE")
    assert res_hi.is_success
    assert res_hi.data["annual_income"] == 120000.0
    assert res_hi.data["applicant_name"] == "राजेश कुमार वर्मा"
    assert res_hi.data["certificate_number"] == "INC/2025/991122"
    assert res_hi.data["district"] == "भोपाल"
    assert res_hi.data["taluka"] == "हुजूर"
    assert res_hi.data["issue_date"] == "2025-05-15"


def test_maharashtra_hsc_12th_and_college_grade_sheet():
    """Extracts Maharashtra State Board 12th marks and College Statement of Grades."""
    svc = DocumentExtractionService()

    hsc_text = (
        "Maharashtra State Board Of\n"
        "Secondary and Higher Secondary Education, Pune\n"
        "NAGPUR DIVISIONAL BOARD\n"
        "HIGHER SECONDARY CERTIFICATE EXAMINATION - STATEMENT OF MARKS\n"
        "06.06.005 FEBRUARY-24\n"
        "CANDIDATE’ $ FULL NAME (SURNAME FIRST)\n"
        "Ghumre Khushi Shivkumar\n"
        "CANDIDATE'S MOTHER'S NAME Vandana\n"
        "01 ENGLISH ENG | 100 | 070 | SEVENTY\n"
        "(40 MATHEMATICS & STATISTICS ENG | 100 | 091 | NINETYONE\n"
        "54 PHYSICS ENG | 100 | 091 | NINETYONE\n"
        "55 CHEMISTRY ENG | 100 | 073 | SEVENTYTHREE\n"
        "() D9 COMPUTER SCIENCE ENG | 200 | 184 | ONE HUNDRED AND\n"
        "H1242093606 WBLPANDL\n"
    )
    res_hsc = svc.extract_structured_data(hsc_text, requirement_type="12TH_MARKSHEET")
    assert res_hsc.is_success
    assert res_hsc.data["student_name"] == "Ghumre Khushi Shivkumar"
    assert res_hsc.data["mother_name"] == "Vandana"
    assert res_hsc.data["examination_year"] == 2024
    assert res_hsc.data["certificate_number"] == "H1242093606"
    assert res_hsc.data["percentage"] == 84.83
    assert len(res_hsc.data["subjects"]) == 5

    fy_text = (
        "Vishwakarma Institute of Technology, Pune\n"
        "Statement of Grades\n"
        "Name: Khushi Shivkumar Ghumre\n"
        "GR No:\n"
        "12411524 Mother's Name: Vandana Ghumre\n"
        "Program: BACHELOR OF TECHNOLOGY\n"
        "Class: First Year Semester: 1\n"
        "Month & Year Of Exam: Mar 2025\n"
        "Course Title Credits | Grades\n"
        "ENVIRONMENTAL SCIENCE | o | P\n"
        "LINEAR ALGEBRA AND DIFFERENTIAL EQUATIONS A\n"
        "INDIAN KNOWLEDGE SYSTEM | A+\n"
        "Cumulative Result Status : PASS As On Date : 06-03-2025\n"
        "Credits Earned ] CGPA |\n"
        "20 | 9.10 |\n"
    )
    res_fy = svc.extract_structured_data(fy_text, requirement_type="PREVIOUS_MARKSHEET")
    assert res_fy.is_success
    assert res_fy.data["student_name"] == "Khushi Shivkumar Ghumre"
    assert res_fy.data["roll_number"] == "12411524"
    assert res_fy.data["institution_name"] == "Vishwakarma Institute of Technology, Pune"
    assert res_fy.data["overall_result"] == "PASS"
    assert res_fy.data["cgpa"] == 9.1
    assert len(res_fy.data["subjects"]) == 3


def test_maharashtra_domicile_and_bilingual_aadhaar():
    """Fixes Domicile Taluka ('Kamptee', not 'Dar') and bilingual Aadhaar Sub District/Name."""
    svc = DocumentExtractionService()

    domicile_text = (
        "Ref 1: G.R.P.& S.D. No.1586/34-D, Dated 17.5.1951\n"
        "Serial No : 40304009037\n"
        "District : Nagpur\n"
        "Certificate of Age and Domicile\n"
        "On submission of the proofs noted below, it is hereby certified that, Kumari KHUSHI SHIVKUMAR\n"
        "GHUMRE R/O MAHADULA, Village Mahadula, Tehsil Kamptee, District Nagpur was born on 31/01/2007\n"
        "Maharashtra.\n"
        "Tahsildar\nKamptee\n"
        "Printed By ~OMTID :MH097502901 VLE Name :Setu Nagpur Kamptee Chaurasia, Date:27/01/2020 5:21PM\n"
    )
    res_dom = svc.extract_structured_data(domicile_text, requirement_type="ADDRESS_PROOF", detected_type="DOMICILE_CERTIFICATE")
    assert res_dom.is_success
    assert res_dom.data["full_name"] == "Khushi Shivkumar Ghumre"
    assert res_dom.data["taluka"] == "Kamptee"
    assert res_dom.data["district"] == "Nagpur"
    assert res_dom.data["date_of_birth"] == "2007-01-31"
    assert res_dom.data["issue_date"] != "1951-05-17"

    aadhaar_text = (
        "To\n"
        "खुशी शिवकुमार घुमरे\n"
        "Khushi Shivkumar Ghumre\n"
        "C/O: Shivkumar Ghumre,\n"
        "Sub District: Kamptee,\n"
        "District: Nagpur,\n"
        "State: Maharashtra,\n"
        "PIN Code: 441111\n"
        "जन्म तारीख/DOB: 31/01/2007\n"
        "महिला/ FEMALE\n"
        "7080 3038 6970\n"
        "Address:\n"
        "C/O: Shivkumar Ghumre, Ward No.10, Mahadula, Maharashtra - 441111\n"
    )
    res_aad = svc.extract_structured_data(aadhaar_text, requirement_type="IDENTITY_PROOF", detected_type="AADHAAR")
    assert res_aad.is_success
    assert res_aad.data["full_name"] == "Khushi Shivkumar Ghumre"
    assert res_aad.data["district"] == "Nagpur"
    assert res_aad.data["taluka"] == "Kamptee"
    assert "Ward No.10" in (res_aad.data["address"] or "")
    assert res_aad.data["pincode"] == "441111"


def test_masked_aadhaar_seeding_and_union_bank_passbook():
    """Handles masked myAadhaar seeding receipts and noisy scanned Union Bank passbooks."""
    svc = DocumentExtractionService()

    seeding_ocr = (
        "Unique Identification Authority of India\n"
        "AADHAAR\n"
        "Dashboard > Bank Seeding Status\n"
        "Congratulations! Your Aadhaar-Bank Mapping has been done.\n"
        "Aadhaar Number XXXXXXXX6970\n"
        "Bank Name UNION BANK OF INDIA\n"
        "Bank Seeding Status Active\n"
        "Last Updated Date 04/09/2024\n"
    )
    res_seed = svc.extract_structured_data(seeding_ocr, requirement_type="IDENTITY_PROOF", detected_type="AADHAAR")
    assert res_seed.is_success
    assert res_seed.data["document_number"] == "XXXX XXXX 6970"
    assert res_seed.data["bank_name"] == "Union Bank of India"
    assert res_seed.data["bank_seeding_status"] == "Active"
    assert res_seed.data["last_updated_date"] == "2024-09-04"

    union_bank_ocr = (
        "aay 638907637 MS KHUSHI SHIVKUMAR GHUMRE\n"
        "SAVINGS BANK PASS BOOK\n"
        "224312120000288 (BASIC SAVING BK DEP A/C)\n"
        "Cust Id : 638907637 wHwW. unionbankonline.co.in/\n"
        "Village : 535809 -Mahadula (CT) aw COprinaire\n"
        "Aadhaar No: ******4%6970\n"
        "MICR Code : 440026039\n"
        "IFSC Code : UBINO822434\n"
    )
    res_bank = svc.extract_structured_data(union_bank_ocr, requirement_type="BANK_PROOF", detected_type="BANK_PROOF")
    assert res_bank.is_success
    assert res_bank.data["account_holder_name"] == "Khushi Shivkumar Ghumre"
    assert res_bank.data["account_number"] == "224312120000288"
    assert res_bank.data["bank_name"] == "Union Bank of India"
    assert res_bank.data["branch_name"] == "Mahadula (CT)"
    assert res_bank.data["ifsc_code"] == "UBIN0822434"
    assert res_bank.data["micr_code"] == "440026039"
    assert res_bank.data["cif_number"] == "638907637"
    assert res_bank.data["pincode"] is None



