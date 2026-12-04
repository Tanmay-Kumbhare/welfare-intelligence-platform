"""One-off timing benchmark for the step-by-step save flow.

Times against the configured (remote) database:
  1. keepalive-registered citizen creation (row + profiles only)
  2. an intermediate-step update with skip_fact_sync=True
  3. the same update with skip_fact_sync=False (runs the full fact sync)
Then deletes the test citizen. Run from backend/: python scripts/bench_step_save.py
"""
import asyncio
import time
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.schemas.citizen import (
    CitizenCreate,
    CitizenUpdate,
    DemographicProfileCreate,
    FinancialProfileCreate,
    LocationProfileCreate,
)
from app.services.citizen_service import CitizenService

_TestSession = async_sessionmaker(
    create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool),
    expire_on_commit=False,
)


def _ms(label: str, t0: float) -> None:
    print(f"{label}: {(time.perf_counter() - t0) * 1000:.0f} ms")


async def main() -> int:
    async with _TestSession() as session:
        service = CitizenService(session)

        create = CitizenCreate(
            full_name="Bench Step Save",
            date_of_birth=date(2000, 1, 1),
            gender="MALE",
            mobile_number="9000000099",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            demographic=DemographicProfileCreate(social_category="OBC"),
            financial=FinancialProfileCreate(annual_income=100000.0),
            location=LocationProfileCreate(state="Maharashtra", district="Pune",
                                           pincode="411005", area_type="URBAN"),
        )

        cid = None
        try:
            t0 = time.perf_counter()
            res = await service.register_citizen(create)
            _ms("register (row + profiles, no fact sync)", t0)
            cid = res.citizen_id

            # Step-3-style intermediate save (financial section only).
            step3 = CitizenUpdate(financial=FinancialProfileCreate(annual_income=250000.0))
            t0 = time.perf_counter()
            await service.update_citizen(cid, step3, skip_fact_sync=True)
            _ms("update  (skip_fact_sync=True, partial financial)", t0)

            # Final-submit-style update: full payload without the flag.
            full = CitizenUpdate(
                demographic=DemographicProfileCreate(social_category="OBC"),
                financial=FinancialProfileCreate(annual_income=250000.0),
                location=LocationProfileCreate(state="Maharashtra", district="Pune",
                                               pincode="411038", area_type="URBAN"),
            )
            t0 = time.perf_counter()
            await service.update_citizen(cid, full, skip_fact_sync=False)
            _ms("update  (full payload incl. fact sync)", t0)
        finally:
            if cid is not None:
                await session.execute(
                    text("DELETE FROM tbl_citizen_master WHERE citizen_id = :cid"),
                    {"cid": str(cid)},
                )
                await session.commit()
                print("cleanup: test citizen deleted")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
