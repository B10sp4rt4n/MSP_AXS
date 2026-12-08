# Piloto AXS y WhatsApp mediante dot

Preparado el 8 de diciembre de 2026, horario de Ciudad de México.
Base de código revisada: `76bc9d619836f0872241741570fb7974e51d2bf6` de `B10sp4rt4n/MSP_AXS`.

## Resultado y alcance

AXS ya cuenta con el negocio necesario para los tres recorridos. Este candidato
añade un ensayo autenticado de sus mensajes y un ejercicio HTTP reproducible con
CORE/EVENT/GOV sintéticos. La conexión existente del usuario es WhatsApp con su
dot; no se ha acreditado una cuenta de WhatsApp Business Platform/API.

El transporte dot–WhatsApp y su automatización siguen sin verificar. El ensayo
no manda mensajes, no lee conversaciones de WhatsApp y no consume una cola de
GitHub. Preparar un JSON en un repositorio tampoco verifica al remitente.

## Matriz verificada

| Pieza | Evidencia del código | Estado |
| --- | --- | --- |
| Aviso de llegada | `solicitudes_acceso_router.py`, `solicitudes_acceso.py`: solicitud durable, destinatarios fijados, vigencia y respuesta | Negocio existente; texto de aviso ensayado |
| Invitación | `POST /preregistro/crear`: residencia, reglas, GOV, visita, QR y auditoría | Creación existente; borrador ensayado y creación HTTP sintética comprobada |
| Entrada y salida | `visitas_router.py`, `qr_router.py`: transiciones físicas separadas y controles de estado | Consultas del piloto filtran vivienda exacta y últimas 24 horas |
| Celular y referencia WhatsApp | `identity_router.py`: dato declarado, verificación vacía al cambiarlo | No es un vínculo de canal verificado ni consentimiento de notificaciones |
| Alexa | Adaptador y vinculación independientes | No se reutilizan credenciales ni se afirma entrega física |
| Dot-Calls | Al revisar `main`, contiene solamente README | Acceso desde ChatGPT comprobado en esta conversación; capacidad de dot pendiente |
| Producción | No se consulta ni modifica en el ensayo | Sin despliegues, migraciones ni envíos |

## Los tres recorridos para revisar

| Persona | Solicitud o evento | Respuesta propuesta | Acción efectiva |
| --- | --- | --- | --- |
| Caseta → residente | Solicitud de una visita pendiente | “Tienes una visita esperando en caseta. Abre AXS para revisar y responder.” | Sesión AXS → bandeja existente → decisión explícita → caseta confirma movimiento |
| Residente | “Invita a Ana mañana a las diez” | Pedir fecha, hora con zona y tipo faltantes; mostrar borrador y ventana QR | En esta etapa el residente ingresa el borrador en el formulario existente y confirma allí |
| Residente | “¿Ya entró o salió mi visita?” | Hasta cinco visitas con entrada y salida registradas y fechas CDMX | Lectura de su vivienda; ausencia de salida no afirma presencia física |

El texto libre y el audio son una experiencia propuesta para dot. El endpoint de
ensayo recibe datos estructurados: no incluye transcripción, interpretación de
“mañana”, desambiguación por nombre ni conversaciones automáticas implementadas.
La fecha del borrador debe incluir zona horaria y confirmarse antes de crear.

## Ejecutar el ensayo local

Con las dependencias backend instaladas y desde la raíz del repositorio:

```bash
python scripts/rehearsal_whatsapp_pilot.py > /tmp/axs-whatsapp-rehearsal.json
python -m pytest tests/test_whatsapp_pilot.py tests/test_solicitudes_acceso.py -q -o addopts=''
```

El script sobrescribe las URLs de DB **en su propio proceso antes de importar el
backend**, crea SQLite desechables y bloquea el transporte HTTP externo. No
acepta una URL remota como argumento. La salida JSON sólo contiene ejemplos
sintéticos, comprobaciones y textos de conversación; no incluye JWT, teléfono,
QR, documento ni datos de usuarios reales. La evidencia de la ejecución está en
`pilots/whatsapp/rehearsal-result.json`.

Pruebas específicas: `tests/test_whatsapp_pilot.py`. Cubren vigencia, aislamiento
por vivienda/tenant, destinatarios originales, residencia revocada, datos de
perfil sin autoridad, campos extra, modo live rechazado, auditoría y recuperación.
El ensayo de invitación crea un QR por la ruta canónica, comprueba que todavía
no existe entrada, permite escaneo por caseta y después registra salida.

## Endpoint de preparación

`POST /whatsapp/piloto/preview`, con la sesión AUP vigente de un residente.

Variables nuevas, apagadas/vacías por defecto:

```dotenv
AXS_WHATSAPP_PILOT_ENABLED=false
AXS_WHATSAPP_PILOT_CONDOMINIOS=
```

Sólo habilitar en ensayo y con un catálogo explícito de condominios. No se añade
una excepción pública al guard AUP. Recuperación continúa bloqueando la ruta.
La identidad y vivienda se reconstruyen desde AXS y se revalidan en cada consulta;
el mensaje no puede elegir usuario, tenant, vivienda, teléfono o credencial.

Contrato versionado: `pilots/whatsapp/command.schema.json`. Admite exclusivamente
`avisar_visita`, `preparar_invitacion`, `consultar_movimientos` y `mode=rehearsal`.
La vigencia del sobre es como máximo cinco minutos. El aviso además exige que la
solicitud original siga pendiente y vigente, con los mismos destinatarios y visita.
La vigencia de la solicitud AXS sigue siendo la existente: no se prolonga por
leer, simular, recibir o reenviar un mensaje. Antes de usar un canal real hay que
medir su demora frente al tiempo disponible para responder.

La respuesta indica expresamente `external_sent=false`,
`invitation_created=false`, `physical_access_changed=false` y
`Cache-Control: private, no-store`. El borrador tiene un horizonte de siete días
**propio del piloto** y muestra la ventana QR ya vigente en AXS: 30 minutos antes
y 60 después de la hora programada. El formulario actual no precarga el borrador
desde el enlace: ese paso se conserva manual en esta primera entrega.

La preparación genera auditoría en EventOutbox. No guarda cuerpos de mensajes,
nombres, celulares ni QR en el nuevo evento; repetir una preparación no crea
visitas ni autoriza movimientos. Cada consulta sigue siendo un acto auditable.

## Intercambio con Dot-Calls

La propuesta de contrato y la prueba de capacidades se preparan en una rama de
revisión del repositorio privado Dot-Calls. No se coloca una orden activa en
`main`. GitHub conserva especificaciones y ejemplos sintéticos; el historial de
visitas, teléfonos y credenciales permanece fuera de ese repositorio.

Primero se debe observar, con un archivo sintético y una referencia exacta de
rama/commit, si dot puede:

1. Leer el archivo y devolver el identificador de prueba por WhatsApp.
2. Escribir una respuesta en una rama con el mismo identificador, si tiene escritura.
3. Contestar sólo después de que el usuario le escribe o también iniciar un aviso.
4. Ejecutar en segundo plano y con qué demora, si existe esa capacidad.

Un “sí puedo” del asistente es una declaración, no evidencia de ejecución. Un
commit de respuesta acredita escritura en GitHub; recibir el mensaje en el
teléfono acredita ese tramo de entrega. La lectura de WhatsApp no autoriza una
visita. Si dot no admite alguna capacidad, conservar esa limitación y evaluar
después un adaptador oficial; no se contrató ni configuró otro servicio aquí.

## Dependencias para el piloto con teléfono real

| Dependencia | Estado | Evidencia para cerrarla |
| --- | --- | --- |
| Leer y responder por dot | Pendiente | Prueba sintética observada desde WhatsApp y commit asociado cuando sea posible |
| Avisos proactivos | Pendiente | Mensaje recibido sin una solicitud inmediata; medir demora y restricciones |
| Vincular identidad externa con AXS | Pendiente | Vinculación autenticada y prueba de control del canal, sin usar sólo un teléfono declarado |
| Consentimiento y revocación del canal | Pendiente | Consentimiento específico para avisos y baja efectiva; separado del perfil |
| Entrega durable | Pendiente | Outbox separado, identificador estable por destinatario/evento, expiración y tratamiento de respuestas inciertas |
| Confirmación de invitaciones | Manual en AXS | Para automatizar, confirmar datos y añadir idempotencia durable antes de reintentar creación |
| Prueba de dos viviendas y revocación | Cubierta localmente; teléfono pendiente | A recibe sólo A, B sólo B, cambio de ocupante y baja bloquean entregas posteriores |
| Aislamiento PostgreSQL del nuevo recorrido | Aún sin ejecución acreditada | Ensayo con rol sin bypass y FORCE RLS en un entorno desechable antes de habilitarlo |
| Cuenta/condominio reales del piloto | Sin seleccionar | Elegir explícitamente residente, vivienda y dispositivo de prueba |

No se activa creación automática desde GitHub: `POST /preregistro/crear` no
ofrece en este recorrido una clave idempotente de creación. Si se pierde una
respuesta, no debe reintentarse a ciegas. La cola futura necesita un estado de
resultado incierto y conciliación, además de autorización vigente al ejecutar.

## Criterios de aceptación para avanzar

- Los tres recorridos y cruces de vivienda pasan el ensayo; ninguna preparación modifica acceso físico.
- Aviso resuelto/vencido se suprime; se distinguen preparado, enviado, aceptado, entregado, leído y decidido.
- El transporte de dot tiene evidencia observable; no se atribuyen capacidades por compartir dueño de plataforma.
- La vinculación y baja del canal mantienen el alcance de AUP y el consentimiento específico.
- El ensayo real usa un residente/una vivienda elegidos y luego dos viviendas para comprobar aislamiento.
- Los borradores se revisan antes de crear; no hay ejecución de instrucciones arbitrarias del repositorio.

Este PR prepara y verifica el ensayo. No acredita un despliegue, un envío a
WhatsApp, una prueba física de caseta, vinculación con dot ni una entrega a teléfono.

## Preparación de una llegada para Muse

La evidencia posterior de Dot-Calls PR #1 conserva un aviso sintético coincidente
reenviado por Salvador. Muse reportó detener después su vigilancia de GitHub;
el control remoto quedó inactivo. Esa muestra no acredita una conexión continua
con AXS ni permite asumir que el vigilante sigue ejecutándose.

`python scripts/prepare_muse_arrival.py` ejecuta la creación de una solicitud por
la ruta HTTP de caseta y su preview con la sesión del residente sintético. Comprueba
rechazo de otra vivienda/tenant, solicitud pendiente, auditoría persistida y
ausencia de autorización o entrada. Se detiene antes de decidir o registrar
movimientos, a diferencia del ensayo de los tres recorridos.

El resultado contiene `control` compatible con el archivo `trigger-probe.json`
del vigilante anterior, siempre **inactivo**, y `evidence` con digest del preview.
Sólo sale un texto genérico rotulado PRUEBA, un identificador y un código de
cotejo. No se copian nombres, vivienda, usuario, teléfono, token ni QR. La vigencia
es el mínimo entre la solicitud y el preview, sin extender los cinco minutos de AXS.
Repreparar la misma fuente conserva el mismo identificador, código y mensaje.

Para observar la entrega: Muse debe confirmar primero la reactivación de su
vigilante en la conversación existente; generar entonces un evento fresco,
publicarlo con `active=true` y `armed_at` vigente, cotejar la recepción con Salvador
y desactivar el control. Si vence, no se envía ni se renueva automáticamente.
Preparar/publicar no prueba recepción ni deduplicación en Muse.

Este incremento une las rutas HTTP de AXS con la preparación del evento de prueba.
La base local se descarta al terminar: el snapshot pendiente no puede revalidarse
como una visita operativa después. No incluye publicador automático, outbox de
entrega, vinculación real de residente, consentimiento de canal ni despliegue.
Estos pendientes deben resolverse antes de usar solicitudes de personas reales.
