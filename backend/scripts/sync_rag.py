"""CLI script to sync schemes from Supabase PostgreSQL into pgvector RAG chunks."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import AsyncSessionLocal
from app.services.rag_service import generate_chat_response, sync_schemes_to_rag


async def main() -> None:
    async with AsyncSessionLocal() as db:
        stats = await sync_schemes_to_rag(db, force=False)
        print("RAG Sync Stats:", stats)

        sample = await generate_chat_response(
            db=db,
            message="Which scholarships are available for students and what documents are needed?",
        )
        print("LLM Provider used:", sample["provider"])
        print("Rewritten query:", sample["rewritten_query"])
        print("Sources:", [s["scheme_name"] for s in sample["sources"]])
        print("Answer preview:\n", sample["answer"][:500])


if __name__ == "__main__":
    asyncio.run(main())
