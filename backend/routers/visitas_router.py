"""Visitas con autoridad GLOBAL, membresía MSP o scope de condominio.

Creación y listados autorizan el condominio antes de fijar contexto RLS.
Las operaciones por ID usan require_visita y restringen vivienda del residente.
La creación canónica y legacy comparten gobierno y registro EVENT.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from backend.core.security_denial import SecurityDenial
from sqlalchemy.orm import Session
from typing import List

# AUP_IDENTITY
from backend.core.auth.dependencies import get_current_user
from backend.db.core import Usuario, AccessLevel

# AUP_SCOPE

# AUP_GOV
from backend.core.gov.facade import puede_ejecutar_accion

# AUP_EVENT

# Infraestructura
from backend.db.core import get_core_db
from backend.db.gov import get_gov_db
from backend.core.scope.msp_boundary import require_visita, authorized_tenant_context
from backend.services import visita_service
from backend.services.alexa_notifications import programar_aviso
from backend.services.event_outbox import contexto_evento, rechazar_operacion
from backend.schemas.visita import VisitaCreate, VisitaResponse, RegistroCasetaCreate
from backend.schemas.reglas_acceso import AutorizarVisita
from backend.services.reglas_acceso import validar_reglas, obtener_reglas
from datetime import datetime

# DEPRECADO - Solo para endpoints no migrados aún
from backend.core.security import verificar_rol

router = APIRouter(prefix="/visitas", tags=["Visitas"])


@router.post("/pendiente/{condominio_id}", response_model=VisitaResponse)
def registrar_pendiente_caseta(condominio_id: str, data: RegistroCasetaCreate, request: Request,
    db: Session = Depends(get_core_db), current_user: Usuario = Depends(get_current_user),
    db_gov: Session = Depends(get_gov_db),
    _tenant: str = Depends(authorized_tenant_context(AccessLevel.GUARDIA))):
    verificar_rol(current_user, ["GUARDIA", "MSP_ADMIN", "ADMIN_CONDOMINIO"])
    if data.condominio_id != condominio_id:
        raise HTTPException(400, "El condominio del cuerpo no coincide con la ruta")
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    label, destino = visita_service.resolver_destino(db, condominio_id,
        destino_id=data.destino_id, casa_unidad=data.casa_unidad, motivo=data.destino_motivo)
    permitido, motivo = puede_ejecutar_accion(db=db, db_gov=db_gov, usuario=current_user,
        session_token=token, accion="crear_visita", tenant_id=condominio_id,
        metadata={"canal": "caseta_pendiente"})
    if not permitido:
        rechazar_operacion(db, current_user, token, condominio_id, "pending",
            detail=f"Gobierno denegó: {motivo}", status_code=403, accion="crear")
    return visita_service.crear_pendiente_caseta(db, data, condominio_id,
        casa_unidad=label, destino=destino, auditoria=contexto_evento(current_user, token,
            accion="crear", motivo="Visita pendiente registrada en caseta, sin autorizar ni registrar entrada"))


# ═══════════════════════════════════════════════════════════════════════════
# ENDPOINT MIGRADO FASE 6: POST /visitas/
# ═══════════════════════════════════════════════════════════════════════════

@router.post("/entrada/{condominio_id}", response_model=VisitaResponse)
def crear_visita_con_entrada(
    condominio_id: str,
    data: VisitaCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_core_db),
    current_user: Usuario = Depends(get_current_user),
    db_gov: Session = Depends(get_gov_db),
    _tenant: str = Depends(authorized_tenant_context(AccessLevel.GUARDIA)),
):
    verificar_rol(current_user, ["GUARDIA", "MSP_ADMIN", "ADMIN_CONDOMINIO"])
    return crear_visita(condominio_id, data, request, db, current_user, db_gov, _tenant,
                        entrada_inmediata=True, background_tasks=background_tasks)


@router.post("/{condominio_id}", response_model=VisitaResponse)
def crear_visita(
    condominio_id: str,                                          # PASO 2: tenant desde path
    data: VisitaCreate,
    request: Request,
    db: Session = Depends(get_core_db),
    current_user: Usuario = Depends(get_current_user),           # PASO 1: identidad
    db_gov: Session = Depends(get_gov_db),
    _tenant: str = Depends(authorized_tenant_context(AccessLevel.ADMIN_CONDOMINIO)),                  # PASO 3: SET app.tenant_id
    entrada_inmediata: bool = False,
    background_tasks: BackgroundTasks = None,
):
    """Crea dentro del condominio autorizado por GLOBAL, membresía MSP o scope.

    El gobierno permanece obligatorio. Un body con otro condominio se rechaza.
    """
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    
    if data.condominio_id != condominio_id:
        raise HTTPException(400, "El condominio del cuerpo no coincide con la ruta")

    label, destination = visita_service.resolver_destino(
        db, condominio_id, destino_id=data.destino_id,
        casa_unidad=data.casa_unidad, motivo=data.destino_motivo,
    )
    
    # ─────────────────────────────────────────────────────────────────────────
    # PASO 5: Evaluar gobierno (límites de política si aplica)
    # ─────────────────────────────────────────────────────────────────────────
    permitido, motivo_gov = puede_ejecutar_accion(
        db=db,
        usuario=current_user,
        session_token=token,
        accion="crear_visita",
        tenant_id=condominio_id,
        metadata={"visitante": data.nombre_visitante},
        db_gov=db_gov,
    )
    
    if not permitido:
        rechazar_operacion(db, current_user, token, condominio_id, "pending",
            detail=f"Gobierno denegó: {motivo_gov}", status_code=403, accion="crear",
            motivo="Gobierno denegó la creación de visita")

    # ─────────────────────────────────────────────────────────────────────────
    # PASO 6: Ejecutar acción de negocio
    # ─────────────────────────────────────────────────────────────────────────
    # Un GUARDIA no puede convertir una creación alternativa en autorización.
    autorizador_id = None
    if not entrada_inmediata:
        if current_user.rol == "GUARDIA":
            raise SecurityDenial(403, "El vigilante no puede emitir autorizaciones", reason="ROLE_DENIED")
        autorizador_id = current_user.usuario_id
    try:
        visita = visita_service.crear_visita(
            db, data, condominio_id=condominio_id, casa_unidad=label,
            entrada_inmediata=entrada_inmediata, destino=destination,
            autorizador_id=autorizador_id,
            auditoria=contexto_evento(current_user, token, accion="crear", motivo="Visita creada exitosamente"),
        )
    except HTTPException as exc:
        if exc.status_code in (400, 403):
            rechazar_operacion(db, current_user, token, condominio_id, "pending",
                detail=str(exc.detail), status_code=exc.status_code, accion="crear")
        raise
    
    # El evento de éxito queda persistido en CORE junto con la visita.
    if entrada_inmediata:
        programar_aviso(background_tasks, visita)
    return visita


# ═══════════════════════════════════════════════════════════════════════════
# ENDPOINT LEGACY (compatibilidad) - DEPRECADO
# ═══════════════════════════════════════════════════════════════════════════

@router.post("/", response_model=VisitaResponse, deprecated=True)
def crear_visita_legacy(
    data: VisitaCreate,
    request: Request,
    db: Session = Depends(get_core_db),
    usuario: Usuario = Depends(get_current_user),
    db_gov: Session = Depends(get_gov_db),
):
    """
    ⚠️ DEPRECADO: Usar POST /{condominio_id} en su lugar.
    
    Este endpoint se mantiene temporalmente para compatibilidad.
    Fecha de muerte: 2026-04-01
    """
    from backend.core.scope.msp_boundary import require_condominio
    from backend.core.tenant.context import _set_postgres_tenant
    require_condominio(db, db_gov, usuario, data.condominio_id, AccessLevel.ADMIN_CONDOMINIO)
    _set_postgres_tenant(db, data.condominio_id)
    return crear_visita(data.condominio_id, data, request, db, usuario, db_gov, data.condominio_id)


# ═══════════════════════════════════════════════════════════════════════════
# ENDPOINTS PENDIENTES DE MIGRACIÓN (usan verificar_rol - DEPRECADO)
# ═══════════════════════════════════════════════════════════════════════════
@router.get("/mis-visitas/{condominio_id}", response_model=List[VisitaResponse])
def mis_visitas(
    condominio_id: str,                                          # PASO 2: tenant desde path
    db: Session = Depends(get_core_db),
    current_user: Usuario = Depends(get_current_user),           # PASO 1: identidad
    _tenant: str = Depends(authorized_tenant_context(AccessLevel.RESIDENTE)),                  # PASO 3: SET app.tenant_id
):
    """
    ═══════════════════════════════════════════════════════════════════════════
    LISTAR MIS VISITAS — Endpoint Migrado FASE 6
    ═══════════════════════════════════════════════════════════════════════════
    
    FLUJO AUP COMPLETO:
      1. ✅ Identidad resuelta (get_current_user)
      2. ✅ Tenant resuelto (path param: condominio_id)
      3. ✅ SET app.tenant_id (authorized_tenant_context)
      4. ✅ Validar scope (RESIDENTE mínimo)
      5. ✅ Ejecutar acción (listar visitas)
    
    Lista visitas del residente en su condominio.
    RLS garantiza aislamiento multi-tenant.
    """
    # PASO 6: Ejecutar acción - RLS ya está activo
    visitas = visita_service.obtener_visitas_residente(
        db,
        condominio_id=condominio_id,
        casa_unidad=current_user.casa_unidad,
    )
    return visitas

# ---------------------------------------------------------
# Listar todas las visitas del condominio (admin / guardia) - MIGRADO FASE 6
# ---------------------------------------------------------
@router.get("/condominio/{condominio_id}", response_model=List[VisitaResponse])
def visitas_condominio(
    condominio_id: str,                                          # PASO 2: tenant desde path
    db: Session = Depends(get_core_db),
    current_user: Usuario = Depends(get_current_user),           # PASO 1: identidad
    _tenant: str = Depends(authorized_tenant_context(AccessLevel.GUARDIA)),                  # PASO 3: SET app.tenant_id
):
    """
    ═══════════════════════════════════════════════════════════════════════════
    LISTAR VISITAS DEL CONDOMINIO — Endpoint Migrado FASE 6
    ═══════════════════════════════════════════════════════════════════════════
    
    Lista todas las visitas del condominio.
    Requiere nivel GUARDIA (admin o guardia).
    RLS garantiza aislamiento multi-tenant.
    """
    # PASO 6: Ejecutar acción - RLS ya está activo
    visitas = visita_service.obtener_visitas_condominio(
        db, condominio_id
    )
    return visitas


# ---------------------------------------------------------
# Registrar salida (guardia / admin)
# ---------------------------------------------------------
@router.patch("/{visita_id}/entrada", response_model=VisitaResponse)
def registrar_entrada_manual(
    visita_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_core_db),
    db_gov: Session = Depends(get_gov_db),
    usuario: Usuario = Depends(get_current_user),
    condominio_id: str | None = None,
):
    verificar_rol(usuario, ["GUARDIA", "MSP_ADMIN", "ADMIN_CONDOMINIO"])
    visita = require_visita(db, db_gov, usuario, visita_id, AccessLevel.GUARDIA,
                           condominio_id=condominio_id)
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    tenant_id = visita.condominio_id
    def rechazar(detail):
        rechazar_operacion(db, usuario, token, tenant_id, visita_id, detail=detail,
                          accion="registrar", metadata={"visita_id": visita_id})

    if visita.estado not in ["pendiente", "activa"] or visita.entrada_registrada_en:
        rechazar("La visita ya tiene entrada o está finalizada")
    if visita.qr_token:
        rechazar("Esta visita requiere validar su QR")
    try:
        visita = visita_service.registrar_entrada(db, visita_id, auditoria=contexto_evento(
            usuario, request.headers.get("Authorization", "").replace("Bearer ", ""),
            motivo="Entrada manual registrada"))
    except HTTPException as exc:
        if exc.status_code in (400, 403):
            rechazar_operacion(db, usuario, token, tenant_id, visita_id,
                              detail=str(exc.detail), status_code=exc.status_code)
        raise
    programar_aviso(background_tasks, visita)
    return visita


@router.patch("/{visita_id}/salida")
def registrar_salida(
    visita_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_core_db),
    db_gov: Session = Depends(get_gov_db),
    usuario: Usuario = Depends(get_current_user),
    condominio_id: str | None = None,
):
    verificar_rol(usuario, ["GUARDIA", "MSP_ADMIN", "ADMIN_CONDOMINIO"])
    visita = require_visita(db, db_gov, usuario, visita_id, AccessLevel.GUARDIA,
                           condominio_id=condominio_id)
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    tenant_id = visita.condominio_id
    def rechazar(detail):
        rechazar_operacion(db, usuario, token, tenant_id, visita_id, detail=detail,
                          accion="registrar", metadata={"visita_id": visita_id})

    if visita.estado != "entrada_registrada" or not visita.entrada_registrada_en:
        rechazar(f"No se puede registrar salida en estado '{visita.estado}'")
    try:
        visita = visita_service.registrar_salida(db, visita_id, auditoria=contexto_evento(
            usuario, request.headers.get("Authorization", "").replace("Bearer ", ""),
            motivo="Salida registrada"))
    except HTTPException as exc:
        if exc.status_code == 400:
            rechazar(str(exc.detail))
        raise
    programar_aviso(background_tasks, visita)
    return {"status": "ok", "visita_id": visita_id, "estado": visita.estado,
            "salida_registrada_en": visita.salida_registrada_en}


# ---------------------------------------------------------
# Cancelar visita (residente / admin)
# ---------------------------------------------------------
@router.patch("/{visita_id}/cancelar")
def cancelar_visita(
    visita_id: str,
    request: Request,
    db: Session = Depends(get_core_db),
    db_gov: Session = Depends(get_gov_db),
    usuario: Usuario = Depends(get_current_user),
    condominio_id: str | None = None,
):
    if usuario.rol not in ["RESIDENTE", "MSP_ADMIN", "ADMIN_CONDOMINIO"]:
        raise SecurityDenial(403, "No autorizado", reason="ROLE_DENIED")
    level = AccessLevel.RESIDENTE if usuario.rol == "RESIDENTE" else AccessLevel.ADMIN_CONDOMINIO
    visita = require_visita(db, db_gov, usuario, visita_id, level,
                           own_unit=usuario.rol == "RESIDENTE", condominio_id=condominio_id)
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    tenant_id = visita.condominio_id
    def rechazar(detail):
        rechazar_operacion(db, usuario, token, tenant_id, visita_id, detail=detail,
                          accion="revocar", metadata={"visita_id": visita_id})

    if usuario.rol == "RESIDENTE":
        if visita.condominio_id != usuario.condominio_id or visita.casa_unidad != usuario.casa_unidad:
            raise SecurityDenial(403, "No autorizado para esta visita", reason="RESIDENCE_DENIED")
    if visita.estado in ["cancelada", "salida_registrada"]:
        rechazar(f"La visita ya está en estado '{visita.estado}'")
    try:
        visita_service.cancelar_visita(db, visita_id, estado_esperado=visita.estado,
            auditoria=contexto_evento(usuario, request.headers.get("Authorization", "").replace("Bearer ", ""),
                                      accion="revocar", motivo="Visita cancelada"))
    except HTTPException as exc:
        if exc.status_code == 400:
            rechazar(str(exc.detail))
        raise
    return {"status": "ok", "visita_id": visita_id, "estado": "cancelada"}


# ---------------------------------------------------------
# Obtener visita individual por ID
# ---------------------------------------------------------
@router.get("/{visita_id}", response_model=VisitaResponse)
def obtener_visita(
    visita_id: str,
    db: Session = Depends(get_core_db),
    db_gov: Session = Depends(get_gov_db),
    usuario: Usuario = Depends(get_current_user),  # AUP_SESSION validada
    condominio_id: str | None = None,
):
    visita = require_visita(db, db_gov, usuario, visita_id, AccessLevel.RESIDENTE,
                            own_unit=usuario.rol == "RESIDENTE", condominio_id=condominio_id)
    return visita_service.adjuntar_placas(db, [visita], visita.condominio_id)[0]


@router.patch("/{visita_id}/autorizar", response_model=VisitaResponse)
def autorizar_visita(visita_id: str, data: AutorizarVisita, request: Request,
                     condominio_id: str | None = None,
                     db: Session = Depends(get_core_db), db_gov: Session = Depends(get_gov_db),
                     usuario: Usuario = Depends(get_current_user)):
    if usuario.rol not in ["RESIDENTE", "ADMIN_CONDOMINIO", "MSP_ADMIN"]:
        raise SecurityDenial(403, "El vigilante no puede autorizar visitas", reason="ROLE_DENIED")
    level = AccessLevel.RESIDENTE if usuario.rol == "RESIDENTE" else AccessLevel.ADMIN_CONDOMINIO
    visita = require_visita(db, db_gov, usuario, visita_id, level,
                           own_unit=usuario.rol == "RESIDENTE", condominio_id=condominio_id)
    obtener_reglas(db, visita.condominio_id, bloquear=True)
    db.refresh(visita)
    if visita.solicitud_remota_id:
        raise HTTPException(409, "Responde desde la solicitud de acceso de la app")
    if visita.estado not in ["pendiente", "activa"] or visita.entrada_registrada_en:
        raise HTTPException(400, "Sólo se autoriza una visita pendiente de entrada")
    proposito = (data.proposito if data.proposito is not None else visita.proposito or "").strip() or None
    validar_reglas(db, visita.condominio_id, visita.tipo_visita, proposito)
    visita.proposito = proposito
    visita.autorizada_por = usuario.usuario_id
    visita.autorizada_en = datetime.utcnow()
    from backend.services.event_outbox import encolar_visita
    encolar_visita(db, visita, contexto_evento(usuario,
        request.headers.get("Authorization", "").replace("Bearer ", ""),
        accion="autorizar", motivo="Visita autorizada por residente o administración"))
    db.commit()
    db.refresh(visita)
    return visita


@router.get('/resumen-turno/{condominio_id}')
def resumen_turno(condominio_id: str, inicio: datetime, fin: datetime,
                  db: Session = Depends(get_core_db),
                  _tenant: str = Depends(authorized_tenant_context(AccessLevel.GUARDIA))):
    from datetime import timedelta
    from backend.services.resumen_turno import resumir
    from backend.services.qr_service import as_utc, utc_now
    if inicio.tzinfo is None or fin.tzinfo is None:
        raise HTTPException(422, 'Indica zona horaria en inicio y fin')
    inicio, fin = as_utc(inicio), as_utc(fin)
    if inicio >= fin or fin - inicio > timedelta(days=31) or fin > utc_now():
        raise HTTPException(422, 'El turno debe ser pasado, positivo y de máximo 31 días')
    return resumir(db, condominio_id, inicio, fin)
