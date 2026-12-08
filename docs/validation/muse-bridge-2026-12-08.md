# Validación del puente GitHub con MUSE — 8 de diciembre de 2026

Este informe conserva el resultado observado del código desplegado
ab5e02a6944e87bb2b557ca90a12208447e841a2. El candidato posterior y sus pruebas
se describen en [Recuperación de avisos MUSE](../muse-recuperacion.md).

## Dictamen

El puente publicó los nueve avisos de visitas examinados una vez por evento y los
nueve aparecen emitidos una vez en el reporte de MUSE. Los dos códigos de
vinculación también coinciden. No se observaron duplicados ni avisos faltantes
en esta muestra; esto no acredita entrega al teléfono ni garantiza envío único
durante una falla.

La recuperación es **parcial**. La cola de AXS conserva los eventos y los
pendientes normales al reabrir su base; un fallo temporal de lectura de GitHub
deja un aviso bloqueado sin recuperación automática. Las escrituras ambiguas
requieren conciliación. MUSE reporta guardar un evento como visto antes de
emitirlo, lo que puede impedir recuperarlo si falla después.

MUSE reportó a las **13:54:55 de Ciudad de México** el error
`last_processed_commit not found after paginating (max 10 pages)`.
Una consulta independiente de la primera página del historial encontró ese
mismo cursor, `249dba03482b1af76b7fd79652f26feb6b915e72`, en el primer resultado.
Hay una inconsistencia en la lectura del vigilante que debe investigarse;
su causa exacta no está identificada sin acceder a su implementación.

## Alcance y fuentes

- Código desplegado de AXS: `ab5e02a6944e87bb2b557ca90a12208447e841a2`.
  Servicio Railway `web`, despliegue `52b7c793-c166-4fe4-8f18-b7020a03ba00`,
  observado en estado SUCCESS.
- CORE de producción consultado en modo de lectura: proyecto Neon MSP_AXS,
  rama production, base neondb. Se limitó la consulta al vínculo que contiene
  el aviso `muse_20797132c90d472d975203454f3f8679`.
- [Historial de controles en GitHub](https://github.com/B10sp4rt4n/Dot-Calls/commits/codex/axs-muse-residencial-48h/pilots/axs-whatsapp/trigger-probe.json).
  Se leyó cada control en su commit exacto.
- Reporte de auditoría de MUSE reenviado por Salvador en esta conversación.
  Sus horas de emisión y su estado interno son datos reportados, no registros
  leídos directamente por esta revisión.
- [Evidencia estructurada](muse-bridge-2026-12-08.json), sin nombres, teléfonos,
  códigos de vinculación ni direcciones de vivienda.

Se consultaron datos operativos y se añadieron pruebas y documentación.
No se alteraron producción, el vigilante ni los controles activos; no se
reenviaron avisos ni se simularon movimientos en una vivienda real.

## Resultado por objetivo

| Objetivo | Resultado | Evidencia y límite |
| --- | --- | --- |
| Una captura por evento de AXS | Verificado en la muestra y pruebas | Nueve eventos fuente, nueve avisos, nueve commits; restricción UNIQUE(binding_id, event_uid) presente en producción. |
| Una publicación de AXS por aviso | Verificado en la muestra y pruebas | Nueve intentos para nueve avisos; persistir el éxito evita repetirlo al reabrir la base. |
| Sin duplicados de MUSE | Sin duplicados observados | Once IDs y commits coincidentes en el reporte reenviado. No se ejecutó una repetición controlada ni un reinicio real de MUSE. |
| Recuperar eventos acumulados en AXS | Verificado en prueba aislada | Tres eventos acumulados se capturan y publican al reabrir una base SQLite persistente. |
| Recuperar un conflicto HTTP 409 | Verificado en prueba aislada | Se conserva el pendiente y el segundo intento crea un solo commit. |
| Recuperar una falla temporal de lectura HTTP 503 | No cumple recuperación automática | El aviso queda blocked aunque GitHub vuelva a estar disponible. |
| Recuperar una escritura incierta o un worker interrumpido | Requiere conciliación | El aviso queda uncertain para evitar publicar dos veces. |
| Recuperar commits sobrescritos en MUSE | Hay evidencia de dos recuperados | MUSE reporta recorrer el historial; los dos avisos publicados a las 11:42:18 y 11:42:39 aparecen emitidos a las 11:43:23. Su código y persistencia no se inspeccionaron. |
| Recuperar un aviso después de marcarlo como visto en MUSE | Riesgo identificado | Según MUSE, el ID se registra en seen_event_ids antes de emitir. Una falla posterior puede bloquear el reenvío. No se inyectó esa falla en MUSE. |
| Tiempos hasta emisión | Estimados por cotejo de relojes | Nueve avisos: promedio 62.6 s, mínimo 27.2 s, máximo 83.3 s desde el evento AXS hasta la emisión reportada por MUSE. |
| Recepción en teléfono | No medida | No hay hora de recepción ni acuse de WhatsApp disponible para esta revisión. |

Los nueve avisos en CORE estaban published, cada uno con attempts=1 y sin
error_code. La consulta del vínculo no encontró estados pendientes; esto
describe el corte observado y no permite predecir fallas posteriores.

## Tiempos por aviso

Todas las horas siguientes corresponden al 8-dic-2026 en America/Mexico_City.
El tiempo AXS → confirmación GitHub usa created_at y published_at de AXS.
El tiempo AXS → emisión MUSE combina el reloj de AXS con horas reportadas por
MUSE a precisión de segundos; no se verificó sincronización entre ambos.
Los commits de GitHub tienen precisión de segundos. Los tiempos se redondean
a una décima y deben interpretarse como estimaciones, no como un SLA.

| event_id | Evento AXS | Commit GitHub | Emisión MUSE reportada | AXS → confirmación GitHub | AXS → emisión MUSE |
| --- | --- | --- | --- | --- | --- |
| `muse_d7215d27cf374537bda75e8aa806d493` | 11:14:54 | 11:15:03 | 11:15:22 | 9.4 s | 27.2 s |
| `muse_aed6ee0e2945490fbcc8d647f944e024` | 11:14:54 | 11:15:07 | 11:16:18 | 13.6 s | 83.1 s |
| `muse_9c8dfa7cbcb8427f967925fdcec36dd7` | 11:18:28 | 11:18:47 | 11:19:22 | 19.9 s | 53.7 s |
| `muse_9f911e3d477b4bfd8e638d904171c8b9` | 11:31:51 | 11:32:04 | 11:32:29 | 14.3 s | 37.4 s |
| `muse_9adac9a126844027a41a9e6306b907e6` | 11:42:14 | 11:42:18 | 11:43:23 | 5.4 s | 68.5 s |
| `muse_0d0c537d6f5a411b903120a68b3148cc` | 11:42:14 | 11:42:39 | 11:43:23 | 26.1 s | 68.4 s |
| `muse_3e76d960034f4f22873025a50957354e` | 11:44:27 | 11:44:39 | 11:45:41 | 13.2 s | 73.9 s |
| `muse_e135346c10f8408c87041293a3996a51` | 12:10:58 | 12:11:14 | 12:12:22 | 16.8 s | 83.3 s |
| `muse_20797132c90d472d975203454f3f8679` | 13:28:23 | 13:28:31 | 13:29:31 | 8.8 s | 67.8 s |

En AXS, la confirmación de publicación tardó **14.2 s en promedio**, con rango
**5.4–26.1 s**. Desde la fecha del commit hasta la emisión reportada por MUSE,
el promedio fue **49.9 s**, con rango **19–71 s**.
No deben sumarse ambos promedios: la confirmación local de GitHub ocurre
después de la fecha del commit. El cálculo total usa directamente los extremos.

Los códigos de vinculación se analizaron por separado:
`3d5cf1e27092` se emitió a las 11:07:19, 46 s después del commit;
`9e6a5acd89ec` se emitió a las 11:08:26, 77 s después.
No tienen una fila de aviso de visita y no se incluyen en el promedio de nueve.

## Pruebas ejecutadas

**42 pruebas aprobadas: 36 existentes y seis nuevas.**

Las seis nuevas usan rutas HTTP de AXS, una base SQLite temporal en archivo,
motores/sesiones independientes al reabrirla y un GitHub simulado con
httpx.MockTransport. Validan persistencia y manejo de fallas en el código de AXS:

1. Un aviso queued se publica al reabrir la base y su éxito no se repite.
2. Tres eventos acumulados antes de capturar se recuperan al reabrirla.
3. Un conflicto HTTP 409 se reintenta y produce un solo commit.
4. Una falla temporal HTTP 503 antes de escribir deja blocked sin recuperación.
5. Un commit cuya respuesta se pierde queda uncertain y no se repite.
6. Un aviso reclamado por un worker interrumpido queda uncertain y no se publica.

Las pruebas 4–6 reproducen límites conocidos; que pasen no significa que la
recuperación completa esté resuelta. Estas pruebas no simulan el proceso real de
MUSE, el proveedor de WhatsApp, ni la concurrencia PostgreSQL de SKIP LOCKED.

Comando ejecutado con dependencias aisladas y TESTING=1:

```bash
python -m pytest -o addopts= -q --tb=short --maxfail=1 \
  tests/test_muse_bridge_recovery.py \
  tests/test_muse_event_source.py \
  tests/test_muse_github_publisher.py \
  tests/test_muse_pairing.py
```

Resultado: `42 passed in 4.96s`.

## Correcciones recomendadas, en orden

1. **Resolver el cursor de MUSE.** Conservar respaldo del estado y comprobar la
   primera página antes de paginar. Si el cursor coincide con el primer commit,
   terminar la corrida con cero novedades. No borrar seen_event_ids ni
   retroceder el cursor para resolver el error: podría repetir avisos.
   Una lista vacía, un error HTTP y un cursor ausente son situaciones distintas.
   Si se pagina, fijar el commit de cabecera y comprobar explícitamente el
   resultado de cada página antes de avanzar.

2. **Separar pendiente, envío intentado, emitido e incierto en MUSE.** Persistir
   el aviso pendiente antes de avanzar el cursor; seen_event_ids por sí solo no
   prueba que se emitió. Si se pierde el resultado de un envío, conciliarlo
   usando un identificador del mensaje o la capacidad del proveedor antes de
   reenviar. Mover simplemente la marca a después del envío tampoco garantiza
   envío único si el proceso se interrumpe entre enviar y guardar.

3. **Reintentar fallas temporales anteriores a la escritura en AXS.** Diferenciar
   un timeout o 429/5xx al leer, donde ningún PUT ocurrió, de un error de
   configuración/permisos. Reintentar los primeros con espera y límite de
   intentos dentro de la vigencia. Conservar la conciliación para resultados
   ambiguos después de iniciar el PUT.

4. **Conciliar estados uncertain con el historial.** Si se encuentra el event_id
   exacto, registrar el commit existente sin republicarlo. No concluir que no se
   publicó sólo por agotar un límite de páginas.

5. **Cerrar la prueba real con MUSE tras las correcciones.** Un evento repetido,
   dos eventos acumulados durante una pausa y una reanudación con estado
   persistente. Usar eventos de prueba etiquetados y registrar commit,
   detección, envío y acuse disponible, sin generar entradas/salidas físicas.
   La recuperación del incidente de paginación y la ausencia de duplicados
   durante ese ensayo son condiciones para considerar estable el puente.
