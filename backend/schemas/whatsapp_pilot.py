"""Structured rehearsal commands. Identity and destination never come from chat."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ArrivalCommand(StrictModel):
    action: Literal["avisar_visita"]
    solicitud_id: UUID


class InvitationCommand(StrictModel):
    action: Literal["preparar_invitacion"]
    nombre_visitante: str = Field(min_length=2, max_length=120)
    fecha_visita: AwareDatetime
    tipo_visita: Literal["eventual", "frecuente", "visita_personal", "proveedor", "entrega"]
    proposito: str | None = Field(default=None, max_length=500)

    @field_validator("nombre_visitante")
    @classmethod
    def name_without_controls(cls, value):
        if any(ord(c) < 32 for c in value):
            raise ValueError("Nombre sin caracteres de control")
        return " ".join(value.split())


class MovementCommand(StrictModel):
    action: Literal["consultar_movimientos"]
    visita_id: str | None = Field(default=None, min_length=1, max_length=100)


Command = Annotated[ArrivalCommand | InvitationCommand | MovementCommand, Field(discriminator="action")]


class PilotEnvelope(StrictModel):
    version: Literal["axs-whatsapp-pilot-v1"]
    mode: Literal["rehearsal"]
    request_id: UUID
    expires_at: AwareDatetime
    command: Command

    @field_validator("expires_at")
    @classmethod
    def fresh_envelope(cls, value):
        if value <= datetime.now(timezone.utc):
            raise ValueError("Solicitud de ensayo vencida")
        return value
