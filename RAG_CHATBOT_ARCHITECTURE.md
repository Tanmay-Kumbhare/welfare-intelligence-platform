# VidyaSetu RAG AI Chatbot Architecture

End-to-end Retrieval-Augmented Generation (RAG) assistant integrated into VidyaSetu for explainable scheme discovery, eligibility diagnosis, multilingual Q&A (English, Hindi, Marathi), voice input, and document/image analysis.

---

## 1. System Components

| Component | Implementation | Location |
| :--- | :--- | :--- |
| **Vector & Full-Text Store** | PostgreSQL `pgvector` (`Vector(384)`, HNSW index) + generated `tsvector` (GIN index) | [0017_rag_document_chunks.py](backend/alembic/versions/0017_rag_document_chunks.py), [rag.py](backend/app/models/rag.py) |
| **Embeddings** | `BAAI/bge-small-en-v1.5` (384-d) via `fastembed` (CPU, `$0`, no API key) | [rag_service.py](backend/app/services/rag_service.py) |
| **Hybrid Retrieval** | `pgvector` cosine similarity + PostgreSQL `tsvector` keyword search fused via Reciprocal Rank Fusion (RRF), returning Top 5 Small-to-Big `parent_text` blocks | [rag_service.py](backend/app/services/rag_service.py) |
| **LLM Chain & Fallback** | `gemini-flash-latest` → `gemini-2.0-flash` → Groq `openai/gpt-oss-20b` → Groq `llama-3.3-70b-versatile` | [rag_service.py](backend/app/services/rag_service.py), [config.py](backend/app/config.py) |
| **Document & Image OCR** | Digital PDF (`PyMuPDF`), Scanned PDF & Images (2D row-aligned `RapidOCR` with confidence filtering + Groq Vision `meta-llama/llama-4-scout-17b-16e-instruct` + Gemini Vision fallback) | [rag_service.py](backend/app/services/rag_service.py) |
| **API Endpoints** | `POST /api/v1/chat`, `POST /api/v1/chat/upload`, `POST /api/v1/chat/sync` | [chat.py](backend/app/api/v1/chat.py) |
| **Sync CLI** | Indexes `tbl_scheme_master`, rules, remedies, and documents using `content_hash` deduplication | [sync_rag.py](backend/scripts/sync_rag.py) |
| **Frontend Widget** | Expandable chat, GFM tables/markdown renderer, loading animation, click-to-preview modal for PDFs/images, Web Speech API voice-to-text | [ChatWidget.jsx](frontend/src/components/chat/ChatWidget.jsx) |

---

## 2. Syncing the Knowledge Base

Whenever schemes or eligibility rules are updated in PostgreSQL, run:

```powershell
cd backend
.\venv\Scripts\python.exe scripts\sync_rag.py
```

Or call `POST /api/v1/chat/sync` as an admin. Only schemes whose `content_hash` changed are re-embedded.

---

## 3. Privacy & Explainability

- **No PII in Vector DB:** `tbl_rag_document_chunks` stores only public scheme knowledge, rules, remedies, and official portal URLs.
- **Per-Request User Context:** If a `citizen_id` is linked, their profile summary and latest `EligibilityAssessment` statuses/scores are injected into the prompt for that request only.
- **Fast-Path:** Greetings and trivial inputs return immediately without calling embeddings or LLMs.
