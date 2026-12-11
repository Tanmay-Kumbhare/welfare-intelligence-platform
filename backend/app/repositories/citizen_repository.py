"""
Citizen repository — async SQLAlchemy queries for citizen domain tables.
No business logic here; only data access.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.models.citizen import CitizenMaster, DemographicProfile, FinancialProfile, LocationProfile
from app.schemas.citizen import (
    _CORE_FIELDS,
    _FACT_SYNC_KEYS,
    CitizenCreate,
    CitizenUpdate,
)


class CitizenRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, data: CitizenCreate) -> CitizenMaster:
        """Create a citizen master record with all sub-profiles."""
        citizen = CitizenMaster(
            full_name=data.full_name,
            date_of_birth=data.date_of_birth,
            gender=data.gender,
            mobile_number=data.mobile_number,
            email_id=data.email_id,
            citizen_type=data.citizen_type,
            profile_types=data.profile_types,
        )
        self.db.add(citizen)
        await self.db.flush()  # Get citizen_id without committing

        demographic = DemographicProfile(
            citizen_id=citizen.citizen_id,
            **data.demographic.model_dump(),
        )
        financial = FinancialProfile(
            citizen_id=citizen.citizen_id,
            **data.financial.model_dump(),
        )
        location = LocationProfile(
            citizen_id=citizen.citizen_id,
            **data.location.model_dump(),
        )
        self.db.add_all([demographic, financial, location])
        await self.db.flush()
        await self.db.refresh(citizen)
        return citizen

    async def create_for_user(
        self, user_id: uuid.UUID, data: dict
    ) -> CitizenMaster:
        """Create an owned citizen profile for an authenticated user."""
        from app.schemas.citizen import CitizenCreate

        payload = CitizenCreate.model_validate(data)
        citizen = CitizenMaster(
            full_name=payload.full_name,
            date_of_birth=payload.date_of_birth,
            gender=payload.gender,
            mobile_number=payload.mobile_number,
            email_id=payload.email_id,
            citizen_type=payload.citizen_type,
            profile_types=payload.profile_types,
            owning_user_id=user_id,
        )
        self.db.add(citizen)
        await self.db.flush()

        demographic = DemographicProfile(
            citizen_id=citizen.citizen_id,
            **payload.demographic.model_dump(),
        )
        financial = FinancialProfile(
            citizen_id=citizen.citizen_id,
            **payload.financial.model_dump(),
        )
        location = LocationProfile(
            citizen_id=citizen.citizen_id,
            **payload.location.model_dump(),
        )
        self.db.add_all([demographic, financial, location])
        await self.db.flush()
        await self.db.refresh(citizen)
        return citizen

    async def get_identity_by_owning_user(self, user_id: uuid.UUID) -> CitizenMaster | None:
        """Fetch only the citizen master row owned by a user (no sub-profile joins)."""
        result = await self.db.execute(
            select(CitizenMaster)
            .where(CitizenMaster.owning_user_id == user_id)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_identity_by_id(self, citizen_id: uuid.UUID) -> Optional[CitizenMaster]:
        """Fetch only the citizen master row by ID (no sub-profile joins)."""
        result = await self.db.execute(
            select(CitizenMaster)
            .where(CitizenMaster.citizen_id == citizen_id)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_by_owning_user(self, user_id: uuid.UUID) -> CitizenMaster | None:
        """Fetch the citizen profile owned by an authenticated user in a single joined query."""
        result = await self.db.execute(
            select(CitizenMaster)
            .where(CitizenMaster.owning_user_id == user_id)
            .options(
                joinedload(CitizenMaster.demographic_profile),
                joinedload(CitizenMaster.financial_profile),
                joinedload(CitizenMaster.location_profile),
                selectinload(CitizenMaster.education_records),
            )
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, citizen_id: uuid.UUID) -> Optional[CitizenMaster]:
        """Fetch a citizen with all sub-profiles eagerly loaded via single joined query."""
        result = await self.db.execute(
            select(CitizenMaster)
            .where(CitizenMaster.citizen_id == citizen_id)
            .options(
                joinedload(CitizenMaster.demographic_profile),
                joinedload(CitizenMaster.financial_profile),
                joinedload(CitizenMaster.location_profile),
                selectinload(CitizenMaster.education_records),
            )
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def exists(self, citizen_id: uuid.UUID) -> bool:
        """Lean existence check — identity columns only, no relationship
        loading. Used by flows that only need to verify the citizen row."""
        result = await self.db.execute(
            select(CitizenMaster.citizen_id).where(
                CitizenMaster.citizen_id == citizen_id
            ).limit(1)
        )
        return result.scalar_one_or_none() is not None

    def _apply_partial_update(self, citizen: CitizenMaster, provided: dict) -> CitizenMaster:
        """Shared update core: persists only the fields the client sent
        (exclude_unset semantics). Full payloads behave exactly like the old
        wholesale replacement; wizard step payloads touch a subset and leave
        the rest of the stored profile untouched. Marks
        ``citizen._fact_fields_changed`` so the service layer can skip the
        expensive fact resync when no eligibility field moved."""
        fact_changed = False

        for key, value in provided.items():
            if key in _CORE_FIELDS:
                old = getattr(citizen, key)
                changed = old != value
                setattr(citizen, key, value)
                fact_changed = fact_changed or (changed and key != "email_id")
            elif key in ("demographic", "financial", "location"):
                subattr = f"{key}_profile"
                target = getattr(citizen, subattr)
                if target is None:
                    target = {"demographic": DemographicProfile, "financial": FinancialProfile,
                              "location": LocationProfile}[key](citizen_id=citizen.citizen_id)
                    setattr(citizen, subattr, target)
                    self.db.add(target)
                if value is None:
                    continue
                # Plain dict (partial step payload) or model_dump of the section.
                section = dict(value) if not hasattr(value, "model_dump") else value.model_dump(exclude_unset=True)
                for field, val in section.items():
                    if hasattr(target, field):
                        old = getattr(target, field)
                        changed = old != val
                        setattr(target, field, val)
                        fact_changed = fact_changed or changed

        if provided:
            citizen.profile_version = (getattr(citizen, "profile_version", 1) or 1) + 1
            citizen.updated_at = func.clock_timestamp()

        if "profile_types" in provided:
            flag_modified(citizen, "profile_types")
        if citizen.demographic_profile and citizen.demographic_profile.type_specific_metadata is not None:
            flag_modified(citizen.demographic_profile, "type_specific_metadata")
        if citizen.location_profile and citizen.location_profile.current_address is not None:
            flag_modified(citizen.location_profile, "current_address")

        setattr(
            citizen,
            "_fact_fields_changed",
            fact_changed and bool(set(provided.keys()) & _FACT_SYNC_KEYS),
        )
        return citizen

    def _guarantee_subprofiles(self, citizen: CitizenMaster) -> None:
        """Singleton sub-profile rows are mandatory once a citizen exists
        (the completeness calculation reads them directly)."""
        if citizen.demographic_profile is None:
            citizen.demographic_profile = DemographicProfile(citizen_id=citizen.citizen_id)
            self.db.add(citizen.demographic_profile)
        if citizen.financial_profile is None:
            citizen.financial_profile = FinancialProfile(citizen_id=citizen.citizen_id)
            self.db.add(citizen.financial_profile)
        if citizen.location_profile is None:
            citizen.location_profile = LocationProfile(citizen_id=citizen.citizen_id)
            self.db.add(citizen.location_profile)

    async def update(self, citizen_id: uuid.UUID, data: CitizenUpdate) -> Optional[CitizenMaster]:
        """Update the existing authoritative citizen and one-to-one profiles.

        ``data`` accepts a validated CitizenUpdate/CitizenCreate (its
        exclude_unset set decides what is persisted) or a plain dict of
        already-extracted fields for partial saves."""
        citizen = await self.get_by_id(citizen_id)
        if citizen is None:
            return None

        fields_set = getattr(data, "model_fields_set", None)
        provided = (
            {f: getattr(data, f) for f in fields_set}
            if fields_set is not None
            else data.model_dump()
        )
        self._guarantee_subprofiles(citizen)
        self._apply_partial_update(citizen, provided)

        await self.db.flush()
        return citizen

    async def update_for_user(
        self, user_id: uuid.UUID, data: dict
    ) -> Optional[CitizenMaster]:
        """Update the citizen profile owned by an authenticated user."""
        from app.schemas.citizen import CitizenUpdate

        citizen = await self.get_by_owning_user(user_id)
        if citizen is None:
            return None
        payload = CitizenUpdate.model_validate(data)
        fields_set = getattr(payload, "model_fields_set", set())
        provided = {f: getattr(payload, f) for f in fields_set}
        self._guarantee_subprofiles(citizen)
        self._apply_partial_update(citizen, provided)

        await self.db.flush()
        return citizen

    async def get_full_profile(self, citizen_id: uuid.UUID) -> Optional[CitizenMaster]:
        """
        Fetch a citizen with all sub-profiles, education records, and facts.
        Used by the eligibility engine which needs every profile field.
        """
        result = await self.db.execute(
            select(CitizenMaster)
            .where(CitizenMaster.citizen_id == citizen_id)
            .options(
                joinedload(CitizenMaster.demographic_profile),
                joinedload(CitizenMaster.financial_profile),
                joinedload(CitizenMaster.location_profile),
                selectinload(CitizenMaster.education_records),
                selectinload(CitizenMaster.profile_facts),
            )
        )
        return result.scalar_one_or_none()
