"""Validación de reglas en CORE, compartida por acceso manual y QR.

El bloqueo de la fila del condominio serializa cambios de configuración y
entradas. Nunca se toma autorización ni configuración del cuerpo del vigilante.
"""
from fastapi import HTTPException
from backend.db.core import Condominio
from backend.schemas.reglas_acceso import ReglasAcceso


def obtener_reglas(db, condominio_id, *, bloquear=False):
    query = db.query(Condominio).filter(Condominio.condominio_id == condominio_id)
    if bloquear:
        query = query.populate_existing().with_for_update()
    condo = query.one_or_none()
    if condo is None:
        raise HTTPException(404, "Condominio no encontrado")
    return condo, ReglasAcceso.model_validate(condo.reglas_acceso or {})


def validar_reglas(db, condominio_id, tipo_visita, proposito, *, entrada=False,
                   autorizada_por=None, autorizada_en=None, fecha_visita=None):
    _, reglas = obtener_reglas(db, condominio_id, bloquear=True)
    if not reglas.exigir_proposito and not reglas.exigir_autorizacion:
        return
    # Un tipo desconocido no puede utilizarse para evadir un filtro activo.
    if tipo_visita not in {"eventual", "frecuente", "visita_personal", "proveedor", "entrega"}:
        raise HTTPException(400, "Tipo de visita no reconocido para las reglas de este condominio")
    if tipo_visita not in reglas.tipos_visita:
        return
    if reglas.exigir_proposito and not (proposito or "").strip():
        raise HTTPException(403, "Este condominio exige el propósito de la visita")
    if entrada and reglas.exigir_autorizacion and (not autorizada_por or not autorizada_en):
        raise HTTPException(403, "Sin autorización previa: entrada no permitida")
    if entrada and reglas.exigir_autorizacion:
        from backend.services.qr_service import ventana_visita, utc_now
        if fecha_visita is None:
            raise HTTPException(403, "La autorización requiere fecha y hora de visita")
        inicio, fin = ventana_visita(fecha_visita)
        if not inicio <= utc_now() < fin:
            raise HTTPException(403, "La autorización está fuera de su horario de acceso")


def validar_identificacion_entrada(db, condominio_id, visita=None):
    """La evidencia se comprueba en CORE; nunca se acepta una marca del cliente."""
    _, reglas = obtener_reglas(db, condominio_id, bloquear=True)
    if not reglas.exigir_identificacion_sin_preregistro or (visita and visita.qr_token):
        return
    if visita is not None:
        from backend.db.core import Evidencia
        from backend.services.identificacion_conservacion import lookup, assert_readable
        rows = db.query(Evidencia).filter_by(visita_id=visita.visita_id,
            categoria="identificacion").with_for_update().all()
        if (len(rows) == 2 and {row.sub_tipo for row in rows} == {"ine_frente", "ine_reverso"}
                and all(row.archivo_url and row.hash_sha256
                    and (row.metadata_json or {}).get("storage") == "vercel_blob_private"
                    and not row.metadata_json.get("purge_status") for row in rows)
                and rows[0].metadata_json.get("captura_id")
                and rows[0].metadata_json.get("captura_id") == rows[1].metadata_json.get("captura_id")):
            assert_readable(lookup(db, visita, lock=True))
            return
    raise HTTPException(403, "Guarda el frente y reverso de la identificación antes de confirmar la entrada sin prerregistro")
