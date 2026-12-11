"""
Rule provenance service: snapshot → extracted sentences → cited rules.

Completes the defendability chain for scheme rules:

    Government source → fetch (raw snapshot) → EXTRACTED_TEXT
        → sentence search (deterministic segmentation, no NLP)
        → admin links a rule to the exact sentence that justifies it
        → tbl_scheme_rule_provenance row (MANUAL, PENDING)
        → second admin click → VERIFIED (timestamped)

HARD INVARIANT (unchanged): this service never writes to
tbl_scheme_eligibility_rule. Provenance annotates existing rules; rule
values still change only through the reviewed ingestion workflow.
"""

from __future__ import annotations

import html as html_module
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scheme import SchemeEligibilityRule, SchemeMaster
from app.models.scheme_source import (
    SchemeIngestionRun,
    SchemeRuleProvenance,
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)

# Sentences longer than this are split-fragments or page noise; cap them so
# the provenance viewer shows quotable text, not concatenated paragraphs.
_MAX_SENTENCE_CHARS = 600
_MIN_SENTENCE_CHARS = 12

_DOT_PLACEHOLDER = "\uE000"
_ABBREV_DOT_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\"'/]))"
    r"(Rs|Dr|Mr|Mrs|Ms|Prof|Sr|Jr|Smt|Shri|Kum|Hon|No|Nos|Sec|Fig|Ref|Approx|Govt|Dept|e\.g|i\.e"
    r"|रु|क्र|डॉ|सौ|कु|प्रा|दि|उदा|ता|जि|पृ|स्व|मा|सं|अनु)\.",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।॥])\s+(?=[^\s])")
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_BREAK_RE = re.compile(
    r"</?(?:p|div|li|tr|br|h[1-6]|ul|ol|dl|section|article|header|footer|blockquote)\b[^>]*>",
    re.IGNORECASE,
)
_CELL_SEP_RE = re.compile(r"</(?:t[dh]|dt)\s*>", re.IGNORECASE)
_SCRIPT_RE = re.compile(
    r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL
)
_NEXT_DATA_RE = re.compile(
    r"<script[^>]*id=[\"']__NEXT_DATA__[\"'][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
_JSON_LD_RE = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
_WS_RE = re.compile(r"\s+")
_HWS_RE = re.compile(r"[ \t]+")
_BULLET_START_RE = re.compile(
    r"^(?:[\u2022\u25cf\u25cb\uf0b7\uf0d8\-\*•►]|(?:\(?\d{1,2}[.)])|(?:[ivxlcdm]{1,4}[.)])|(?:\[[Pp]age\s+\d+\])|(?:===+\s*Page\s+\d+))\s+"
)
_SENTENCE_END_CHARS = (".", "!", "?", "।", "॥", ":")


class ProvenanceError(Exception):
    status_code = 400
    message = "Provenance error"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


def _walk_json_strings(node: Any, collected: list[str]) -> None:
    if isinstance(node, str):
        cleaned = _TAG_RE.sub(" ", node)
        cleaned = html_module.unescape(cleaned)
        cleaned = _WS_RE.sub(" ", cleaned).strip()
        if len(cleaned) >= _MIN_SENTENCE_CHARS and not cleaned.startswith(("http://", "https://", "/")):
            collected.append(cleaned)
    elif isinstance(node, dict):
        for k, v in node.items():
            if str(k).lower() in ("slug", "id", "_id", "__typename", "token", "buildid", "@context"):
                continue
            _walk_json_strings(v, collected)
    elif isinstance(node, list):
        for item in node:
            _walk_json_strings(item, collected)


def _extract_next_data_strings(raw_html: str) -> list[str]:
    """Extract readable scheme/eligibility text from __NEXT_DATA__ and JSON-LD."""
    collected: list[str] = []
    match = _NEXT_DATA_RE.search(raw_html)
    if match:
        try:
            payload = json.loads(match.group(1))
            page_props = payload.get("props", {}).get("pageProps")
            if page_props:
                _walk_json_strings(page_props, collected)
        except Exception:
            pass
    for ld_match in _JSON_LD_RE.finditer(raw_html):
        try:
            payload = json.loads(ld_match.group(1))
            _walk_json_strings(payload, collected)
        except Exception:
            pass
    return collected


def _append_chunked_sentences(out: list[str], seen: set[str], raw_line: str) -> None:
    line = _WS_RE.sub(" ", raw_line).strip()
    if len(line) < _MIN_SENTENCE_CHARS:
        return
    masked = _ABBREV_DOT_RE.sub(lambda m: f"{m.group(1)}{_DOT_PLACEHOLDER}", line)
    for chunk in _SENTENCE_SPLIT.split(masked):
        chunk = chunk.replace(_DOT_PLACEHOLDER, ".").strip()
        if len(chunk) < _MIN_SENTENCE_CHARS:
            continue
        if len(chunk) > _MAX_SENTENCE_CHARS:
            subparts = [p.strip() for p in re.split(r"\s*;\s+", chunk) if len(p.strip()) >= _MIN_SENTENCE_CHARS]
            if len(subparts) > 1:
                for sub in subparts:
                    _append_chunked_sentences(out, seen, sub)
                continue
            cut = chunk.rfind(" ", 0, _MAX_SENTENCE_CHARS)
            chunk = chunk[: cut if cut > _MIN_SENTENCE_CHARS else _MAX_SENTENCE_CHARS].rstrip()
        sig = chunk.lower()
        if sig not in seen:
            seen.add(sig)
            out.append(chunk)


def _merge_pdf_wrapped_lines(lines: list[str]) -> list[str]:
    """Rejoin soft line-wraps in PDF/plain text while preserving headings, tables & bullets."""
    paragraphs: list[str] = []
    buf: list[str] = []

    def _flush() -> None:
        if buf:
            paragraphs.append(" ".join(buf))
            buf.clear()

    for raw in lines:
        line = _HWS_RE.sub(" ", raw).strip()
        if not line:
            if len(buf) == 1 and buf[0].endswith(":") and len(buf[0]) <= 65:
                continue
            _flush()
            continue
        if (line.startswith("[Page ") and line.endswith("]")) or (
            line.startswith("=== Page ") and line.endswith(" ===")
        ):
            _flush()
            continue
        if line.startswith("[Table Row] "):
            _flush()
            row_body = line[len("[Table Row] "):]
            cells = [c.strip() for c in row_body.split(" | ") if c.strip()]
            if len(cells) == 2 and ":" not in cells[0]:
                paragraphs.append(f"{cells[0]}: {cells[1]}")
            elif all(":" in c for c in cells):
                paragraphs.extend(cells)
            elif cells:
                paragraphs.append(" — ".join(cells))
            continue
        if _BULLET_START_RE.match(line):
            _flush()
            buf.append(line)
            continue
        if not buf:
            buf.append(line)
        else:
            prev = buf[-1]
            is_short_colon_label = prev.endswith(":") and len(prev) <= 65
            if (
                prev.endswith(_SENTENCE_END_CHARS)
                and not is_short_colon_label
                and not (prev.endswith(".") and _ABBREV_DOT_RE.search(prev))
            ):
                _flush()
                buf.append(line)
            else:
                buf.append(line)
    _flush()
    return paragraphs


def extract_sentences(raw_html: str) -> list[str]:
    """Deterministic HTML / plain-text / PDF text -> sentence list.

    Decodes legacy C-DAC ISM / DV-TTYogesh glyphs to Unicode Devanagari,
    normalizes HTML tables via extract_structured_html (or fallback table-row
    preservation), preserves PDF paragraph/colon-label boundaries, and splits
    cleanly on English (.!?) and Devanagari danda (। ॥) punctuation.
    """
    from app.services.multilingual_nlp_service import sanitize_extracted_text

    if not raw_html or not raw_html.strip():
        return []

    raw_clean = sanitize_extracted_text(raw_html)
    extra_blocks: list[str] = []
    sentences: list[str] = []
    seen: set[str] = set()

    is_html = "<" in raw_clean and bool(
        re.search(r"</?(?:html|body|div|p|li|tr|br|span|script|h[1-6])\b", raw_clean, re.IGNORECASE)
    )

    if is_html:
        extra_blocks = _extract_next_data_strings(raw_clean)
        used_structured = False
        try:
            from app.services.document_extraction_service import (
                DocumentExtractionError,
                extract_structured_html,
            )

            structured = sanitize_extracted_text(extract_structured_html(raw_clean))
            for para in _merge_pdf_wrapped_lines(structured.splitlines()):
                _append_chunked_sentences(sentences, seen, para)
            used_structured = bool(sentences)
        except DocumentExtractionError:
            used_structured = False

        if not used_structured:
            text = _SCRIPT_RE.sub("\n", raw_clean)
            text = _WS_RE.sub(" ", text)
            text = _CELL_SEP_RE.sub(": ", text)
            text = re.sub(r"</dd\s*>", "\n", text, flags=re.IGNORECASE)
            text = _BLOCK_BREAK_RE.sub("\n", text)
            text = _TAG_RE.sub(" ", text)
            text = html_module.unescape(text)
            text = re.sub(r":\s*:", ":", text)
            for line in text.splitlines():
                line = _HWS_RE.sub(" ", line).strip()
                if line:
                    _append_chunked_sentences(sentences, seen, line)
    else:
        for para in _merge_pdf_wrapped_lines(raw_clean.splitlines()):
            _append_chunked_sentences(sentences, seen, para)

    for block in extra_blocks:
        _append_chunked_sentences(sentences, seen, block)

    return sentences


def is_spa_error_shell(raw_text: str, sentences: Sequence[str]) -> bool:
    """Detect client-side rendered portals that returned only a shell/error notice."""
    joined = " ".join(sentences).lower()
    if "something went wrong" in joined and len(sentences) <= 12:
        return True
    if "enable javascript" in joined and len(sentences) <= 12:
        return True
    if "<html" in (raw_text or "").lower() and len(sentences) <= 5 and "__next_data__" in (raw_text or "").lower():
        if not _extract_next_data_strings(raw_text):
            return True
    return False


async def ensure_extracted_content(
    db: AsyncSession, document: SchemeSourceDocument, raw_content: str
) -> SchemeSourceContent:
    """Create (or upgrade/reuse) the EXTRACTED_TEXT variant of a document's RAW
    content. Idempotent per (document, content_type, language)."""
    from app.services.multilingual_nlp_service import decode_legacy_ism_text

    existing = await db.execute(
        select(SchemeSourceContent).where(
            SchemeSourceContent.source_document_id == document.source_document_id,
            SchemeSourceContent.content_type == "EXTRACTED_TEXT",
        )
    )
    extracted = existing.scalars().first()
    if (
        extracted is not None
        and extracted.raw_content
        and extracted.extraction_version == "sentence-segment-v4"
    ):
        return extracted

    decoded_raw, was_legacy = decode_legacy_ism_text(raw_content)
    if was_legacy:
        raw_res = await db.execute(
            select(SchemeSourceContent).where(
                SchemeSourceContent.source_document_id == document.source_document_id,
                SchemeSourceContent.content_type == "RAW",
            )
        )
        raw_row = raw_res.scalars().first()
        if raw_row is not None:
            raw_row.raw_content = decoded_raw.replace("\x00", "")

    sentences = extract_sentences(decoded_raw)
    body = "\n".join(f"[{index}] {sentence}" for index, sentence in enumerate(sentences))
    if extracted is None:
        extracted = SchemeSourceContent(
            source_document_id=document.source_document_id,
            content_type="EXTRACTED_TEXT",
            raw_content=body,
            language=document.language or "en",
            processing_status="PROCESSED",
            extraction_version="sentence-segment-v4",
            retrieved_at=document.retrieved_at,
        )
        db.add(extracted)
    else:
        extracted.raw_content = body
        extracted.processing_status = "PROCESSED"
        extracted.extraction_version = "sentence-segment-v4"
    await db.flush()
    return extracted


async def sentences_for_document(
    db: AsyncSession, source_document_id: uuid.UUID
) -> list[str]:
    """Parsed sentence list for an extracted document. Extracts or re-segments cleanly on demand."""
    from app.services.multilingual_nlp_service import sanitize_extracted_text

    doc_result = await db.execute(
        select(SchemeSourceDocument).where(
            SchemeSourceDocument.source_document_id == source_document_id
        )
    )
    document = doc_result.scalars().first()
    if document is None:
        raise ProvenanceError("Source document not found")

    extracted_result = await db.execute(
        select(SchemeSourceContent).where(
            SchemeSourceContent.source_document_id == source_document_id,
            SchemeSourceContent.content_type == "EXTRACTED_TEXT",
        )
    )
    extracted = extracted_result.scalars().first()
    if extracted is not None and extracted.raw_content:
        # Preserve Batch 2A structured extraction without overwriting it, while applying
        # multilingual/table/line-wrap sentence segmentation on read.
        if extracted.extraction_version == "sentence-segment-v4":
            return [
                sanitize_extracted_text(line.split("] ", 1)[1])
                for line in extracted.raw_content.splitlines()
                if line.startswith("[") and "] " in line and not line.startswith("[Table")
            ]
        # Upgrade legacy sentence-segment versions only if RAW exists; otherwise segment extract-v2 directly
        if (extracted.extraction_version or "").startswith("sentence-segment-"):
            raw_res = await db.execute(
                select(SchemeSourceContent).where(
                    SchemeSourceContent.source_document_id == source_document_id,
                    SchemeSourceContent.content_type == "RAW",
                )
            )
            raw = raw_res.scalars().first()
            if raw is not None and raw.raw_content:
                extracted = await ensure_extracted_content(db, document, raw.raw_content)
                return [
                    line.split("] ", 1)[1]
                    for line in extracted.raw_content.splitlines()
                    if line.startswith("[") and "] " in line and not line.startswith("[Table")
                ]
        return extract_sentences(extracted.raw_content)

    raw_result = await db.execute(
        select(SchemeSourceContent).where(
            SchemeSourceContent.source_document_id == source_document_id,
            SchemeSourceContent.content_type == "RAW",
        )
    )
    raw = raw_result.scalars().first()
    if raw is None or not raw.raw_content:
        raise ProvenanceError("No RAW snapshot stored for this document")
    extracted = await ensure_extracted_content(db, document, raw.raw_content)
    return [
        line.split("] ", 1)[1]
        for line in extracted.raw_content.splitlines()
        if line.startswith("[") and "] " in line and not line.startswith("[Table")
    ]


def search_sentences(
    sentences: Sequence[str], query: str, limit: int = 30
) -> list[dict[str, Any]]:
    """Deterministic term-overlap ranking. All query terms must appear
    (case-insensitive); rank by total term frequency in the sentence."""
    terms = [t.lower() for t in re.split(r"\s+", query.strip()) if t]
    if not terms:
        return []
    results: list[dict[str, Any]] = []
    for index, sentence in enumerate(sentences):
        lowered = sentence.lower()
        if not all(term in lowered for term in terms):
            continue
        score = sum(lowered.count(term) for term in terms)
        results.append({"index": index, "text": sentence, "score": score})
    results.sort(key=lambda r: (-r["score"], r["index"]))
    return results[:limit]


class RuleProvenanceService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Sentence browsing / search
    # ------------------------------------------------------------------

    async def document_sentences(
        self,
        source_document_id: uuid.UUID,
        query: str | None = None,
    ) -> dict[str, Any]:
        """Sentences of one document, optionally filtered. The response
        mirrors the search API so the UI can treat both identically."""
        sentences = await sentences_for_document(self.db, source_document_id)
        if query:
            matches = search_sentences(sentences, query)
            return {
                "source_document_id": source_document_id,
                "query": query,
                "total_sentences": len(sentences),
                "matches": matches,
            }
        return {
            "source_document_id": source_document_id,
            "query": None,
            "total_sentences": len(sentences),
            "matches": [
                {"index": i, "text": s, "score": 0} for i, s in enumerate(sentences)
            ],
        }

    async def latest_document_for_scheme(self, scheme_id: uuid.UUID):
        """The most recent snapshot document explicitly linked to this scheme."""
        linked = await self.db.execute(
            select(SchemeSourceDocument)
            .where(SchemeSourceDocument.scheme_id == scheme_id)
            .order_by(SchemeSourceDocument.retrieved_at.desc())
            .limit(1)
        )
        return linked.scalars().first()

    # ------------------------------------------------------------------
    # Link / unlink / verify
    # ------------------------------------------------------------------

    async def link_rule(
        self,
        rule_id: uuid.UUID,
        source_document_id: uuid.UUID,
        sentence_index: int,
        *,
        admin_email: str | None = None,
    ) -> SchemeRuleProvenance:
        rule = await self.db.get(SchemeEligibilityRule, rule_id)
        if rule is None:
            raise ProvenanceError("Rule not found")
        if rule.scheme_id is None:
            raise ProvenanceError("Rule has no scheme association")

        doc = await self.db.get(SchemeSourceDocument, source_document_id)
        if doc is None:
            raise ProvenanceError("Source document not found")
        if doc.scheme_id != rule.scheme_id:
            raise ProvenanceError("Source document is not linked to this scheme")

        sentences = await sentences_for_document(self.db, source_document_id)
        if sentence_index < 0 or sentence_index >= len(sentences):
            raise ProvenanceError(
                f"Sentence index {sentence_index} out of range (0..{len(sentences) - 1})"
            )
        sentence_text = sentences[sentence_index]

        # One provenance row per rule per document: relinking replaces the
        # previous citation instead of stacking rows.
        existing_result = await self.db.execute(
            select(SchemeRuleProvenance).where(
                SchemeRuleProvenance.rule_id == rule_id,
                SchemeRuleProvenance.source_document_id == source_document_id,
            )
        )
        provenance = existing_result.scalars().first()
        if provenance is None:
            provenance = SchemeRuleProvenance(
                rule_id=rule_id,
                source_document_id=source_document_id,
            )
            self.db.add(provenance)

        provenance.source_text = sentence_text
        provenance.source_section = f"sentence:{sentence_index}"
        provenance.source_reference = f"SENTENCE:{sentence_index}"
        provenance.extraction_method = "MANUAL"
        provenance.extraction_confidence = None
        # New/changed citation goes back to PENDING for verification.
        provenance.verification_status = "PENDING"
        provenance.verified_at = None
        await self.db.flush()
        return provenance

    async def unlink_rule(self, rule_id: uuid.UUID, provenance_id: uuid.UUID) -> None:
        result = await self.db.execute(
            select(SchemeRuleProvenance).where(
                SchemeRuleProvenance.rule_provenance_id == provenance_id,
                SchemeRuleProvenance.rule_id == rule_id,
            )
        )
        provenance = result.scalars().first()
        if provenance is None:
            raise ProvenanceError("Provenance link not found")
        await self.db.delete(provenance)
        await self.db.flush()

    async def verify_rule_link(
        self, rule_id: uuid.UUID, provenance_id: uuid.UUID
    ) -> SchemeRuleProvenance:
        result = await self.db.execute(
            select(SchemeRuleProvenance).where(
                SchemeRuleProvenance.rule_provenance_id == provenance_id,
                SchemeRuleProvenance.rule_id == rule_id,
            )
        )
        provenance = result.scalars().first()
        if provenance is None:
            raise ProvenanceError("Provenance link not found")
        provenance.verification_status = "VERIFIED"
        # Python-side timestamp: SQL-side func.now() would expire the ORM
        # attribute on flush and force an illegal lazy load in async sessions.
        provenance.verified_at = datetime.now(timezone.utc)
        await self.db.flush()
        return provenance

    async def provenance_for_scheme(self, scheme_id: uuid.UUID) -> list[dict[str, Any]]:
        """All rules of a scheme with their provenance (if any), for the
        admin rule list and the public scheme detail page."""
        rules_result = await self.db.execute(
            select(SchemeEligibilityRule)
            .where(SchemeEligibilityRule.scheme_id == scheme_id)
            .order_by(SchemeEligibilityRule.rule_priority)
        )
        rules = rules_result.scalars().all()
        if not rules:
            return []

        prov_result = await self.db.execute(
            select(SchemeRuleProvenance, SchemeSourceDocument.document_url)
            .join(
                SchemeSourceDocument,
                SchemeSourceDocument.source_document_id
                == SchemeRuleProvenance.source_document_id,
            )
            .where(
                SchemeRuleProvenance.rule_id.in_([r.rule_id for r in rules])
            )
        )
        by_rule: dict[uuid.UUID, dict[str, Any]] = {}
        for provenance, document_url in prov_result.all():
            by_rule.setdefault(provenance.rule_id, {
                "rule_provenance_id": provenance.rule_provenance_id,
                "source_text": provenance.source_text,
                "source_reference": provenance.source_reference,
                "extraction_method": provenance.extraction_method,
                "verification_status": provenance.verification_status,
                "verified_at": provenance.verified_at,
                "document_url": document_url,
            })
        return [
            {
                "rule_id": rule.rule_id,
                "parameter_name": rule.parameter_name,
                "operator": rule.operator,
                "required_value": rule.required_value,
                "rule_description": rule.rule_description,
                "provenance": by_rule.get(rule.rule_id),
            }
            for rule in rules
        ]
