"""
Document Extraction Service (Phase 3 + Multi-Document & Hindi/Marathi Regex Coverage).

Extracts structured information from OCR/native PDF text across all citizen submission
document categories in VidyaSetu, supporting English, Hindi, and Marathi documents
(including CBSE, ICSE, Maharashtra SSC/HSC State Board, University Grade Sheets,
MahaOnline Domicile/Income/Caste certificates, Aadhaar, PAN, Voter ID, Disability/UDID,
Bank Passbooks, 7/12 Land Records, BPL/Ration Cards, and Udyam Registrations).

Invariants:
- Uses ONLY existing OCR-extracted text stored in database or passed in.
- Deterministic Python regex and parsing; NO external or cloud AI APIs.
- Extracts ONLY information actually present in text; missing values are set to None (null).
- Never modifies citizen profile or document validation_status.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Complete list of Indian States & Union Territories for reliable address parsing
INDIAN_STATES_REGEX = (
    r"Andhra\s*Pradesh|Arunachal\s*Pradesh|Assam|Bihar|Chhattisgarh|Goa|Gujarat|"
    r"Haryana|Himachal\s*Pradesh|Jharkhand|Karnataka|Kerala|Madhya\s*Pradesh|"
    r"Maharashtra|Manipur|Meghalaya|Mizoram|Nagaland|Odisha|Orissa|Punjab|"
    r"Rajasthan|Sikkim|Tamil\s*Nadu|Telangana|Tripura|Uttar\s*Pradesh|"
    r"Uttarakhand|Uttaranchal|West\s*Bengal|"
    r"Andaman\s*(?:and|&)\s*Nicobar(?:\s*Islands)?|Chandigarh|"
    r"Dadra\s*(?:and|&)\s*Nagar\s*Haveli(?:\s*(?:and|&)\s*Daman\s*(?:and|&)\s*Diu)?|"
    r"Daman\s*(?:and|&)\s*Diu|NCT\s*of\s*Delhi|New\s*Delhi|Delhi|"
    r"Jammu\s*(?:and|&)\s*Kashmir|Ladakh|Lakshadweep|Puducherry|Pondicherry|"
    r"महाराष्ट्र|कर्नाटक|गुजरात|मध्य\s*प्रदेश|उत्तर\s*प्रदेश|राजस्थान|बिहार|दिल्ली"
)

# Footer/operator metadata lines on government e-District / MahaOnline certificates
_OPERATOR_LINE_RE = re.compile(
    r"(?:Printed\s*By\b|VLE\s*Name\b|OMTID\b|CSC\s*ID\b|Operator\s*Name\b)",
    re.IGNORECASE,
)


@dataclass
class ExtractionResult:
    """Standardized structured extraction outcome."""

    status: str  # "COMPLETED" | "FAILED"
    document_type: str
    data: dict[str, Any]
    error_message: Optional[str] = None

    @property
    def is_success(self) -> bool:
        return self.status == "COMPLETED"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "document_type": self.document_type,
            "data": self.data,
            "error_message": self.error_message,
        }


class DocumentExtractionService:
    """Deterministic structured field extractor for citizen documents."""

    # ------------------------------------------------------------------
    # Preprocessing & Normalization Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _strip_operator_lines(text: str) -> str:
        """Remove VLE / CSC kiosk footer lines so operator names are never mistaken for citizen names."""
        kept = [line for line in text.splitlines() if not _OPERATOR_LINE_RE.search(line)]
        return "\n".join(kept)

    @staticmethod
    def _has_latin(text: str) -> bool:
        return bool(re.search(r"[A-Za-z]", text or ""))

    @staticmethod
    def _has_devanagari(text: str) -> bool:
        return bool(re.search(r"[\u0900-\u097F]", text or ""))

    @staticmethod
    def normalize_date(date_str: str) -> Optional[str]:
        """
        Parses various date string formats and normalizes to ISO 'YYYY-MM-DD'.
        Returns None if parsing fails.
        """
        if not date_str:
            return None

        cleaned = re.sub(r"\(.*?\)", "", date_str).strip()
        cleaned = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"[^\w/\-\.]", " ", cleaned.strip())
        cleaned = re.sub(r"\s+", " ", cleaned).strip()

        formats = [
            "%d/%m/%Y",
            "%d-%m-%Y",
            "%d.%m.%Y",
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%d %b %Y",
            "%d %B %Y",
            "%b %d %Y",
            "%B %d %Y",
            "%d/%m/%y",
            "%d-%m-%y",
        ]
        for fmt in formats:
            try:
                dt = datetime.strptime(cleaned, fmt)
                if 1900 <= dt.year <= datetime.now().year + 5:
                    return dt.strftime("%Y-%m-%d")
            except (ValueError, TypeError):
                continue
        return None

    @classmethod
    def _clean_name(cls, raw_name: Optional[str], allow_multiline: bool = False) -> Optional[str]:
        """
        Validates and cleans an extracted person/student/parent name.
        Supports both English Latin and Hindi/Marathi Devanagari scripts.
        """
        if not raw_name:
            return None

        text = re.sub(r"\s+", " ", raw_name).strip() if allow_multiline else raw_name.split("\n")[0].strip()

        # Trim trailing/mid-sentence qualifiers and labels (English + Marathi + Hindi)
        text = re.sub(
            r"(?:\b(?:Roll|Mother|Father|Guardian|DOB|Date|School|Result|Subject|Exam|"
            r"Certify|Certified|Son|Daughter|Wife|Husband|Resident|Residing|Bonafide|"
            r"is\s+a\s+bonafide|is\s+residing|belongs\s+to|was\s+born|born\s+on|"
            r"R/O|S/O|D/O|W/O|C/O|Income|Certificate|Bank|Account|IFSC|Survey|Gat|"
            r"Udyam|UDID|Disability|Caste|PIN|Pincode|District|State|Taluka|Tahsil|Tehsil|"
            r"Village|Age|Gender|Male|Female)\b|"
            r"राहणार|रहिवासी|निवासी|यांचे|यांना|येथील|ता\.|तहसील|तालुका|जिल्हा|िज\s*हा|जिला)",
            "",
            text,
            flags=re.IGNORECASE,
        )

        # Strip honorifics at the beginning (English + Devanagari + clipped 'ी.')
        text = re.sub(
            r"^\s*(?:Shri|Smt\.?|Kumari|Kum\.?|Ku\.?|Mr\.?|Mrs\.?|Ms\.?|Miss|Master|Dr\.?|"
            r"श्री\.?|श्रीमती\.?|सौ\.?|कु\.?|कुमार|कुमारी|ी\.?)\s+",
            "",
            text,
            flags=re.IGNORECASE,
        )

        # Preserve Latin letters, Devanagari script (\u0900-\u097F), spaces, dots, apostrophes
        text = re.sub(r"[^A-Za-z\u0900-\u097F\s\.\']", " ", text).strip()
        # Reorder pre-consonant Devanagari short-i matra (\u093f) emitted by legacy PDF fonts (e.g. िशव -> शिव)
        text = re.sub(r"\u093f([क-ह])", r"\1" + "\u093f", text)
        # Drop trailing standalone 1-2 char mixed-case OCR smudge tokens like "mS" after a full name
        text = re.sub(r"\s+\bmS\b\s*$", "", text)
        text = re.sub(r"\s+", " ", text)
        tokens = text.split()

        invalid_words = {
            "government", "certificate", "signature", "authority", "authorities",
            "division", "board", "cbse", "central", "education", "examination",
            "marks", "statement", "secondary", "senior", "india", "department",
            "annual", "income", "this", "certify", "certified", "that", "enrolment",
            "acknowledgement", "uidai", "aadhaar", "permanent", "account", "card",
            "election", "commission", "voter", "ration", "passbook", "bank", "branch",
            "disability", "caste", "validity", "domicile", "udyam", "registration",
            "enterprise", "extract", "maharashtra", "karnataka", "gujarat",
            "tahsildar", "tehsildar", "collector", "bonafide", "student", "holder",
            "applicant", "candidate", "male", "female", "transgender", "address",
            "district", "state", "pincode", "vle", "omtid", "setu", "mahaonline",
            "digital", "signed", "details", "proof", "residence",
            "प्रमाणपत्र", "उत्पन्नाचे", "तहसीलदार", "कार्यालय", "महाराष्ट्र", "शासन", "अर्जदार",
        }
        if len(tokens) < 1 or len(text) < 3:
            return None
        if any(tok.lower() in invalid_words for tok in tokens):
            return None

        # Format tokens: title-case Latin words, preserve Devanagari as-is
        formatted = []
        for t in tokens:
            if cls._has_devanagari(t) and not cls._has_latin(t):
                formatted.append(t)
            elif len(t) > 1 or t.endswith("."):
                formatted.append(t.capitalize())
        return " ".join(formatted) if formatted else None

    # ------------------------------------------------------------------
    # Person & Identity Extractors
    # ------------------------------------------------------------------

    @classmethod
    def extract_full_name(cls, text: str) -> Optional[str]:
        """Extracts person/applicant/student/account-holder/owner name from text."""
        clean_text = cls._strip_operator_lines(text)

        # 1. "This is to certify that ..." / Marathi & Hindi certification clauses (allows 1 line wrap)
        cert_patterns = [
            (
                r"(?:(?:प्रमाणित\s+किया\s+जाता\s+है\s+कि\s*)?"
                r"(?:(?:\b\w{1,5}\s+)?(?:is\s+(?:to|hereby)\s+)?certif(?:y|ied)\s+that)|"
                r"it\s+is\s+hereby\s+certified\s+that|प्रमाणित\s+किया\s+जाता\s+है\s+कि|"
                r"प्रमाणित\s+करण्यात\s+येते\s+की|मािणत\s+कर\s*यात\s+येते\s+की)"
                r"[\s,/:\-–]*(?:Shri|Smt\.?|Kumari|Kum\.?|Ku\.?|Mr\.?|Mrs\.?|Ms\.?|Miss|Master|"
                r"श्री\.?|श्रीमती\.?|सौ\.?|कु\.?|ी\.?)?[\s/:\-–]*"
                r"([A-Za-z\u0900-\u097F\s\.\']{3,75}?)"
                r"(?=\s*(?:\n\s*[A-Za-z\u0900-\u097F ]{2,25}[:\-–]|Roll|sILNo|Mother|Father|Son|Daughter|Wife|R/O|S/O|D/O|W/O|C/O|"
                r"DOB|Date|School|College|Institution|Class|Result|Course|is\s+a|resident|residing|belongs|was\s+born|born\s+on|Village|"
                r"Tehsil|Tahsil|Taluka|District|राहणार|रहिवासी|निवासी|यांचे|यांना|येथील|"
                r",|\.|$|अनुक्रमांक))"
            ),
        ]
        for pat in cert_patterns:
            m_cert = re.search(pat, clean_text, re.IGNORECASE)
            if m_cert:
                cleaned = cls._clean_name(m_cert.group(1), allow_multiline=True)
                if cleaned:
                    return cleaned

        # 2. Explicit labeled patterns (same line & Maharashtra HSC CANDIDATE'S FULL NAME)
        labeled_patterns = [
            r"(?:Candidate.?[\s'’$]+(?:Full\s*)?Name(?:\s*\([^)]*\))?|"
            r"Student['’]?s\s*Name|Applicant['’]?s\s*Name|Consumer['’]?s?\s*Name|"
            r"Account\s*Holder(?:'s)?\s*Name|Beneficiary\s*Name|Elector['’]?s\s*Name|"
            r"Head\s*of\s*(?:the\s*)?Family|Owner['’]?s?\s*Name|Farmer['’]?s?\s*Name|"
            r"Khatedar\s*Name|Holder['’]?s\s*Name|"
            r"Name\s*of\s*(?:the\s*)?(?:Candidate|Applicant|Student|Holder|Person|Citizen|Child|Beneficiary|Account\s*Holder|Owner|Farmer)|"
            r"परीक्षार्थी\s*का\s*नाम|छात्र\s*का\s*नाम|आवेदक\s*का\s*नाम|अर्जदाराचे\s*नाव|संपूर्ण\s*नाव)\s*"
            r"(?:/[^\n:–-]*)?[:\-–]?\s*\n?\s*([A-Za-z\u0900-\u097F\s\.\']{3,65})",
            r"(?<!Mother\'s\s)(?<!Father\'s\s)(?<!Guardian\'s\s)(?<!School\s)(?<!Institution\s)"
            r"(?<!Bank\s)(?<!Branch\s)(?<!Enterprise\s)(?<!Examination\s)(?<!Caste\s)(?<!VLE\s)(?<!Operator\s)"
            r"\b(?:Full\s*Name|Name)\s*[:\-–]\s*([A-Za-z\u0900-\u097F\s\.\']{3,65})",
        ]
        for pat in labeled_patterns:
            match = re.search(pat, clean_text, re.IGNORECASE)
            if match:
                cleaned = cls._clean_name(match.group(1).strip())
                if cleaned:
                    return cleaned

        # 3. Multiline PAN / Aadhaar / Passbook / HSC Board labels
        lines = [line.strip() for line in clean_text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if re.search(
                r"(?:CANDIDATE.?[\s'’$]+FULL\s*NAME(?:\s*\([^)]*\))?|"
                r"^(?:नाम\s*/\s*|नाव\s*/\s*)?(?:Full\s*Name|Name|Applicant\s*Name|Student\s*Name|Account\s*Holder\s*Name)\s*[:\-–]?)$",
                line,
                re.IGNORECASE,
            ):
                for offset in (1, 2):
                    if i + offset < len(lines):
                        cleaned = cls._clean_name(lines[i + offset])
                        if cleaned:
                            return cleaned

            # Aadhaar letter format: "To" followed by Devanagari and/or English Name
            if re.match(r"^To[,:\s]*$", line, re.IGNORECASE):
                candidates: list[str] = []
                for offset in (1, 2):
                    if i + offset < len(lines):
                        c = cls._clean_name(lines[i + offset])
                        if c:
                            candidates.append(c)
                latin_cands = [c for c in candidates if cls._has_latin(c)]
                if latin_cands:
                    return latin_cands[0]
                if candidates:
                    return candidates[0]

            # Line(s) immediately preceding DOB / Father's Name on ID cards (prefer English when both scripts present)
            if re.search(
                r"^[A-Za-z0-9|\[\]\u0900-\u097F\s/]{0,25}?\b(?:DOB|D\.O\.B\.?|Date\s*of\s*Birth|Year\s*of\s*Birth|YOB|Father['’]?s\s*Name)\b",
                line,
                re.IGNORECASE,
            ) and i > 0:
                candidates = []
                for back in (1, 2):
                    if i - back >= 0:
                        prev_line = lines[i - back]
                        if ":" not in prev_line:
                            cleaned = cls._clean_name(prev_line)
                            if cleaned and len(cleaned.split()) >= 2:
                                candidates.append(cleaned)
                latin_cands = [c for c in candidates if cls._has_latin(c)]
                if latin_cands:
                    return latin_cands[0]
                if candidates:
                    return candidates[0]

        # 4. Prefix patterns (e.g. "Shri Rahul Sharma", "MS KHUSHI SHIVKUMAR GHUMRE", or "श्री. शिवकुमार घुमरे")
        prefix_pattern = (
            r"(?:\b(?:Shri|Smt\.?|Kumari|Mr\.?|Mrs\.?|Ms\.?|SHRI|SMT\.?|KUMARI|MR\.?|MRS\.?|MS\.?)|"
            r"(?:श्री\.?|श्रीमती\.?|सौ\.?|कु\.?|ी\.?))[ ]+"
            r"([A-Z\u0900-\u097F][A-Za-z\u0900-\u097F]+(?:[ ]+[A-Z\u0900-\u097F][A-Za-z\u0900-\u097F]+){1,3})"
        )
        match = re.search(prefix_pattern, clean_text)
        if match:
            cleaned = cls._clean_name(match.group(1))
            if cleaned:
                return cleaned

        return None

    @classmethod
    def extract_mother_name(cls, text: str) -> Optional[str]:
        """Extracts mother's name."""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            matches = list(
                re.finditer(
                    r"\b(?:CANDIDATE['’]?S\s*MOTHER['’]?S\s*NAME|Mother['’]?s\s*Name|Mother\s*Name|माता\s*का\s*नाम|आईचे\s*नाव)\b",
                    line,
                    re.IGNORECASE,
                )
            )
            if matches:
                last_m = matches[-1]
                rem = re.sub(r"^[ /:\-–.]+", "", line[last_m.end():].strip()).strip()
                if rem:
                    cleaned = cls._clean_name(rem)
                    if cleaned:
                        return cleaned
                if i + 1 < len(lines):
                    cleaned = cls._clean_name(lines[i + 1].strip())
                    if cleaned:
                        return cleaned
        return None

    @classmethod
    def extract_father_name(cls, text: str) -> Optional[str]:
        """Extracts father's, husband's, or guardian's name."""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            matches = list(
                re.finditer(
                    r"\b(?:Father['’]?s\s*(?:/\s*(?:Guardian|Husband)['’]?s\s*)?Name|"
                    r"Father\s*Name|Guardian['’]?s\s*Name|Husband['’]?s\s*Name|"
                    r"पिता\s*(?:/\s*संरक्षक)?\s*का\s*नाम|वडिलांचे\s*नाव|S/O|D/O|W/O|C/O)\b",
                    line,
                    re.IGNORECASE,
                )
            )
            if matches:
                last_m = matches[-1]
                rem = re.sub(r"^[ /:\-–.]+", "", line[last_m.end():].strip()).strip()
                if rem:
                    cleaned = cls._clean_name(rem)
                    if cleaned:
                        return cleaned
                if i + 1 < len(lines):
                    cleaned = cls._clean_name(lines[i + 1].strip())
                    if cleaned:
                        return cleaned
        return None

    @classmethod
    def extract_dob(cls, text: str) -> Optional[str]:
        """Extracts date of birth and normalizes to ISO 'YYYY-MM-DD'."""
        labeled_patterns = [
            r"(?:Date\s*of\s*Birth|Birth\s*Date|DOB|D\.O\.B\.?|was\s+born\s+on|born\s+on|जन्म\s*(?:तिथि|तारीख|दिनांक))\s*(?:/[^\n:\d]*)?[:\-–]?\s*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})",
            r"(?:Date\s*of\s*Birth|Birth\s*Date|DOB|was\s+born\s+on|born\s+on|जन्म\s*(?:तिथि|तारीख|दिनांक))\s*(?:/[^\n:\d]*)?[:\-–]?\s*(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\s+\d{4})",
            r"(?:Year\s*of\s*Birth|YOB)\s*[:\-–]?\s*(\d{4})",
        ]
        for pat in labeled_patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                raw_val = match.group(1).strip()
                raw_val = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", raw_val, flags=re.IGNORECASE)
                if len(raw_val) == 4 and raw_val.isdigit():
                    return f"{raw_val}-01-01"
                normalized = cls.normalize_date(raw_val)
                if normalized:
                    return normalized

        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if re.search(r"\b(?:Date\s*of\s*Birth|DOB|Birth\s*Date|was\s+born\s+on|जन्म\s*(?:तिथि|तारीख|दिनांक))\b", line, re.IGNORECASE):
                m_d = re.search(r"(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})", line)
                if m_d:
                    norm = cls.normalize_date(m_d.group(1))
                    if norm:
                        return norm
                if i + 1 < len(lines):
                    m_next = re.search(r"(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})", lines[i + 1])
                    if m_next:
                        norm = cls.normalize_date(m_next.group(1))
                        if norm:
                            return norm

                m_txt = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\b", line, re.IGNORECASE)
                m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", line)
                if m_txt and m_yr:
                    day_val = int(m_txt.group(1))
                    mon_str = m_txt.group(2).lower()
                    months_map = {
                        "january": "01", "february": "02", "march": "03", "april": "04",
                        "may": "05", "june": "06", "july": "07", "august": "08",
                        "september": "09", "october": "10", "november": "11", "december": "12",
                        "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05",
                        "jun": "06", "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
                    }
                    if mon_str in months_map and 1 <= day_val <= 31:
                        return f"{m_yr.group(1)}-{months_map[mon_str]}-{day_val:02d}"
        return None

    @classmethod
    def extract_issue_date(cls, text: str) -> Optional[str]:
        """Extracts certificate issue or registration date, ignoring Government Resolution (Ref / G.R.) lines."""
        filtered_lines = [
            line for line in text.splitlines()
            if not re.match(r"^\s*Ref\b", line, re.IGNORECASE)
            and not re.search(r"\bG\.?\s*R\.?\b", line, re.IGNORECASE)
        ]
        filtered = "\n".join(filtered_lines)

        patterns = [
            r"(?:Date\s*of\s*Issue|Issue\s*Date|Issued\s*on|Date\s*of\s*Incorporation|Date\s*of\s*Udyam\s*Registration|दिनांक|िदनांक|Dated|Date)\s*[:\-–]?\s*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})",
            r"(?:Date\s*of\s*Issue|Issue\s*Date|Issued\s*on|दिनांक|िदनांक|Dated|Date)\s*[:\-–]?\s*(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\s+\d{4})",
        ]
        for pat in patterns:
            m = re.search(pat, filtered, re.IGNORECASE)
            if m:
                norm = cls.normalize_date(m.group(1))
                if norm:
                    return norm
        return None

    @classmethod
    def extract_gender(cls, text: str) -> Optional[str]:
        """Extracts gender (MALE / FEMALE / OTHER)."""
        labeled_pattern = r"(?:Gender|Sex|लिंग)\s*(?:/[^\n:]*)?[:\-–]?\s*(MALE|FEMALE|TRANSGENDER|OTHER|पुरुष|महिला|M\b|F\b)"
        match = re.search(labeled_pattern, text, re.IGNORECASE)
        if match:
            g = match.group(1).upper().strip()
            if g in ("M", "MALE") or match.group(1) == "पुरुष":
                return "MALE"
            if g in ("F", "FEMALE") or match.group(1) == "महिला":
                return "FEMALE"
            if g in ("TRANSGENDER", "OTHER"):
                return "OTHER"

        if re.search(r"\bFEMALE\b|महिला", text, re.IGNORECASE):
            return "FEMALE"
        if re.search(r"\bMALE\b|पुरुष", text, re.IGNORECASE):
            return "MALE"
        if re.search(r"\bTRANSGENDER\b", text, re.IGNORECASE):
            return "OTHER"
        return None

    @classmethod
    def extract_aadhaar_number(cls, text: str) -> Optional[str]:
        """
        Extracts Aadhaar number in UIDAI-compliant masked format 'XXXX XXXX <last4>'
        (ignores 16-digit VID). Unmasked 12-digit Aadhaar numbers are immediately masked.
        """
        cleaned_text = re.sub(r"\bVID\s*[:\-–]?\s*\d[\d\s\-]{14,22}", "", text, flags=re.IGNORECASE)
        match = re.search(r"\b(\d{4}[ \t\-]\d{4}[ \t\-](\d{4}))\b", cleaned_text)
        if match:
            return f"XXXX XXXX {match.group(2)}"

        match_cont = re.search(r"(?<!\d)(\d{8}(\d{4}))(?!\d)", cleaned_text)
        if match_cont:
            return f"XXXX XXXX {match_cont.group(2)}"

        # Masked e-Aadhaar / myAadhaar format (e.g. "XXXXXXXX6970", "XXXX XXXX 6970", "******4%6970")
        masked = re.search(
            r"(?:Aadhaar\s*(?:No\.?|Number)?|UID)\s*[:\-–]?\s*[Xx*%]{4,9}[\s\-]?\d*%?(\d{4})\b"
            r"|\b[Xx*]{4}[\s\-]?[Xx*]{4}[\s\-]?(\d{4})\b",
            cleaned_text,
            re.IGNORECASE,
        )
        if masked:
            last4 = masked.group(1) or masked.group(2)
            return f"XXXX XXXX {last4}"
        return None

    @classmethod
    def extract_pan_number(cls, text: str) -> Optional[str]:
        """Extracts 10-character alphanumeric PAN (5 letters, 4 digits, 1 letter)."""
        match = re.search(r"\b([A-Z]{5}[0-9]{4}[A-Z]{1})\b", text.upper())
        return match.group(1) if match else None

    @classmethod
    def extract_voter_id(cls, text: str) -> Optional[str]:
        """Extracts Election Commission EPIC / Voter ID number."""
        match = re.search(r"\b([A-Z]{3}[0-9]{7})\b", text.upper())
        if match:
            return match.group(1)
        legacy = re.search(r"\b([A-Z]{2}/\d{2}/\d{3}/\d{6})\b", text.upper())
        return legacy.group(1) if legacy else None

    @classmethod
    def extract_certificate_number(cls, text: str) -> Optional[str]:
        """Extracts certificate / application / barcode / serial number (English + Hindi/Marathi)."""
        patterns = [
            r"(?:Certificate\s*No\.?|Cert\.?\s*No\.?|Validity\s*(?:Certificate\s*)?No\.?|"
            r"Registration\s*No\.?|Reg\.?\s*No\.?|Barcode\s*No\.?|Bar\s*Code\s*No\.?|"
            r"Application\s*(?:ID|No\.?)|Outward\s*No\.?|Sr\.?\s*No\.?|Serial\s*No\.?|"
            r"प्रमाणपत्र\s*क्रमांक|जावक\s*क्रमांक|दस्तऐवज\s*क्रमांक|क्रमांक|मांक)"
            r"\s*[:\-–]?\s*([A-Za-z0-9][A-Za-z0-9/\-_]{3,30})",
        ]
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                val = m.group(1).strip()
                if val.lower() not in ("no", "number", "date", "dated", "issued"):
                    return val

        # Maharashtra Board Statement Serial No. (e.g. H1242093606)
        m_hsc = re.search(r"\b([HMS]\d{9,11})\b", text)
        if m_hsc:
            return m_hsc.group(1)

        return None

    # ------------------------------------------------------------------
    # Location & Address Extractors
    # ------------------------------------------------------------------

    @classmethod
    def extract_pincode(cls, text: str) -> Optional[str]:
        """Extracts 6-digit Indian Postal PIN code (skips Sol/Village hyphenated branch codes)."""
        match = re.search(r"(?:PIN(?:\s*Code)?|Pincode|Postal\s*Code)\s*[:\-–]?\s*([1-9][0-9]{5})\b", text, re.IGNORECASE)
        if match:
            return match.group(1)

        match_standalone = re.search(r"\b([1-8][0-9]{5})\b(?!\s*[-–]\s*[A-Za-z])", text)
        return match_standalone.group(1) if match_standalone else None

    @classmethod
    def extract_address_details(cls, text: str) -> dict[str, Optional[str]]:
        """Extracts address components (address text, pincode, district, state, taluka)."""
        pincode = cls.extract_pincode(text)

        state_match = re.search(rf"\b({INDIAN_STATES_REGEX})\b", text, re.IGNORECASE)
        state = None
        if state_match:
            state = re.sub(r"\s+", " ", state_match.group(1)).strip()
            if cls._has_latin(state):
                state = state.title()

        # Negative lookbehind prevents matching "Sub District: Kamptee" as District!
        district_match = re.search(
            r"(?<!Sub\s)(?<!Sub-)(?:\bDistrict\b|\bDist\.?|जिल्हा|िज\s*हा|जिला)[\s.:\-–]+"
            r"([A-Za-z\u0900-\u097F][A-Za-z\u0900-\u097F ]{1,35}?)"
            r"(?=\s*(?:\n|,|State|PIN|Pincode|Taluka|Tahsil|Tehsil|was\s+born|in\s+the\s+State|येथील|$))",
            text,
            re.IGNORECASE,
        )
        district = None
        if district_match:
            d_val = district_match.group(1).strip(" ,:-")
            district = d_val.title() if cls._has_latin(d_val) else d_val

        # Word boundary + required separator prevents "Tahsildar" / "तहसीलदार" from matching as Taluka="Dar"!
        taluka_match = re.search(
            r"(?:\bSub[\-\s]?District\b|\bTaluka\b|\bTahsil\b|\bTehsil\b|\bBlock\b|\bMandal\b|तहसील|तालुका)[\s:\-–]+"
            r"([A-Za-z\u0900-\u097F][A-Za-z\u0900-\u097F ]{1,35}?)"
            r"(?=\s*(?:\n|,|District|Dist|State|PIN|Pincode|$))",
            text,
            re.IGNORECASE,
        )
        taluka = None
        if taluka_match:
            t_val = taluka_match.group(1).strip(" ,:-")
            taluka = t_val.title() if cls._has_latin(t_val) else t_val

        # Labeled multiline Address or Domicile "R/O ..." or Marathi "राहणार ..."
        address_text = None
        m_multiline_addr = re.search(
            r"(?:Permanent\s*Address|Correspondence\s*Address|Billing\s*Address|Registered\s*Address|"
            r"Official\s*Address|Address|पता)\s*[:\-–]\s*(?:\n\s*)?"
            r"(.+?)(?=\n\s*(?:Mobile|Phone|Email|VID|Details\s+as\s+on|Certificate|Result|\d{4}\s\d{4}\s\d{4}|$))",
            text,
            re.IGNORECASE | re.DOTALL,
        )
        if m_multiline_addr:
            cand = re.sub(r"\s+", " ", m_multiline_addr.group(1)).strip(" ,:-")
            if len(cand) >= 5:
                address_text = cand

        if not address_text:
            m_ro = re.search(
                r"(?:\bR/O\b|Resident\s*of|Residing\s*at|राहणार|रहिवासी)\s*[:\-–]?\s*"
                r"([A-Za-z0-9\u0900-\u097F ,.\-/()]{5,180}?)"
                r"(?=\s*(?:was\s+born|in\s+the\s+State|येथील|\n\s*(?:PIN|Mobile|Result|$)|$))",
                text,
                re.IGNORECASE,
            )
            if m_ro:
                address_text = re.sub(r"\s+", " ", m_ro.group(1)).strip(" ,:-")

        return {
            "address": address_text,
            "pincode": pincode,
            "district": district,
            "state": state,
            "taluka": taluka,
        }

    # ------------------------------------------------------------------
    # Education Extractors (CBSE, State Board, University Grade Sheet, Bonafide)
    # ------------------------------------------------------------------

    @classmethod
    def extract_roll_number(cls, text: str) -> Optional[str]:
        """Extracts roll number, seat number, PRN, GR No., or enrollment number."""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            matches = list(
                re.finditer(
                    r"\b(?:[sS][iIlL1][lL1]\s*No\.?|Roll\s*No\.?|Roll\s*Number|RollNo\.?|"
                    r"अनुक्रमांक|Seat\s*No\.?|Seat\s*Number|G\.?R\.?\s*No\.?|PRN|"
                    r"Enrollment\s*No\.?|Enrolment\s*No\.?|Registration\s*No\.?|Student\s*ID)\b",
                    line,
                    re.IGNORECASE,
                )
            )
            if matches:
                last_m = matches[-1]
                rem = re.sub(r"^[ /:\-–.]+", "", line[last_m.end():].strip()).strip()
                m_num = re.search(r"\b([A-Za-z0-9\-]{4,20})\b", rem)
                if m_num and m_num.group(1).lower() not in ("no", "number", "roll", "seat", "date", "card"):
                    return m_num.group(1)
                if i + 1 < len(lines):
                    next_l = lines[i + 1].strip()
                    m_next = re.search(r"^\b([A-Za-z0-9\-]{4,20})\b", next_l)
                    if m_next and m_next.group(1).lower() not in ("mother", "father", "date", "school"):
                        return m_next.group(1)
        return None

    @classmethod
    def extract_school_details(cls, text: str) -> tuple[Optional[str], Optional[str]]:
        """Extracts school/college/board name and optional school code."""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for i, l in enumerate(lines):
            if re.search(r"\b(?:EXAMINATION|EXAM|BOARD|CERTIFICATE)\b", l, re.IGNORECASE):
                continue

            m_code = re.search(r"^\s*\[?\s*\(?\s*(\d{4,6})\s*\)?\s*\]?\s*[-–]\s*([A-Za-z0-9\s\.\,\'\-]+)", l)
            if m_code:
                code = m_code.group(1).strip()
                name = m_code.group(2).strip()
                name = re.sub(r"\s+(?:MR|SUB|SUBJECT|ROLL|MARKS|CODE).*", "", name, flags=re.IGNORECASE).strip()
                return name, code

            m_lbl = re.search(r"^\s*(?:(?:विद्यालय|School|Institution|College|University)\s*(?:[/:\-–]\s*)?)+\s*(.*)$", l, re.IGNORECASE)
            if m_lbl:
                rem = m_lbl.group(1).strip()
                target_line = rem if rem else (lines[i + 1] if i + 1 < len(lines) else "")
                m_subcode = re.search(r"^\s*\[?\s*\(?\s*(\d{4,6})\s*\)?\s*\]?\s*[-–]\s*(.+)$", target_line)
                if m_subcode:
                    code = m_subcode.group(1).strip()
                    name = m_subcode.group(2).strip()
                    name = re.sub(r"\s+(?:SUB|SUBJECT|ROLL|MARKS|CODE).*", "", name, flags=re.IGNORECASE).strip()
                    return name, code
                elif target_line and len(target_line) >= 4:
                    name = target_line.strip()
                    name = re.sub(r"\s+(?:SUB|SUBJECT|ROLL|MARKS|CODE).*", "", name, flags=re.IGNORECASE).strip()
                    return name, None

        inst = cls.extract_institution_name(text)
        return inst, None

    @classmethod
    def extract_examination_info(cls, text: str) -> dict[str, Any]:
        """Extracts examination name, examination year, and identifiable course."""
        exam_patterns = [
            r"\b((?:ALL\s*INDIA\s*)?SECONDARY\s*SCHOOL\s*EXAMINATION(?:\s*,\s*20\d{2})?)\b",
            r"\b((?:ALL\s*INDIA\s*)?SENIOR\s*SCHOOL\s*CERTIFICATE\s*EXAMINATION(?:\s*,\s*20\d{2})?)\b",
            r"\b(HIGHER\s*SECONDARY\s*(?:CERTIFICATE\s*)?EXAMINATION(?:\s*,\s*20\d{2})?)\b",
            r"\b(SECONDARY\s*SCHOOL\s*CERTIFICATE(?:\s*,\s*20\d{2})?)\b",
            r"\b((?:FIRST|SECOND|THIRD|FINAL)\s*YEAR\s*(?:B\.TECH|B\.E\.|B\.SC|B\.COM|B\.A\.|DIPLOMA)[^\n]{0,40})\b",
            r"\b(SEMESTER\s*[IVX1-8]{1,4}\s*EXAMINATION[^\n]{0,40})\b",
        ]
        exam_name = None
        for pat in exam_patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                exam_name = re.sub(r"\s+", " ", m.group(1).strip()).upper()
                break

        exam_year = None
        if exam_name:
            m_yr = re.search(r"20\d{2}", exam_name)
            if m_yr:
                exam_year = int(m_yr.group(0))

        if not exam_year:
            m_yr2 = re.search(
                r"(?:Year\s*of\s*Examination|Examination\s*Year|Exam\s*Year|Month\s*&\s*Year\s*Of\s*Exam)"
                r"\s*[:\-–]?\s*(?:[A-Za-z]{3,9}\s+)?(20\d{2})",
                text,
                re.IGNORECASE,
            )
            if m_yr2:
                exam_year = int(m_yr2.group(1))

        # Maharashtra SSC/HSC month-year: "FEBRUARY-24", "MARCH-2024"
        if not exam_year:
            m_mh = re.search(
                r"\b(?:JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|OCTOBER|NOVEMBER)\s*[-–/]\s*(20\d{2}|\d{2})\b",
                text,
                re.IGNORECASE,
            )
            if m_mh:
                yr_str = m_mh.group(1)
                exam_year = int(yr_str) if len(yr_str) == 4 else int("20" + yr_str)

        course = None
        if exam_name:
            if "SECONDARY SCHOOL" in exam_name and "HIGHER" not in exam_name:
                course = "Secondary School Examination (Class X)"
            elif "SENIOR SCHOOL" in exam_name:
                course = "Senior School Certificate Examination (Class XII)"
            elif "HIGHER SECONDARY" in exam_name:
                course = "Higher Secondary Certificate (Class XII)"
            else:
                course = cls.extract_course(text) or exam_name.title()
        else:
            course = cls.extract_course(text)

        return {
            "examination_name": exam_name,
            "examination_year": exam_year,
            "course": course,
        }

    @classmethod
    def extract_overall_result(cls, text: str) -> Optional[str]:
        """Extracts overall exam result (PASS / FAIL / COMPARTMENT / QUALIFIED / ATKT)."""
        m = re.search(
            r"(?:(?:Cumulative\s+)?Result(?:\s*Status)?|परिणाम)\s*[:\-–]?\s*"
            r"[|]?\s*(PASS|FAIL|COMPARTMENT|QUALIFIED|PASSED|ATKT|pags|pacs|paas)",
            text,
            re.IGNORECASE,
        )
        if m:
            res = m.group(1).upper()
            if res in ("PAGS", "PACS", "PAAS", "PASSED"):
                return "PASS"
            return res
        return None

    @classmethod
    def extract_subject_wise_marks(cls, text: str) -> list[dict[str, Any]]:
        """
        Extracts structured subject-wise marks or grades across:
        1. CBSE / State marksheets with table headers.
        2. Maharashtra State Board SSC/HSC marksheets (rows with Max Marks | Obtained | Words).
        3. University / Autonomous College Grade Sheets (course code + course title + grade).
        """
        word_num_tokens = {
            "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
            "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
            "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "and",
        }

        subjects: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        # ------------------------------------------------------------------
        # Strategy A: Maharashtra State Board HSC / SSC rows (with/without header)
        # Format: [01 / (40 / D9] SUBJECT [ENG/MAR/HIN] | 100 | 070 | SEVENTY
        # or grade rows: 31 ENV. EDU. & WATER SECURITY ENG - A
        # ------------------------------------------------------------------
        mh_row_re = re.compile(
            r"^\s*[\(\)\[\]]*\s*([A-Z0-9]{2})?\s*([A-Z][A-Za-z0-9\s&\.\-/]{3,45}?)"
            r"(?:\s+(?:ENG|MAR|HIN))?\s*\|\s*(050|100|150|200)\s*\|\s*(\d{2,3})\b"
        )
        mh_grade_re = re.compile(
            r"^\s*[\(\)\[\]]*\s*(\d{2})\s+([A-Z][A-Za-z0-9\s&\.\-/]{4,45}?)\s+(?:ENG|MAR|HIN)\s*[-–]\s*([A-E][12\+]?)\b"
        )
        for line in text.splitlines():
            clean_l = line.strip()
            # OCR can preserve a Maharashtra marksheet table as pipe-separated columns:
            # "01ENGLISH | ENG | 100 | 065 | SIXTYFIVE".
            columns = [part.strip() for part in clean_l.split("|")]
            if len(columns) >= 4:
                numeric_columns = [
                    (idx, int(part))
                    for idx, part in enumerate(columns)
                    if re.fullmatch(r"\d{2,3}", part)
                ]
                if len(numeric_columns) >= 2:
                    code = None
                    subject_name = columns[0]
                    code_match = re.match(r"^((?:\d[A-Z]|[A-Z]\d|\d{2}))\s*([A-Z].+)$", subject_name, re.IGNORECASE)
                    if code_match:
                        code, subject_name = code_match.group(1), code_match.group(2)
                    max_m, obtained_m = numeric_columns[-2][1], numeric_columns[-1][1]
                    if max_m in (50, 100, 150, 200) and obtained_m <= max_m and len(subject_name) >= 3:
                        name = re.sub(r"\s+", " ", subject_name.replace("&", " & ")).strip()
                        key = name.upper()
                        if key not in seen_names:
                            seen_names.add(key)
                            subjects.append({
                                "subject_code": code,
                                "subject_name": name,
                                "theory_marks": None,
                                "practical_marks": None,
                                "max_marks": max_m,
                                "total_marks": obtained_m,
                                "grade": None,
                            })
                    continue

            m_row = mh_row_re.match(clean_l)
            if m_row:
                code = m_row.group(1)
                name = re.sub(r"\s+(?:ENG|MAR|HIN)$", "", m_row.group(2).strip()).strip()
                max_m = int(m_row.group(3))
                obt_m = int(m_row.group(4))
                if len(name) >= 3 and obt_m <= max_m:
                    key = name.upper()
                    if key not in seen_names:
                        seen_names.add(key)
                        subjects.append({
                            "subject_code": code,
                            "subject_name": name,
                            "theory_marks": None,
                            "practical_marks": None,
                            "max_marks": max_m,
                            "total_marks": obt_m,
                            "grade": None,
                        })
                continue

            m_grd = mh_grade_re.match(clean_l)
            if m_grd:
                code = m_grd.group(1)
                name = m_grd.group(2).strip()
                grade = m_grd.group(3).upper()
                key = name.upper()
                if key not in seen_names:
                    seen_names.add(key)
                    subjects.append({
                        "subject_code": code,
                        "subject_name": name,
                        "theory_marks": None,
                        "practical_marks": None,
                        "max_marks": None,
                        "total_marks": None,
                        "grade": grade,
                    })

        if subjects:
            return subjects

        # ------------------------------------------------------------------
        # Strategy B: Standard CBSE / State Marksheet with SUBJECT header
        # ------------------------------------------------------------------
        m_start = re.search(r"\b(?:SUBJECT|SUBJECTS|SUB\s*CODE|विषय)\b[^\n]*\n", text, re.IGNORECASE)
        if m_start:
            sub_text = text[m_start.end():]
            m_end = re.search(
                r"(?:\n\s*|\b)(?:Result|परिणाम|Grand\s*Total|Total\s*Marks|Percentage|SGPA|CGPA|Date\s*of\s*Declaration|Controller\s*of|Note\s*:|Disclaimer|Abbreviation)",
                sub_text,
                re.IGNORECASE,
            )
            if m_end:
                sub_text = sub_text[:m_end.start()]

            for line in (l.strip() for l in sub_text.splitlines() if l.strip()):
                if not re.search(r"\b\d{2,3}\b", line):
                    continue
                if re.search(r"\b(?:MARKS\s*OBTAINED|THEORY|PRAC|PRACTICAL|GRADE|MAX\s*MARKS|POSITIONAL|TOTAL\s*TOTAL)\b", line, re.IGNORECASE):
                    continue

                raw_clean = re.sub(r"^[\|\s]+|[\|\s]+$", "", line)

                grade = None
                g_m = re.search(r"\b([A-E][1-2tTzZ\+]?|[OSFP])\b\s*\|?$", raw_clean)
                if g_m:
                    g_cand = g_m.group(1).upper()
                    if g_cand == "AT":
                        grade = "A1"
                    elif g_cand == "AZ":
                        grade = "A2"
                    elif g_cand in ("A1", "A2", "B1", "B2", "C1", "C2", "D1", "D2", "E1", "E2", "A", "A+", "B", "B+", "C", "D", "E", "O", "S", "F", "P"):
                        grade = g_cand
                    raw_clean = raw_clean[:g_m.start()].strip()

                tokens = raw_clean.replace("|", " ").split()
                while tokens and tokens[-1].lower() in word_num_tokens:
                    tokens.pop()

                marks_tokens: list[int] = []
                while tokens and re.match(r"^\d{1,3}\.?$", tokens[-1]):
                    num_str = re.sub(r"[^\d]", "", tokens.pop())
                    if num_str:
                        marks_tokens.insert(0, int(num_str))
                        if len(marks_tokens) == 3:
                            break

                sub_code = None
                if tokens and re.match(r"^[A-Za-z]{0,4}\d{2,4}\.?$", tokens[0]):
                    sub_code = tokens.pop(0).rstrip(".")

                subj_name = " ".join(tokens).strip()
                subj_name = re.sub(r"^[^\w]+|[^\w]+$", "", subj_name)
                subj_name = re.sub(r"\b(?:THEORY|PRACTICAL|MARKS)\b", "", subj_name, flags=re.IGNORECASE).strip()

                if not subj_name or len(subj_name) < 2 or not marks_tokens:
                    continue

                theory_marks = None
                practical_marks = None
                total_marks = None
                if len(marks_tokens) == 1:
                    total_marks = marks_tokens[0]
                elif len(marks_tokens) == 2:
                    theory_marks = marks_tokens[0]
                    total_marks = marks_tokens[1]
                elif len(marks_tokens) >= 3:
                    theory_marks = marks_tokens[0]
                    practical_marks = marks_tokens[1]
                    total_marks = marks_tokens[2]

                subjects.append({
                    "subject_code": sub_code,
                    "subject_name": subj_name,
                    "theory_marks": theory_marks,
                    "practical_marks": practical_marks,
                    "total_marks": total_marks,
                    "grade": grade,
                })

        if subjects:
            return subjects

        # ------------------------------------------------------------------
        # Strategy C: College / University Grade Sheets (Course Code + Course Title + Grades)
        # ------------------------------------------------------------------
        # 1. Inline course code rows: e.g. "| 3 HS1027 | INDUCTION TRAINING" or "CS1012 Web Development 3 A+"
        inline_course_re = re.compile(
            r"^\s*[\|\s]*(?:\d{1,2}\s+)?([A-Z]{2,4}\d{3,4})\s*[_—\|\s]+\s*([A-Za-z][A-Za-z0-9\s&\-,/()]{3,70})"
        )
        # 2. Course Title block rows after "Course Title ...": e.g. "ENVIRONMENTAL SCIENCE | o | P"
        grade_line_re = re.compile(
            r"^([A-Za-z][A-Za-z0-9\s&\-,/]{4,65}?)\s*(?:\|\s*[oO0-5]\s*)?(?:\|\s*|\s+)([OA]\+?|B\+?|C|D|P|F|AB)\s*\|?$"
        )

        raw_lines = [l.strip() for l in text.splitlines() if l.strip()]
        in_course_title_block = False
        collected_codes: list[str] = []
        title_entries: list[dict[str, Any]] = []

        for line in raw_lines:
            # Collect standalone course codes (OCR column dump e.g. "CS1012", "ML1014")
            m_only_code = re.match(r"^(?:\d{1,2}\s+|\|\s*)?([A-Z]{2,4}\d{3,4})$", line)
            if m_only_code:
                collected_codes.append(m_only_code.group(1))
                continue

            m_inline = inline_course_re.match(line)
            if m_inline:
                c_code = m_inline.group(1).strip()
                c_rest = m_inline.group(2).strip(" -|_—")
                grade = None
                m_g = re.search(r"\s+([OA]\+?|B\+?|C|D|P|F|AB)$", c_rest)
                if m_g and len(c_rest[:m_g.start()].strip()) >= 4:
                    grade = m_g.group(1)
                    c_rest = c_rest[:m_g.start()].strip(" -|")
                if len(c_rest) >= 4 and c_rest.upper() not in seen_names:
                    seen_names.add(c_rest.upper())
                    subjects.append({
                        "subject_code": c_code,
                        "subject_name": c_rest,
                        "theory_marks": None,
                        "practical_marks": None,
                        "total_marks": None,
                        "grade": grade,
                    })
                continue

            if re.search(r"\bCourse\s*Title\b", line, re.IGNORECASE):
                in_course_title_block = True
                continue
            if in_course_title_block and re.search(r"\b(?:Current\s*Semester|Credits\s*Registered|Cumulative|Controller)\b", line, re.IGNORECASE):
                in_course_title_block = False
                continue

            if in_course_title_block:
                # Filter out standalone OCR grade noise like "A+", "Art", "A"
                if len(line) <= 5 or re.match(r"^[A-Za-z\+|/\s]{1,6}$", line):
                    continue
                m_gl = grade_line_re.match(line)
                if m_gl:
                    t_name = m_gl.group(1).strip(" -|")
                    t_grade = m_gl.group(2).upper()
                else:
                    t_name = re.sub(r"[\|\s]+$", "", line).strip()
                    t_grade = None
                if len(t_name) >= 4 and t_name.upper() not in seen_names:
                    seen_names.add(t_name.upper())
                    title_entries.append({
                        "subject_code": None,
                        "subject_name": t_name,
                        "theory_marks": None,
                        "practical_marks": None,
                        "total_marks": None,
                        "grade": t_grade,
                    })

        # Merge collected standalone codes with title_entries if counts align or sequentially
        for idx, entry in enumerate(title_entries):
            if idx < len(collected_codes) and not entry["subject_code"]:
                entry["subject_code"] = collected_codes[idx]
            subjects.append(entry)

        return subjects

    @classmethod
    def extract_institution_name(cls, text: str) -> Optional[str]:
        """Extracts school, college, university, or divisional board name cleanly."""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        filtered_lines = [
            line for line in lines
            if not re.search(r"\b(?:EXAMINATION|EXAM|BOARD|CERTIFICATE)\b", line, re.IGNORECASE)
        ]
        filtered_text = "\n".join(filtered_lines)

        # 1. Bonafide narrative: "bonafide student of <Institution>"
        bonafide = re.search(
            r"(?:bonafide\s+student\s+of|studying\s+in|enrolled\s+at)\s+([A-Za-z0-9 ,.\-&]{4,90}?)"
            r"(?:\s*(?:studying\s+in|for\s+the|during|,|\n|$))",
            filtered_text,
            re.IGNORECASE,
        )
        if bonafide:
            cand = bonafide.group(1).strip(" ,.")
            if len(cand) >= 4:
                return cand

        # 2. Explicit separator label ("Institution: ...")
        labeled = re.search(
            r"(?:Name\s*of\s*(?:the\s*)?(?:Institution|School|College|University)|Institution|School|College|University)"
            r"\s*[:\-–]\s*([A-Za-z0-9 ,.\-&]{4,90}?)(?:\n|$|Course|Exam|Roll|Branch|Seat)",
            filtered_text,
            re.IGNORECASE,
        )
        if labeled:
            candidate = labeled.group(1).strip()
            if len(candidate) >= 4 and not candidate.lower().startswith("name"):
                return candidate

        # 3. Line-restricted institution suffix (uses spaces only, never captures across \n!)
        for line in filtered_lines:
            # Remove possessive Trust line prefix noise if needed
            clean_line = re.sub(r"^(?:Bansilal.*?Trust's\s*)", "", line, flags=re.IGNORECASE).strip()
            match = re.search(
                r"\b([A-Za-z][A-Za-z ,.&]{3,75}(?:College\s+of\s+[A-Za-z ]+|High\s+School|Public\s+School|"
                r"Institute\s+of\s+Technology|Technological\s+University(?:\s+[A-Za-z]+)?|"
                r"University|Polytechnic|Junior\s+College|Kindergarten|Vidyalaya|Academy)(?:\s*,\s*[A-Za-z]+)?)\b",
                clean_line,
                re.IGNORECASE,
            )
            if match:
                return match.group(1).strip(" ,.")

        # 4. State Board / Divisional Board fallback (e.g. Maharashtra HSC marksheet)
        m_board = re.search(r"\b([A-Z]+\s+DIVISIONAL\s+BOARD)\b", text)
        if m_board:
            return m_board.group(1).strip()

        return None

    @classmethod
    def extract_course(cls, text: str) -> Optional[str]:
        """Extracts educational course, class, or degree safely."""
        labeled = re.search(
            r"(?:Course(?:\s*Name)?|Degree|Programme|Program|Standard|Class|Branch|Stream)\s*[:\-–]\s*"
            r"([A-Za-z0-9 ,.\-/()]{2,80}?)(?:\n|$|Roll|Seat|Year|Percentage|Grade|Semester)",
            text,
            re.IGNORECASE,
        )
        if labeled:
            candidate = labeled.group(1).strip(" ,.")
            if len(candidate) >= 2 and not candidate.lower().startswith(("code", "name")):
                return candidate

        courses = [
            "Secondary School Certificate", "Higher Secondary Certificate", "SSC", "HSC",
            "B.Tech", "B.E.", "B.Sc", "B.Com", "B.A.", "BCA", "BBA", "B.Pharm", "MBBS", "LLB",
            "M.Tech", "M.E.", "M.Sc", "M.Com", "M.A.", "MCA", "MBA",
            "Diploma in Engineering", "Computer Engineering", "Information Technology",
            "Mechanical Engineering", "Civil Engineering", "Electrical Engineering",
            "BACHELOR OF TECHNOLOGY",
        ]
        for course in courses:
            if re.search(r"\b" + re.escape(course) + r"\b", text, re.IGNORECASE):
                return course
        return None

    @classmethod
    def extract_academic_year(cls, text: str) -> Optional[Any]:
        """Extracts academic year (e.g. '2023-2024' or 2024)."""
        labeled_span = re.search(r"(?:Academic\s*Year)\s*[:\-–]?\s*(20\d{2}\s*[-–/]\s*(?:20)?\d{2})\b", text, re.IGNORECASE)
        if labeled_span:
            return re.sub(r"\s+", "", labeled_span.group(1))

        labeled = re.search(r"(?:Passing\s*Year|Year\s*of\s*Passing|Academic\s*Year)\s*[:\-–]?\s*(20\d{2}|19\d{2})\b", text, re.IGNORECASE)
        if labeled:
            try:
                return int(labeled.group(1))
            except ValueError:
                pass
        return None

    @classmethod
    def extract_year_of_study(cls, text: str) -> Optional[str]:
        """Extracts year of study or semester for bonafide/semester marksheets."""
        m = re.search(
            r"\b(?:studying\s+in|Year\s*of\s*Study|Current\s*Year|Class|Semester)\s*[:\-–]?\s*"
            r"((?:First|Second|Third|Fourth|Final|1st|2nd|3rd|4th)\s*Year|Sem(?:ester)?\s*[IVX1-8]{1,4}|Class\s*(?:X|XI|XII|10|11|12))\b",
            text,
            re.IGNORECASE,
        )
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
        m2 = re.search(r"\b((?:First|Second|Third|Fourth)\s*Year|Semester\s*[IVX1-8]{1,4})\b", text, re.IGNORECASE)
        return re.sub(r"\s+", " ", m2.group(1)).strip() if m2 else None

    @classmethod
    def extract_percentage(cls, text: str, subjects: Optional[list[dict[str, Any]]] = None) -> Optional[float]:
        """Extracts marks percentage or derives it from explicit 'Total: X / Y' or scored max_marks rows."""
        patterns = [
            r"(?:Percentage|Aggregate(?:\s*Percentage)?|Percent|Percentage\s*of\s*Marks)\s*[:\-–]?\s*[|]?\s*(\d{1,3}(?:\.\d{1,2})?)\s*%?",
            r"\b(\d{1,2}\.\d{1,2})\s*%",
        ]
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                try:
                    val = float(match.group(1))
                    if 10.0 <= val <= 100.0:
                        return val
                except ValueError:
                    continue

        m_ratio = re.search(
            r"(?:Grand\s*Total|Total\s*(?:Marks)?(?:\s*Obtained)?)\s*[:\-–]?\s*(\d{2,4})\s*(?:/|out\s*of)\s*(\d{2,4})\b",
            text,
            re.IGNORECASE,
        )
        if m_ratio:
            try:
                obt, max_m = float(m_ratio.group(1)), float(m_ratio.group(2))
                if 0 < obt <= max_m and max_m >= 100:
                    return round((obt / max_m) * 100.0, 2)
            except ValueError:
                pass

        # Sum explicit max_marks & total_marks (e.g. Maharashtra HSC 100/200 max marks)
        if subjects:
            scored = [s for s in subjects if s.get("max_marks") and s.get("total_marks") is not None]
            if len(scored) >= 3:
                tot_obt = sum(int(s["total_marks"]) for s in scored)
                tot_max = sum(int(s["max_marks"]) for s in scored)
                if tot_max > 0 and tot_obt <= tot_max:
                    return round((tot_obt / tot_max) * 100.0, 2)

        return None

    @classmethod
    def extract_gpa(cls, text: str) -> tuple[Optional[float], Optional[float]]:
        """Extracts explicit CGPA and SGPA (inline or tabular column header)."""
        cgpa = None
        sgpa = None
        m_c = re.search(r"\bCGPA\s*[:\-–]?\s*(\d{1,2}\.\d{1,2})\b", text, re.IGNORECASE)
        if m_c:
            val = float(m_c.group(1))
            if 0.0 <= val <= 10.0:
                cgpa = val

        m_s = re.search(r"\bSGPA\s*[:\-–]?\s*(\d{1,2}\.\d{1,2})\b", text, re.IGNORECASE)
        if m_s:
            val = float(m_s.group(1))
            if 0.0 <= val <= 10.0:
                sgpa = val

        # Tabular multiline header fallback (e.g. "Credits Earned ] CGPA |\nSS\n20 | 9.10 |")
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if cgpa is None and re.search(r"\bCGPA\b", line, re.IGNORECASE):
                for offset in range(1, 5):
                    if i + offset < len(lines):
                        m_val = re.search(r"\b(\d\.\d{2})\b", lines[i + offset])
                        if m_val:
                            v = float(m_val.group(1))
                            if 0.0 <= v <= 10.0:
                                cgpa = v
                                break
            if sgpa is None and re.search(r"\bSGPA\b", line, re.IGNORECASE):
                for offset in range(1, 5):
                    if i + offset < len(lines):
                        m_val = re.search(r"\b(\d\.\d{2})\b", lines[i + offset])
                        if m_val:
                            v = float(m_val.group(1))
                            if 0.0 <= v <= 10.0:
                                sgpa = v
                                break

        return cgpa, sgpa

    # ------------------------------------------------------------------
    # Income, Poverty & Authority Extractors (English, Hindi & Marathi)
    # ------------------------------------------------------------------

    @classmethod
    def extract_annual_income(cls, text: str) -> Optional[float]:
        """Extracts annual income from inline text or Marathi/Hindi table headers."""
        patterns = [
            r"(?:Annual\s*(?:Family\s*)?Income|Family\s*Income|Total\s*(?:Annual\s*)?Income|Annual\s*Gross\s*Income|"
            r"वार्षिक\s*उत्पन्न|वार्षिक\s*आय|कुल\s*वार्षिक\s*आय|वा\s*षक\s*उ\s*प\s*न)"
            r"(?:\s*\([^)]*\))?\s*[:\-–]?\s*(?:Rs\.?|INR|₹)?\s*([0-9,]+(?:\.\d{1,2})?)",
            r"(?:annual\s*(?:family\s*)?income[^\n\d]{0,60}?)(?:Rs\.?|INR|₹)\s*([0-9,]+(?:\.\d{1,2})?)",
            r"(?:Rs\.?|INR|₹)\s*([0-9,]+(?:\.\d{1,2})?)\s*(?:/-)?\s*(?:\([^)]*\)\s*)?(?:per\s*annum|p\.a\.|annual|per\s*year|for\s*the\s*financial)",
            r"(?:Income\s*of\s*Rs\.?)\s*([0-9,]+(?:\.\d{1,2})?)",
        ]
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                raw_num = match.group(1).replace(",", "").strip()
                try:
                    val = float(raw_num)
                    if 1000 <= val <= 100000000:
                        return val
                except ValueError:
                    continue

        # Some Maharashtra income certificates place the financial year and
        # annual amount in adjacent cells on one OCR line (e.g. "2025-2026 | 80,000").
        # OCR often misses the Marathi column heading, so use this constrained
        # table pattern only after the labelled income patterns above fail.
        for line in text.splitlines():
            if re.search(r"20\d{2}\s*[-–/]\s*(?:20)?\d{2}", line):
                amount_match = re.search(
                    r"20\d{2}\s*[-–/]\s*(?:20)?\d{2}\s*[|¦]\s*(?:Rs\.?|INR|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
                    line,
                    re.IGNORECASE,
                )
                if amount_match:
                    try:
                        value = float(amount_match.group(1).replace(",", ""))
                        if 1000 <= value <= 100000000:
                            return value
                    except ValueError:
                        pass

        # Multiline Marathi / Hindi / English income table fallback:
        # e.g. "वा षक उ प न (₹)\nअ री ( पये)\n2024 - 2025\n80,000"
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if re.search(r"(?:Annual\s*(?:Family\s*)?Income|वार्षिक\s*उत्पन्न|वार्षिक\s*आय|वा\s*षक\s*उ\s*प\s*न)", line, re.IGNORECASE):
                for offset in range(1, 6):
                    if i + offset >= len(lines):
                        break
                    cand_line = lines[i + offset]
                    # Skip financial year lines like "2024 - 2025" or "2024-25"
                    if re.search(r"20\d{2}\s*[-–/]\s*(?:20)?\d{2}", cand_line):
                        continue
                    m_num = re.search(r"(?:Rs\.?|INR|₹)?\s*(\d{1,3}(?:,\d{2,3})+|\d{4,8})(?:\s*/-)?\b", cand_line)
                    if m_num:
                        raw_num = m_num.group(1).replace(",", "")
                        try:
                            val = float(raw_num)
                            if 1000 <= val <= 100000000:
                                return val
                        except ValueError:
                            continue
        return None

    @classmethod
    def extract_financial_year(cls, text: str) -> Optional[str]:
        """Extracts financial year (e.g. '2023-2024' or '2023-24')."""
        match = re.search(
            r"(?:Financial\s*Year|F\.?Y\.?|Year\s*of\s*Issue|वर्ष|वष)\s*[:\-–]?\s*(20\d{2}\s*[-–/]\s*(?:20)?\d{2})",
            text,
            re.IGNORECASE,
        )
        if match:
            return re.sub(r"\s+", "", match.group(1))

        match_standalone = re.search(r"\b(20\d{2}\s*[-–/]\s*(?:20)?\d{2})\b", text)
        return re.sub(r"\s+", "", match_standalone.group(1)) if match_standalone else None

    @classmethod
    def extract_issuing_authority(cls, text: str) -> Optional[str]:
        """Extracts government or institutional issuing authority (English, Hindi & Marathi)."""
        labeled = re.search(
            r"(?:Issuing\s*Authority|Competent\s*Authority|Issued\s*by|Designation\s*of\s*Officer)\s*[:\-–]?\s*"
            r"([A-Za-z\u0900-\u097F ,\.\-()]+?)(?:\n|$)",
            text,
            re.IGNORECASE,
        )
        if labeled:
            auth = labeled.group(1).strip(" )")
            if 3 <= len(auth) <= 80 and "authorities in the state" not in auth.lower():
                return auth

        # Check specific MahaOnline / Hindi / Marathi designation lines
        for line in text.splitlines():
            s = line.strip()
            if re.search(r"(?:तहसीलदार|नायब\s*तहसीलदार|उपविभागीय\s*अधिकारी|जिल्हाधिकारी)", s):
                if len(s) <= 70:
                    return s

        authorities = [
            "Tahsildar", "Tehsildar", "Naib Tahsildar", "Sub-Divisional Officer", "Sub Divisional Officer",
            "Sub-Divisional Magistrate", "Sub Divisional Magistrate", "SDM", "Revenue Officer",
            "District Magistrate", "District Collector", "Executive Magistrate", "Caste Scrutiny Committee",
            "Medical Board", "Civil Surgeon", "Chief Medical Officer", "Competent Authority",
            "Principal", "Registrar", "Dean", "Headmaster",
        ]
        for auth in authorities:
            if re.search(r"\b" + re.escape(auth) + r"\b", text, re.IGNORECASE):
                return auth

        m_dig = re.search(r"Digitally\s+Signed\s+by\s*[:\-–]?\s*\n?\s*([A-Z][A-Za-z.\s]{3,50})", text)
        if m_dig:
            return m_dig.group(1).strip()

        return None

    @classmethod
    def extract_bpl_ration_details(cls, text: str) -> dict[str, Any]:
        """Extracts BPL / Ration card specific fields."""
        num_m = re.search(
            r"(?:Ration\s*Card\s*No\.?|BPL\s*(?:Card\s*)?No\.?|Card\s*No\.?|RC\s*No\.?|शिधापत्रिका\s*क्रमांक)\s*[:\-–]?\s*([A-Za-z0-9\-/]{6,22})",
            text,
            re.IGNORECASE,
        )
        card_num = num_m.group(1).strip() if num_m else None

        card_type = None
        poverty_cat = None
        if re.search(r"\b(?:AAY|Antyodaya\s*Anna\s*Yojana)\b", text, re.IGNORECASE):
            card_type = "AAY"
            poverty_cat = "AAY"
        elif re.search(r"\b(?:BPL|Below\s*Poverty\s*Line)\b", text, re.IGNORECASE):
            card_type = "BPL"
            poverty_cat = "BPL"
        elif re.search(r"\b(?:PHH|Priority\s*Household)\b", text, re.IGNORECASE):
            card_type = "PHH"
            poverty_cat = "BPL"
        elif re.search(r"\b(?:APL|Above\s*Poverty\s*Line)\b", text, re.IGNORECASE):
            card_type = "APL"
            poverty_cat = "APL"

        fam_m = re.search(r"(?:Family\s*Members|Total\s*Members|No\.?\s*of\s*Members|Units|एकूण\s*सदस्य)\s*[:\-–]?\s*(\d{1,2})\b", text, re.IGNORECASE)
        fam_count = int(fam_m.group(1)) if fam_m else None

        return {
            "ration_card_number": card_num,
            "card_type": card_type,
            "poverty_category": poverty_cat,
            "family_members_count": fam_count,
        }

    # ------------------------------------------------------------------
    # Caste, Disability, Bank, Land, Udyam Extractors
    # ------------------------------------------------------------------

    @classmethod
    def extract_caste_details(cls, text: str) -> dict[str, Optional[str]]:
        """Extracts social category, caste name, and validity number."""
        social_category = None
        cat_patterns = [
            ("VJNT", r"\b(?:VJNT|Vimukta\s*Jati|Nomadic\s*Tribes?|NT[\-\s]?[ABCD]?|DT[\-\s]?VJ)\b|विमुक्त\s*जाती|भटक्या\s*जमाती"),
            ("SBC", r"\b(?:SBC|Special\s*Backward\s*Class)\b|विशेष\s*मागास\s*प्रवर्ग"),
            ("OBC", r"\b(?:OBC|Other\s*Backward\s*Class(?:es)?)\b|इतर\s*मागास\s*वर्ग"),
            ("SC", r"\b(?:Scheduled\s*Caste(?:s)?|\bSC\b)\b|अनुसूचित\s*जाती"),
            ("ST", r"\b(?:Scheduled\s*Tribe(?:s)?|\bST\b)\b|अनुसूचित\s*जमाती"),
            ("EWS", r"\b(?:EWS|Economically\s*Weaker\s*Section)\b|आर्थिकदृष्ट्या\s*दुर्बल"),
            ("SEBC", r"\b(?:SEBC|Socially\s*and\s*Educationally\s*Backward)\b"),
            ("GEN", r"\b(?:General\s*Category|Open\s*Category)\b"),
        ]
        m_cat_lbl = re.search(r"(?:Category|Social\s*Category|Caste\s*Category|प्रवर्ग)\s*[:\-–]?\s*([A-Za-z\u0900-\u097F\s\-]{2,45}?)(?:\n|,|$)", text, re.IGNORECASE)
        search_target = m_cat_lbl.group(1) if m_cat_lbl else text
        for code, pat in cat_patterns:
            if re.search(pat, search_target, re.IGNORECASE):
                social_category = code
                break
        if not social_category and m_cat_lbl:
            for code, pat in cat_patterns:
                if re.search(pat, text, re.IGNORECASE):
                    social_category = code
                    break

        caste_name = None
        m_caste = re.search(
            r"(?:Sub[\-\s]?Caste|Caste(?:\s*Name)?|Community|belongs\s*to\s*(?:the\s*)?|जात|पोटजात)\s*[:\-–]?\s*"
            r"([A-Za-z\u0900-\u097F][A-Za-z\u0900-\u097F \-]{1,40}?)"
            r"(?:\s*(?:Caste|Community|Tribe|which|recognised|recognized|,|\n|$))",
            text,
            re.IGNORECASE,
        )
        if m_caste:
            cand = m_caste.group(1).strip(" ,.-")
            if cand.lower() not in ("category", "certificate", "validity", "scheduled", "other", "backward"):
                caste_name = cand.title() if cls._has_latin(cand) else cand

        validity_m = re.search(
            r"(?:Validity\s*(?:Certificate\s*)?No\.?|CVC\s*No\.?|वैधता\s*प्रमाणपत्र\s*क्रमांक)\s*[:\-–]?\s*([A-Za-z0-9/\-_]{4,30})",
            text,
            re.IGNORECASE,
        )
        validity_no = validity_m.group(1).strip() if validity_m else None

        return {
            "social_category": social_category,
            "caste_name": caste_name,
            "validity_number": validity_no,
        }

    @classmethod
    def extract_disability_details(cls, text: str) -> dict[str, Any]:
        """Extracts UDID number, disability type, percentage, and canonical status."""
        udid_m = re.search(
            r"(?:UDID\s*(?:No\.?|Number|ID)?|Unique\s*Disability\s*ID)\s*[:\-–]?\s*([A-Z]{2}\d{14,18}|[A-Za-z0-9]{14,20})",
            text,
            re.IGNORECASE,
        )
        udid = udid_m.group(1).upper() if udid_m else None
        if not udid:
            standalone_udid = re.search(r"\b([A-Z]{2}\d{16})\b", text.upper())
            udid = standalone_udid.group(1) if standalone_udid else None

        pct = None
        m_pct = re.search(
            r"(?:Percentage\s*of\s*Disability|Disability\s*Percentage|Permanent\s*(?:Physical\s*)?Impairment|Extent\s*of\s*Disability|दिव्यांगत्व\s*टक्केवारी)\s*[:\-–is\s]*(\d{1,3}(?:\.\d{1,2})?)\s*%?",
            text,
            re.IGNORECASE,
        )
        if not m_pct:
            m_pct = re.search(r"\b(\d{2,3}(?:\.\d{1,2})?)\s*%\s*(?:disability|impairment|permanent)", text, re.IGNORECASE)
        if m_pct:
            val = float(m_pct.group(1))
            if 1.0 <= val <= 100.0:
                pct = val

        dis_type = None
        m_type = re.search(
            r"(?:Type\s*of\s*Disability|Nature\s*of\s*Disability|Diagnosis|Category\s*of\s*Disability|दिव्यांगत्वाचा\s*प्रकार)\s*[:\-–]?\s*([A-Za-z\u0900-\u097F ,/&\-]{3,60}?)(?:\n|$|\.)",
            text,
            re.IGNORECASE,
        )
        if m_type:
            dis_type = m_type.group(1).strip(" ,.")

        dis_keywords = [
            ("Visual Impairment", "VISUALLY_IMPAIRED", r"\b(?:Visual\s*Impairment|Blindness|Low\s*Vision|Visually\s*(?:Impaired|Handicapped))\b"),
            ("Hearing Impairment", "HEARING_IMPAIRED", r"\b(?:Hearing\s*Impairment|Deaf(?:ness)?|Hard\s*of\s*Hearing|Hearing\s*Handicapped)\b"),
            ("Locomotor Disability", "PHYSICALLY_DISABLED", r"\b(?:Locomotor\s*Disability|Orthopaedically|Orthopedically|Physical\s*Disability|Physically\s*Disabled|Cerebral\s*Palsy|Muscular\s*Dystrophy)\b"),
            ("Intellectual Disability", "OTHER", r"\b(?:Intellectual\s*Disability|Mental\s*(?:Retardation|Illness)|Autism|Specific\s*Learning|Multiple\s*Disabilities)\b"),
        ]
        dis_status = None
        check_text = dis_type or text
        for label, status_code, pat in dis_keywords:
            if re.search(pat, check_text, re.IGNORECASE):
                if not dis_type:
                    dis_type = label
                dis_status = status_code
                break
        if not dis_status and dis_type:
            dis_status = "OTHER"

        return {
            "udid_number": udid,
            "disability_type": dis_type,
            "disability_percentage": pct,
            "disability_status": dis_status,
        }

    @classmethod
    def extract_bank_details(cls, text: str) -> dict[str, Optional[str]]:
        """Extracts bank name, branch, account number, IFSC, MICR, and CIF."""
        upper = text.upper()
        ifsc = None
        ifsc_m = re.search(r"\b([A-Z]{4}0[A-Z0-9]{6})\b", upper)
        if ifsc_m:
            ifsc = ifsc_m.group(1)
        else:
            # Handle OCR reading 5th zero in IFSC as letter 'O' (e.g. UBINO822434 -> UBIN0822434)
            ifsc_ocr = re.search(
                r"(?:IFSC(?:\s*Code)?\s*[:\-–]?\s*)?\b([A-Z]{4})[0O]((?=[A-Z0-9]*\d{3,})[A-Z0-9]{6})\b",
                upper,
            )
            if ifsc_ocr:
                ifsc = f"{ifsc_ocr.group(1)}0{ifsc_ocr.group(2)}"

        micr_m = re.search(r"(?:MICR(?:\s*Code)?)\s*[:\-–]?\s*(\d{9})\b", text, re.IGNORECASE)
        micr = micr_m.group(1) if micr_m else None

        cif_m = re.search(r"(?:CIF(?:\s*No\.?|Number)?|Cust\.?\s*ID|Customer\s*ID)\s*[:\-–]?\s*([A-Za-z0-9]{6,18})", text, re.IGNORECASE)
        cif = cif_m.group(1) if cif_m else None

        acc_m = re.search(
            r"(?:Account\s*(?:No\.?|Number)|A/c\s*(?:No\.?|Number)|Acct\s*No\.?|SB\s*A/c|खाते\s*क्रमांक)\s*[:\-–]?\s*([X*x\d]{6,20})",
            text,
            re.IGNORECASE,
        )
        acc_no = acc_m.group(1).strip() if acc_m else None
        if not acc_no:
            # Fallback for passbooks where A/c label is in another column (e.g. "224312120000288 (BASIC SAVING BK DEP A/C)")
            for m_acc in re.finditer(
                r"(?<!\d)(\d{11,18})(?!\d)(?=\s*(?:\([^\n]*(?:SAVING|CURRENT|BASIC|DEP|A/C|ACCOUNT)|\n|$))",
                text,
                re.IGNORECASE,
            ):
                cand = m_acc.group(1)
                prefix_ctx = text[max(0, m_acc.start() - 35):m_acc.start()].lower()
                if any(skip in prefix_ctx for skip in ("aadhaar", "uid", "phone", "mob", "toll", "customer care", "1800")):
                    continue
                if cand != micr:
                    acc_no = cand
                    break

        bank_name = None
        m_bank_lbl = re.search(
            r"(?:Bank\s*Name|Name\s*of\s*Bank|बँकेचे\s*नाव)\s*[:\-–]?\s*([A-Za-z\u0900-\u097F &\.]{3,60}?)(?:\n|,|$)",
            text,
            re.IGNORECASE,
        )
        if m_bank_lbl and m_bank_lbl.group(1).strip().lower() not in ("of india", "passbook", "account"):
            cand_bank = re.sub(r"\s+", " ", m_bank_lbl.group(1)).strip()
            bank_name = cand_bank.title() if cls._has_latin(cand_bank) else cand_bank
            bank_name = re.sub(r"\bOf\b", "of", bank_name)
        else:
            m_bank = re.search(
                r"\b((?:State\s*Bank\s*of\s*India|Bank\s*of\s*Maharashtra|Bank\s*of\s*Baroda|"
                r"Bank\s*of\s*India|Punjab\s*National\s*Bank|Canara\s*Bank|Union\s*Bank\s*of\s*India|"
                r"Indian\s*Bank|Central\s*Bank\s*of\s*India|UCO\s*Bank|IDBI\s*Bank|HDFC\s*Bank|"
                r"ICICI\s*Bank|Axis\s*Bank|Kotak\s*Mahindra\s*Bank|Yes\s*Bank|IndusInd\s*Bank|"
                r"Federal\s*Bank|India\s*Post\s*Payments\s*Bank|[A-Za-z ]{3,40}Co\-?operative\s*Bank))\b",
                text,
                re.IGNORECASE,
            )
            if m_bank:
                bank_name = re.sub(r"\s+", " ", m_bank.group(1)).strip()

        if not bank_name:
            domain_map = {
                "unionbank": "Union Bank of India",
                "onlinesbi": "State Bank of India",
                "bankofmaharashtra": "Bank of Maharashtra",
                "bankofbaroda": "Bank of Baroda",
                "bankofindia": "Bank of India",
                "pnbindia": "Punjab National Bank",
                "canarabank": "Canara Bank",
                "hdfcbank": "HDFC Bank",
                "icicibank": "ICICI Bank",
                "axisbank": "Axis Bank",
            }
            low = text.lower().replace(" ", "")
            for key, label in domain_map.items():
                if key in low:
                    bank_name = label
                    break

        if not bank_name and ifsc:
            ifsc_bank_map = {
                "UBIN": "Union Bank of India",
                "SBIN": "State Bank of India",
                "MAHB": "Bank of Maharashtra",
                "BARB": "Bank of Baroda",
                "BKID": "Bank of India",
                "PUNB": "Punjab National Bank",
                "CNRB": "Canara Bank",
                "HDFC": "HDFC Bank",
                "ICIC": "ICICI Bank",
                "UTIB": "Axis Bank",
                "KKBK": "Kotak Mahindra Bank",
                "IDIB": "Indian Bank",
                "CBIN": "Central Bank of India",
                "UCBA": "UCO Bank",
                "IBKL": "IDBI Bank",
                "IPOS": "India Post Payments Bank",
            }
            bank_name = ifsc_bank_map.get(ifsc[:4])

        branch_m = re.search(
            r"(?:Branch(?:\s*Name)?|शाखा)\s*[:\-–]?\s*([A-Za-z0-9\u0900-\u097F ,.\-]{3,50}?)(?:\n|IFSC|MICR|Account|A/c|$)",
            text,
            re.IGNORECASE,
        )
        branch_name = branch_m.group(1).strip(" ,.") if branch_m else None
        if not branch_name:
            m_v_branch = re.search(
                r"(?:Village)\s*[:\-–]\s*(?:\d{4,6}\s*[-–]?\s*)?([A-Za-z][A-Za-z0-9\-]{2,25}(?:\s*\([A-Z]{1,5}\))?)",
                text,
            )
            if m_v_branch:
                branch_name = re.sub(r"\s+", " ", m_v_branch.group(1)).strip(" ,.-")

        return {
            "bank_name": bank_name,
            "branch_name": branch_name,
            "account_number": acc_no,
            "ifsc_code": ifsc,
            "micr_code": micr,
            "cif_number": cif,
        }

    @classmethod
    def extract_land_details(cls, text: str) -> dict[str, Any]:
        """Extracts 7/12, Khatauni, survey/gat number, land holding in hectares, and village."""
        survey_m = re.search(
            r"(?:Survey\s*(?:No\.?|Number)|Gat\s*(?:No\.?|Number)|Khasra\s*(?:No\.?|Number)|Khata\s*(?:No\.?|Number)|Plot\s*No\.?|गट\s*क्रमांक|सर्व्हे\s*क्रमांक)"
            r"\s*[:\-–]?\s*([A-Za-z0-9/\-]{1,25})",
            text,
            re.IGNORECASE,
        )
        survey_no = survey_m.group(1).strip() if survey_m else None

        farmer_id_m = re.search(r"(?:Farmer\s*ID|PM[\-\s]?KISAN\s*(?:ID|Reg\.?\s*No\.?))\s*[:\-–]?\s*([A-Za-z0-9\-]{5,25})", text, re.IGNORECASE)
        farmer_id = farmer_id_m.group(1).strip() if farmer_id_m else None

        land_ha = None
        land_display = None
        m_area = re.search(
            r"(?:Total\s*(?:Area|Land|Holding)|Area|Land\s*Holding(?:\s*Size)?|Extent|क्षेत्रफल|क्षेत्र)\s*[:\-–]?\s*"
            r"(\d+(?:\.\d{1,4})?)\s*(Hectares?|Ha\.?|Acres?|Guntha|हेक्टर|एकड़|Sq\.?\s*m(?:trs?)?)\b",
            text,
            re.IGNORECASE,
        )
        if not m_area:
            m_area = re.search(r"\b(\d+(?:\.\d{1,4})?)\s*(Hectares?|Ha\.?|Acres?)\b", text, re.IGNORECASE)

        if m_area:
            num = float(m_area.group(1))
            unit = m_area.group(2).lower()
            land_display = f"{m_area.group(1)} {m_area.group(2)}"
            if unit.startswith("h") or unit == "हेक्टर":
                land_ha = round(num, 4)
            elif unit.startswith("a") or unit == "एकड़":
                land_ha = round(num * 0.404686, 4)
            elif unit.startswith("g"):
                land_ha = round(num * 0.010117, 4)

        village_m = re.search(
            r"\b(?:Village|Mouza|Gaon|Gram|गांव|गाव)\b\s*[:\-–]?\s*([A-Za-z\u0900-\u097F][A-Za-z\u0900-\u097F ]{1,35}?)(?:\n|,|Taluka|Tahsil|Tehsil|Dist|$)",
            text,
            re.IGNORECASE,
        )
        village = village_m.group(1).strip(" ,.") if village_m else None

        return {
            "survey_number": survey_no,
            "land_holding_size": land_ha,
            "land_area_display": land_display,
            "farmer_id": farmer_id,
            "village": village,
        }

    @classmethod
    def extract_udyam_details(cls, text: str) -> dict[str, Optional[str]]:
        """Extracts MSME Udyam registration number, enterprise name, type, and activity."""
        udyam_m = re.search(r"\b(UDYAM-[A-Z]{2}-\d{2}-\d{7})\b", text.upper())
        udyam_no = udyam_m.group(1) if udyam_m else None

        ent_m = re.search(
            r"(?:Name\s*of\s*Enterprise|Enterprise\s*Name|Business\s*Name|Unit\s*Name)\s*[:\-–]?\s*([A-Za-z0-9 ,.\-&]{3,80}?)(?:\n|$)",
            text,
            re.IGNORECASE,
        )
        ent_name = ent_m.group(1).strip(" ,.") if ent_m else None

        ent_type = None
        m_etype = re.search(r"(?:Enterprise\s*Type|Type\s*of\s*Enterprise|Category)\s*[:\-–]?\s*(Micro|Small|Medium)\b", text, re.IGNORECASE)
        if m_etype:
            ent_type = m_etype.group(1).capitalize()
        elif re.search(r"\bMicro\s*Enterprise\b", text, re.IGNORECASE):
            ent_type = "Micro"
        elif re.search(r"\bSmall\s*Enterprise\b", text, re.IGNORECASE):
            ent_type = "Small"
        elif re.search(r"\bMedium\s*Enterprise\b", text, re.IGNORECASE):
            ent_type = "Medium"

        act_m = re.search(r"(?:Major\s*Activity)\s*[:\-–]?\s*(Manufacturing|Services?|Trading)\b", text, re.IGNORECASE)
        activity = act_m.group(1).capitalize() if act_m else None

        inc_m = re.search(r"(?:Date\s*of\s*Incorporation|Date\s*of\s*Commencement)\s*[:\-–]?\s*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})", text, re.IGNORECASE)
        inc_date = cls.normalize_date(inc_m.group(1)) if inc_m else None

        return {
            "udyam_number": udyam_no,
            "enterprise_name": ent_name,
            "enterprise_type": ent_type,
            "major_activity": activity,
            "date_of_incorporation": inc_date,
        }

    # ------------------------------------------------------------------
    # Auto-Classification Fallback for Generic Slots
    # ------------------------------------------------------------------

    @classmethod
    def _infer_effective_type(cls, doc_type: str, text: str) -> str:
        """If slot is generic/UNKNOWN, infer specific document family from OCR text."""
        generic = doc_type in ("UNKNOWN", "OTHER", "DOCUMENT")
        if not generic and doc_type not in ("IDENTITY_PROOF", "ADDRESS_PROOF", "FARMER_DOCUMENT"):
            return doc_type

        t = text.upper()
        if "UDYAM-" in t or "UDYAM REGISTRATION" in t:
            return "UDYAM_REGISTRATION"
        if generic and ("IFSC" in t or "PASSBOOK" in t or re.search(r"\b(?:ACCOUNT\s*NO|A/C\s*NO)\b", t)):
            return "BANK_PASSBOOK"
        if "UDID" in t or "DISABILITY" in t or "IMPAIRMENT" in t:
            return "DISABILITY_CERTIFICATE"
        if "CASTE" in t or "SCHEDULED CASTE" in t or "SCHEDULED TRIBE" in t:
            return "CASTE_CERTIFICATE"
        if "7/12" in t or "SATBARA" in t or "KHATAUNI" in t or "SURVEY NO" in t or "GAT NO" in t:
            return "LAND_RECORD"
        if "RATION CARD" in t or "ANTYODAYA" in t or "BPL" in t:
            return "BPL_CARD"
        if "INCOME CERTIFICATE" in t or "ANNUAL FAMILY INCOME" in t or "उत्पन्नाचे प्रमाणपत्र" in text or "उ प न" in text:
            return "INCOME_CERTIFICATE"
        if "BONAFIDE" in t:
            return "COLLEGE_BONAFIDE"
        if "MARKSHEET" in t or "MARKS STATEMENT" in t or "STATEMENT OF GRADES" in t or "CENTRAL BOARD OF SECONDARY" in t:
            return "MARKSHEET"
        if "DOMICILE" in t or "DOMOCILE" in t:
            return "DOMICILE_CERTIFICATE"
        return doc_type

    # ------------------------------------------------------------------
    # Main Orchestrator
    # ------------------------------------------------------------------

    def extract_structured_data(
        self,
        text: Optional[str],
        detected_type: Optional[str] = None,
        requirement_type: Optional[str] = None,
    ) -> ExtractionResult:
        """
        Extracts structured fields from OCR text according to document classification.
        Returns an ExtractionResult containing the extracted dictionary.
        """
        raw_doc_type = (detected_type or requirement_type or "UNKNOWN").upper()

        if not text or not text.strip():
            return ExtractionResult(
                status="FAILED",
                document_type=raw_doc_type,
                data={},
                error_message="Document OCR text is empty. Text extraction cannot be performed.",
            )

        doc_type = self._infer_effective_type(raw_doc_type, text)
        extracted: dict[str, Any] = {}

        # -------------------------------------------------------------
        # 1. Identity & Age Proof (Aadhaar, PAN, Voter ID, Birth Cert)
        # -------------------------------------------------------------
        if any(kw in doc_type for kw in ("IDENTITY", "AADHAAR", "PAN", "VOTER", "AGE", "BIRTH")):
            extracted["full_name"] = self.extract_full_name(text)
            father_name = self.extract_father_name(text)
            if father_name:
                extracted["father_name"] = father_name
            extracted["date_of_birth"] = self.extract_dob(text)
            extracted["gender"] = self.extract_gender(text)
            addr_info = self.extract_address_details(text)
            extracted["address"] = addr_info["address"]
            extracted["pincode"] = addr_info["pincode"]
            if addr_info["district"]:
                extracted["district"] = addr_info["district"]
            if addr_info["taluka"]:
                extracted["taluka"] = addr_info["taluka"]
            if addr_info["state"]:
                extracted["state"] = addr_info["state"]

            if "AADHAAR" in doc_type:
                extracted["document_number"] = self.extract_aadhaar_number(text)
                if "BANK SEEDING" in text.upper() or "AADHAAR-BANK MAPPING" in text.upper():
                    b_info = self.extract_bank_details(text)
                    if b_info["bank_name"]:
                        extracted["bank_name"] = b_info["bank_name"]
                    m_seed = re.search(r"Bank\s*Seeding\s*Status\s*[:\-–]?\s*(Active|Inactive|Linked|Pending)", text, re.IGNORECASE)
                    if m_seed:
                        extracted["bank_seeding_status"] = m_seed.group(1).title()
                    m_upd = re.search(r"Last\s*Updated\s*Date\s*[:\-–]?\s*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})", text, re.IGNORECASE)
                    if m_upd:
                        extracted["last_updated_date"] = self.normalize_date(m_upd.group(1))
            elif "PAN" in doc_type:
                extracted["document_number"] = self.extract_pan_number(text)
            elif "VOTER" in doc_type:
                extracted["document_number"] = self.extract_voter_id(text)
            else:
                extracted["document_number"] = (
                    self.extract_aadhaar_number(text)
                    or self.extract_pan_number(text)
                    or self.extract_voter_id(text)
                    or self.extract_certificate_number(text)
                )

            if any(kw in doc_type for kw in ("AGE", "BIRTH")):
                mother_name = self.extract_mother_name(text)
                if mother_name:
                    extracted["mother_name"] = mother_name
                pob_m = re.search(r"(?:Place\s*of\s*Birth)\s*[:\-–]?\s*([A-Za-z ,\.]{2,50}?)(?:\n|$)", text, re.IGNORECASE)
                if pob_m:
                    extracted["place_of_birth"] = pob_m.group(1).strip(" ,.")

        # -------------------------------------------------------------
        # 2. Income, BPL & Ration Card Documents
        # -------------------------------------------------------------
        elif any(kw in doc_type for kw in ("INCOME", "BPL", "RATION_CARD", "SALARY")) or re.search(r"\bRATION\b", doc_type):
            extracted["applicant_name"] = self.extract_full_name(text)
            extracted["annual_income"] = self.extract_annual_income(text)
            extracted["financial_year"] = self.extract_financial_year(text)
            extracted["issuing_authority"] = self.extract_issuing_authority(text)
            extracted["certificate_number"] = self.extract_certificate_number(text)
            issue_date = self.extract_issue_date(text)
            if issue_date:
                extracted["issue_date"] = issue_date

            addr_info = self.extract_address_details(text)
            for k in ("district", "taluka", "state"):
                if addr_info.get(k):
                    extracted[k] = addr_info[k]

            if "BPL" in doc_type or "RATION_CARD" in doc_type or re.search(r"\bRATION\b", doc_type):
                bpl_info = self.extract_bpl_ration_details(text)
                extracted.update({k: v for k, v in bpl_info.items() if v is not None})
                for k in ("address", "pincode"):
                    if addr_info.get(k):
                        extracted[k] = addr_info[k]

        # -------------------------------------------------------------
        # 3. Education Documents (10th, 12th, Sem Marksheets, Bonafide)
        # -------------------------------------------------------------
        elif any(kw in doc_type for kw in ("MARKSHEET", "BONAFIDE", "COLLEGE", "EDUCATION", "10TH", "12TH")):
            student_name = self.extract_full_name(text)
            extracted["student_name"] = student_name
            extracted["full_name"] = student_name
            extracted["roll_number"] = self.extract_roll_number(text)
            extracted["mother_name"] = self.extract_mother_name(text)
            extracted["father_name"] = self.extract_father_name(text)
            extracted["date_of_birth"] = self.extract_dob(text)

            school_name, school_code = self.extract_school_details(text)
            extracted["school_name"] = school_name
            extracted["school_code"] = school_code
            extracted["institution_name"] = school_name

            exam_info = self.extract_examination_info(text)
            extracted["examination_name"] = exam_info["examination_name"]
            extracted["examination_year"] = exam_info["examination_year"]
            extracted["academic_year"] = self.extract_academic_year(text) or exam_info["examination_year"]
            extracted["course"] = exam_info["course"]

            if "BONAFIDE" in doc_type or "PREVIOUS" in doc_type or "SEMESTER" in doc_type or "GRADES" in text.upper():
                year_study = self.extract_year_of_study(text)
                if year_study:
                    extracted["year_of_study"] = year_study
                cert_no = self.extract_certificate_number(text)
                if cert_no:
                    extracted["certificate_number"] = cert_no
                auth = self.extract_issuing_authority(text)
                if auth:
                    extracted["issuing_authority"] = auth

            subjects = self.extract_subject_wise_marks(text)
            extracted["subjects"] = subjects
            extracted["subject_marks"] = subjects
            extracted["overall_result"] = self.extract_overall_result(text)
            extracted["percentage"] = self.extract_percentage(text, subjects=subjects)
            cgpa, sgpa = self.extract_gpa(text)
            if cgpa is not None:
                extracted["cgpa"] = cgpa
            if sgpa is not None:
                extracted["sgpa"] = sgpa

            cert_no = self.extract_certificate_number(text)
            if cert_no and "certificate_number" not in extracted:
                extracted["certificate_number"] = cert_no

        # -------------------------------------------------------------
        # 4. Caste & Caste Validity Certificates
        # -------------------------------------------------------------
        elif "CASTE" in doc_type:
            extracted["applicant_name"] = self.extract_full_name(text)
            extracted["full_name"] = extracted["applicant_name"]
            extracted["father_name"] = self.extract_father_name(text)
            caste_info = self.extract_caste_details(text)
            extracted.update(caste_info)
            extracted["certificate_number"] = self.extract_certificate_number(text)
            extracted["issuing_authority"] = self.extract_issuing_authority(text)
            extracted["issue_date"] = self.extract_issue_date(text)
            addr_info = self.extract_address_details(text)
            extracted["district"] = addr_info["district"]
            if addr_info["taluka"]:
                extracted["taluka"] = addr_info["taluka"]
            extracted["state"] = addr_info["state"]

        # -------------------------------------------------------------
        # 5. Disability / UDID Certificate
        # -------------------------------------------------------------
        elif any(kw in doc_type for kw in ("DISABILITY", "HANDICAP", "UDID", "PWD")):
            extracted["applicant_name"] = self.extract_full_name(text)
            extracted["full_name"] = extracted["applicant_name"]
            extracted["date_of_birth"] = self.extract_dob(text)
            extracted["gender"] = self.extract_gender(text)
            dis_info = self.extract_disability_details(text)
            extracted.update(dis_info)
            extracted["certificate_number"] = self.extract_certificate_number(text)
            extracted["issuing_authority"] = self.extract_issuing_authority(text)
            extracted["issue_date"] = self.extract_issue_date(text)
            addr_info = self.extract_address_details(text)
            extracted["address"] = addr_info["address"]
            extracted["pincode"] = addr_info["pincode"]
            extracted["district"] = addr_info["district"]
            extracted["state"] = addr_info["state"]

        # -------------------------------------------------------------
        # 6. Bank Passbook / Account Proof
        # -------------------------------------------------------------
        elif "BANK" in doc_type or "PASSBOOK" in doc_type:
            holder = self.extract_full_name(text)
            extracted["account_holder_name"] = holder
            extracted["full_name"] = holder
            bank_info = self.extract_bank_details(text)
            extracted.update(bank_info)
            addr_info = self.extract_address_details(text)
            extracted["address"] = addr_info["address"]
            extracted["pincode"] = addr_info["pincode"]
            extracted["district"] = addr_info["district"]
            extracted["state"] = addr_info["state"]

        # -------------------------------------------------------------
        # 7. Land Record / Farmer Document (7/12, Khatauni)
        # -------------------------------------------------------------
        elif any(kw in doc_type for kw in ("LAND", "FARMER", "7/12", "SATBARA", "KHATAUNI")):
            owner = self.extract_full_name(text)
            extracted["owner_name"] = owner
            extracted["full_name"] = owner
            land_info = self.extract_land_details(text)
            extracted.update(land_info)
            addr_info = self.extract_address_details(text)
            extracted["district"] = addr_info["district"]
            extracted["state"] = addr_info["state"]
            if addr_info["taluka"]:
                extracted["taluka"] = addr_info["taluka"]

        # -------------------------------------------------------------
        # 8. Business / Udyam Registration
        # -------------------------------------------------------------
        elif any(kw in doc_type for kw in ("UDYAM", "BUSINESS", "MSME")):
            owner = self.extract_full_name(text)
            extracted["owner_name"] = owner
            extracted["full_name"] = owner
            udyam_info = self.extract_udyam_details(text)
            extracted.update(udyam_info)
            addr_info = self.extract_address_details(text)
            extracted["address"] = addr_info["address"]
            extracted["pincode"] = addr_info["pincode"]
            extracted["district"] = addr_info["district"]
            extracted["state"] = addr_info["state"]

        # -------------------------------------------------------------
        # 9. Address & Domicile Documents
        # -------------------------------------------------------------
        elif any(kw in doc_type for kw in ("ADDRESS", "DOMICILE")):
            extracted["full_name"] = self.extract_full_name(text)
            dob = self.extract_dob(text)
            if dob:
                extracted["date_of_birth"] = dob
            father_name = self.extract_father_name(text)
            if father_name:
                extracted["father_name"] = father_name
            addr_info = self.extract_address_details(text)
            extracted["address"] = addr_info["address"]
            extracted["pincode"] = addr_info["pincode"]
            extracted["district"] = addr_info["district"]
            extracted["state"] = addr_info["state"]
            if addr_info["taluka"]:
                extracted["taluka"] = addr_info["taluka"]
            cert_no = self.extract_certificate_number(text)
            if cert_no:
                extracted["certificate_number"] = cert_no
            auth = self.extract_issuing_authority(text)
            if auth:
                extracted["issuing_authority"] = auth
            issue_date = self.extract_issue_date(text)
            if issue_date:
                extracted["issue_date"] = issue_date

        # -------------------------------------------------------------
        # 10. Default / Fallback Extraction for any other document
        # -------------------------------------------------------------
        else:
            extracted["full_name"] = self.extract_full_name(text)
            extracted["date_of_birth"] = self.extract_dob(text)
            addr_info = self.extract_address_details(text)
            extracted["address"] = addr_info["address"]
            extracted["pincode"] = addr_info["pincode"]
            if addr_info["district"]:
                extracted["district"] = addr_info["district"]
            if addr_info["taluka"]:
                extracted["taluka"] = addr_info["taluka"]
            if addr_info["state"]:
                extracted["state"] = addr_info["state"]
            cert_no = self.extract_certificate_number(text)
            if cert_no:
                extracted["certificate_number"] = cert_no

        logger.info(
            "Structured extraction completed: doc_type=%s, extracted_fields=%d",
            doc_type,
            sum(1 for v in extracted.values() if v is not None),
        )

        return ExtractionResult(
            status="COMPLETED",
            document_type=doc_type,
            data=extracted,
        )
