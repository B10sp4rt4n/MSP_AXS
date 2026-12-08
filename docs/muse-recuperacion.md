# Recuperación de avisos MUSE — candidato del 8-dic-2026

## Comportamiento preparado

Un fallo temporal al leer GitHub antes del PUT conserva el aviso como queued.
Los siguientes ciclos reintentan con espera creciente de 30 a 300 segundos,
hasta ocho intentos y dentro de su vigencia. Se respeta Retry-After o el
restablecimiento del límite de GitHub; un rate limit sin esa información
espera al menos un minuto. La pausa queda en CORE y también detiene otros
avisos del mismo vínculo después de reiniciar el worker.

Un 401/403 sin rate limit, un 404 o un control malformado siguen requiriendo
intervención. El nuevo código no reactiva estados blocked de una versión
anterior porque su error genérico no permite determinar la causa.

Si se pierde la respuesta después de intentar el PUT, se conserva uncertain.
La conciliación consulta el historial y cada control en su SHA exacto. Sólo
una coincidencia positiva del event_id y del contrato de publicación registra
el commit existente como published, sin hacer otro PUT. No encontrarlo,
recibir una respuesta inválida o agotar las páginas nunca autoriza republicar.

La conciliación está limitada a un aviso por ciclo y tres páginas de diez
versiones; fija las páginas posteriores al primer commit obtenido. Su reserva
persistente dura diez minutos y evita repetir consultas tras un reinicio.
La búsqueda automática termina al vencer el aviso; lo que no pueda resolverse
continúa uncertain para revisión. No se agregan tablas ni servicios.

En publicaciones conciliadas, published_at es la fecha del commit (precisión
de segundos) y error_code=reconciled_from_history identifica que procede del
historial. El campo no representa acuse de MUSE ni recepción en WhatsApp.

## Verificación

Las pruebas usan rutas HTTP reales de la aplicación con datos ficticios,
SQLite temporal en archivo y GitHub simulado. Se comprueban reapertura de la
base, recuperación de 503/timeouts de lectura, límite de intentos, 403/429,
Retry-After, pausa persistente entre avisos, respuesta perdida del PUT,
coincidencia positiva en historia, paginación fijada, ausencia de coincidencia,
separación por vínculo/tenant, revocación y vencimiento antes de reintentar.

Comando ejecutado con TESTING=1 y bases locales:

```bash
python -m pytest -o addopts= -q --tb=short --maxfail=1 \
  tests/test_muse_bridge_recovery.py \
  tests/test_muse_recovery_transport.py \
  tests/test_muse_event_source.py \
  tests/test_muse_github_publisher.py \
  tests/test_muse_pairing.py
```

El resultado de la ejecución final se registra en la descripción del PR.
No se inyectaron fallas en producción ni se reenviaron avisos reales. La
concurrencia de la conciliación sobre PostgreSQL no se ejecutó en este entorno;
se conserva la selección por tenant/vínculo, el bloqueo de fila y la reserva
persistente antes de consultar GitHub.

## Aplicación de la parte MUSE

La auditoría posterior aclaró que el vigilante es una tarea de agente cuyas
instrucciones están en lenguaje natural; no existe un script independiente que
esta entrega pueda parchear o desplegar desde AXS.

El reemplazo está preparado en
[Dot-Calls PR #2](https://github.com/B10sp4rt4n/Dot-Calls/pull/2), documento
pilots/axs-whatsapp/watcher-recovery-v2.md, commit
9189afd6cc04bc0cd28333c14516779c6332b802. Debe aplicarse dentro de MUSE a la
tarea existente, conservando el cursor, los IDs, los pendientes y el término
original del 10-dic-2026 a las 10:51:27 de Ciudad de México.

El cambio compara el cursor antes de paginar, captura el pendiente y el avance
en una escritura atómica y separa pendiente de emisión confirmada. También
conserva resultados uncertain cuando MUSE no puede verificar la salida de una
ejecución. Una respuesta final de agente y la actualización de su estado no
forman una transacción; mover la marca de visto a otro punto no garantiza por
sí solo entrega exactamente una vez.

Estado de aplicación: candidato AXS probado, pendiente de integrar/desplegar.
Las instrucciones de MUSE están publicadas para lectura; falta su confirmación
de actualización y de la prueba administrativa sin reenvíos. Los tiempos y
hallazgos de la auditoría inicial se conservan en docs/validation y describen
el código desplegado antes de esta corrección.
