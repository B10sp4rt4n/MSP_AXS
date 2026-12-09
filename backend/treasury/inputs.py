from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

Cents = Annotated[StrictInt, Field(ge=0, le=10**12)]
SignedCents = Annotated[StrictInt, Field(ge=-10**12, le=10**12)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class MonthInput(Input):
    id: str = Field(pattern=r'^20\d{2}-(0[1-9]|1[0-2])$')
    label: str = Field(min_length=1, max_length=30)
    opening: SignedCents
    maintenance: Cents
    regularizations: Cents
    extraordinary: Cents
    expenses: Cents
    yearEndFund: Cents
    gardenFund: Cents
    reportedFunds: SignedCents
    reportedIncome: SignedCents
    reportedClosing: SignedCents
    security: Cents = 0
    gardening: Cents = 0


class ExtraObservation(Input):
    case_id: str = Field(pattern=r'^[a-z0-9-]{1,80}$')
    title: str = Field(min_length=5, max_length=160)
    category: str = Field(min_length=3, max_length=80)
    period: str = Field(min_length=3, max_length=80)
    finding: str = Field(min_length=15, max_length=2000)
    action: str = Field(min_length=15, max_length=2000)
    requires_support: bool = True


class ReportInput(Input):
    report_id: UUID
    title: str = Field(min_length=5, max_length=160)
    period_start: date
    period_end: date
    reference_casa_id: str | None = Field(default=None, max_length=100)
    currency: Literal['MXN', 'USD'] | None = None
    months: list[MonthInput] = Field(min_length=1, max_length=60)
    extra_observations: list[ExtraObservation] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def period_and_months(self):
        if self.period_end < self.period_start:
            raise ValueError('El periodo no es válido')
        ids = [m.id for m in self.months]
        if ids != sorted(set(ids)):
            raise ValueError('Los meses deben ser únicos y estar ordenados')
        if any(not (self.period_start.replace(day=1) <= date.fromisoformat(m.id + '-01') <= self.period_end) for m in self.months):
            raise ValueError('Hay meses fuera del periodo del reporte')
        if len({o.case_id for o in self.extra_observations}) != len(self.extra_observations):
            raise ValueError('Las observaciones adicionales deben ser únicas')
        return self


class ReviewInput(Input):
    review_id: UUID
    base_version: Annotated[StrictInt, Field(ge=0)]
    status: Literal['pendiente', 'en_revision', 'validada']
    note: str = Field(min_length=15, max_length=6000)
    method: Literal['pdf_fuente', 'soporte_adjunto'] = 'pdf_fuente'
    document_ids: list[UUID] = Field(default_factory=list, max_length=30)

    @field_validator('document_ids')
    @classmethod
    def unique_documents(cls, values):
        if len(values) != len(set(values)):
            raise ValueError('El respaldo no puede repetirse')
        return values
