"""Strict service commands; identity, custody and balances are server-owned."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class AccountInput(StrictInput):
    account_id: UUID
    alias: str = Field(min_length=1, max_length=120)


class RelationshipInput(StrictInput):
    relationship_id: UUID
    usuario_id: str = Field(min_length=1, max_length=100)
    casa_id: str = Field(min_length=1, max_length=100)
    kind: Literal['propietario', 'ocupante', 'autorizado']
    source_ref: str = Field(min_length=1, max_length=200)
    valid_from: AwareDatetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    valid_until: AwareDatetime | None = None

    @model_validator(mode='after')
    def period(self):
        if self.valid_until is not None and self.valid_until <= self.valid_from:
            raise ValueError('La vigencia final debe ser posterior al inicio')
        return self


class RevocationInput(StrictInput):
    expected_version: int = Field(ge=1)


class BillInput(StrictInput):
    operation_id: UUID
    bill_id: UUID
    reference: str = Field(min_length=1, max_length=120)
    period_start: date
    period_end: date
    issued_on: date
    due_on: date
    amount: Decimal = Field(ge=0, max_digits=16, decimal_places=2)
    currency: Literal['MXN', 'USD'] = 'MXN'

    @model_validator(mode='after')
    def period(self):
        if self.period_end < self.period_start:
            raise ValueError('El periodo final debe ser posterior al inicial')
        return self


class VersionInput(StrictInput):
    operation_id: UUID
    expected_version: int = Field(ge=1)


class ReadingReviewInput(StrictInput):
    decision: Literal['confirmed', 'needs_review']


class AmountGrantInput(StrictInput):
    grant_id: UUID
    recipient_id: str = Field(min_length=1, max_length=100)
