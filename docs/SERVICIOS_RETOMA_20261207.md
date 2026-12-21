# Retomar Servicios y recibos — 7 de diciembre de 2026

El entorno está preparado para la prueba de uso con Salvador. La sesión interactiva de Clerk sigue pendiente; los resultados del ensayo sintético del 30 de noviembre se conservan como evidencia histórica.

## Punto de entrada

- Abrir https://axs-services-frontend-production.up.railway.app/dashboard/servicios
- Usar la cuenta existente `salvador.ruiz@synappssys.com`.
- Si al terminar el acceso aparece otro panel de AXS, abrir de nuevo el enlace anterior.
- Comunidad: **Servicios · Comunidad de prueba A**. Vivienda: **101 · autorizado**.

La cuenta conserva un vínculo particular vigente y una asignación de administración con autoridad FIRST_TIER para esa comunidad. La comprobación en la base acredita esa configuración; la prueba de inicio de sesión confirmará su correspondencia con la identidad de Clerk.

## Preparación comprobada hoy

| Comprobación | Resultado observado |
| --- | --- |
| Backend y frontend en Railway | Una réplica activa por servicio; sin incidencias ni despliegues pendientes |
| Health de API e interfaz | HTTP 200 en ambos |
| API de servicios sin sesión | HTTP 401 y Cache-Control private, no-store |
| Ruta de Servicios y recibos sin sesión | Dirige al inicio de sesión |
| Rama Neon del ensayo | ready; rama independiente del sandbox ARCO |
| Cuenta, asignación y vínculo particular | Activos; sin revocación ni vencimiento del vínculo |
| Políticas de lectura, carga y creación | Activas y vigentes en GOV |
| Ejemplo común | Agua común · Ejemplo ficticio; MXN 123.45; una versión registrada |
| PR #123 | Abierto, en borrador y sin fusionar |
| Revisiones desplegadas | Frontend 87f8f48; backend 64380c1; no se redesplegó durante esta preparación |

El runner anterior está detenido, sin cron ni réplica en ejecución. Esta retoma no reactiva pruebas automáticas ni crea recibos adicionales. No se modificaron datos ni permisos en la infraestructura durante la preparación.

## Recorrido acompañado

1. **Acceso.** Iniciar sesión y abrir Servicios y recibos. Comprobar que se ofrecen **Mi vivienda** y **Servicios comunes**. Si aparece un error, conservar el texto visible y revisar ese punto antes de continuar.
2. **Ejemplo común.** Elegir **Servicios comunes**, seleccionar la comunidad A en **Actuar desde** y el expediente **Agua común · Ejemplo ficticio**. Abrir el recibo **ENSAYO FICTICIO S2 20261130** y pulsar **Descargar versión 1**. Ese PDF ficticio sirve como archivo para el siguiente paso; su disponibilidad física actual se confirma al descargarlo.
3. **Expediente particular.** Elegir **Mi vivienda** y la vivienda **101 · autorizado** de la comunidad A. En **Nombre del servicio**, escribir **Luz · Prueba Salvador** y pulsar **Crear expediente**. Si ese expediente ya existe al retomar, seleccionarlo.
4. **Primera carga.** Abrir **Registrar un recibo**, usar los datos de la tabla siguiente y adjuntar el PDF descargado en el paso 2. Pulsar **Guardar recibo** y comprobar referencia, importe, fechas y versión 1.
5. **Historial.** Descargar la versión 1 del recibo particular. Abrir **Sustituir archivo**, adjuntar el mismo PDF ficticio y pulsar **Guardar nueva versión**. Comprobar versión 2 vigente y versión 1 sustituida; ambas deben poder descargarse. La indicación de archivo ya presente en ese expediente es esperada al reutilizarlo.
6. **Cambio de perspectiva.** Volver a **Servicios comunes** y comprobar que el expediente particular no se muestra en esa perspectiva. Volver a **Mi vivienda** y comprobar que reaparece el expediente propio.

### Datos de la carga particular

| Campo visible | Valor de prueba |
| --- | --- |
| Referencia del recibo | RETOMA-AXS-20261207 |
| Periodo inicial | 2026-12-01 |
| Periodo final | 2026-12-31 |
| Fecha de emisión | 2026-12-07 |
| Fecha de vencimiento | 2026-12-20 |
| Importe del recibo | 123.45 |
| Moneda | MXN |
| Archivo del recibo | PDF ficticio descargado en el paso 2 |

## Registro de aceptación

| Evidencia requerida | Estado al preparar la retoma |
| --- | --- |
| Inicio de sesión Clerk con la cuenta de Salvador | Pendiente de sesión interactiva |
| Ambas perspectivas visibles con esa sesión | Pendiente |
| Descarga del ejemplo común desde la interfaz | Pendiente |
| Creación/carga en el expediente particular | Pendiente |
| Historial y descarga de ambas versiones | Pendiente |
| Separación visible al cambiar de perspectiva | Pendiente |

Registrar cada resultado observado al ejecutar el recorrido. Los datos son ficticios; registrar recibos no confirma pago ni calcula saldo. La siguiente decisión será corregir lo que surja de la prueba o preparar la revisión para liberación.

## Continuidad técnica

- Implementación y revisión: https://github.com/B10sp4rt4n/MSP_AXS/pull/123
- Estado, recursos e historial del despliegue: [SERVICIOS_SANDBOX_20261130.md](SERVICIOS_SANDBOX_20261130.md).
- Contrato y límites de esta entrega: [SERVICIOS_RECIBOS_S2.md](SERVICIOS_RECIBOS_S2.md).
- Punto de partida del código al preparar: `f8fe1dc1d1b076b535afac6bf28b9eb4f4f4d1af`, rama `feat/services-aup-s1`.
- Cada servicio conserva su commit fijado. Publicar esta guía en la rama no despliega código ni cambia producción.
