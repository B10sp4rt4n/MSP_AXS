# Tesorería: conciliación dentro del portal AXS

Módulo de producto con liberación inicial en el portal piloto de Servicios. La ruta `/dashboard/tesoreria` usa Clerk y se abre desde la tarjeta Tesorería del inicio, del Panel Admin y desde Servicios y recibos.

## Alcance

Reporte financiero agregado con PDF privado, transcripción validada, comparativo y observaciones. Se separan ingresos nuevos, apartados, flujo mensual y saldo acumulado. Cada observación admite notas, estados, soportes y versiones conservadas. Las validaciones financieras requieren seleccionar documentos de la misma observación; el PDF original no sirve como evidencia adicional de sí mismo.

El comparativo mensual ofrece barras agrupadas de ingresos nuevos y egresos, una línea de cierre acumulado con referencia a cero, apartados por fondo, detalle del mes y tabla de cifras exactas. Los filtros desde/hasta actualizan gráficas, tarjetas y tabla. El cierre conserva el arrastre de la fuente; nunca se suma el saldo anterior a la barra de ingresos. Los apartados no se agregan a la barra de egresos. Las variaciones se comparan con el mes calendario anterior disponible en la fuente y no dividen entre cero.

Las marcas de mes muestran observaciones aún no validadas y abren su aclaración, restableciendo la búsqueda y el filtro de estados. Las observaciones generales permanecen accesibles y un mismo caso se cuenta una sola vez. Las gráficas admiten foco, teclado y selección táctil; la tabla mantiene los importes exactos y el CSV se identifica expresamente como exportación del reporte completo. No se generan movimientos financieros ni indicadores de facturas a partir del PDF agregado.

Descargas JSON, CSV y archivos autorizadas, con no-store/nosniff, SHA-256 y revalidación de acceso antes de entregar bytes. El reporte pertenece al residencial y no se asocia a una casa de referencia ni genera cargos, pagos o adeudos por vivienda. La importación rechaza reference_casa_id con valor. Cuotas individuales, gastos/facturas y validación fiscal quedan para entregas posteriores.

## Habilitación y autorización

AXS_TREASURY_ENABLED monta el backend únicamente con esquema y almacenamiento privado verificados. NEXT_PUBLIC_TREASURY_ENABLED habilita la entrada del portal. Cada condominio necesita treasury_settings.enabled, una asignación expresa treasury_access y políticas TENANT vigentes por acción.

Las asignaciones consulta y conciliador no cambian roles globales. Requieren un scope AUP ADMIN_CONDOMINIO vigente del mismo usuario y residencial, además de la asignación financiera expresa. Un residente no accede a esta Tesorería común, incluso si tiene una asignación financiera por error. Un rol global o membresía MSP tampoco reemplaza la responsabilidad administrativa del residencial. La procedencia contractual de scopes administrativos delegados, revocaciones, políticas y configuración se revalidan por operación. La consulta individual del residente será una capacidad separada, limitada a su vivienda.

Las cinco tablas tienen FORCE RLS y política de tenant. Configuración y asignaciones son de solo lectura para runtime; reportes y aclaraciones permiten SELECT/INSERT; documentos solo permiten pasar de pending a ready. El arranque no crea tablas de Tesorería: la migración es explícita. La bandeja CORE/outbox registra hechos y versiones sin copiar importes, notas, archivos ni contenido financiero a EVENT.

## Fuente e importación

Los PDFs y sus cifras no se incluyen en el repositorio público. La importación exige acceso conciliador, política treasury.import, PDF estático y ReportInput. La transcripción conserva valores reportados y genera observaciones; no acredita por sí sola saldo bancario o validez contable.

scripts/import_treasury_pilot.py recibe el sobre privado AXS_TREASURY_PILOT_DATA y el PDF en AXS_TREASURY_PILOT_PDF_00... con cantidad AXS_TREASURY_PILOT_PDF_PARTS. Verifica APP_ENV=development, endpoint y bases CORE/GOV/EVENT, liberación piloto, autorización e integridad. No crea usuarios, políticas, asignaciones ni esquema. La auditoría identifica deployment_import; no representa una sesión Clerk interactiva. Los reintentos conservan reportes y aclaraciones.

Después de confirmar la carga se vacían las variables de importación. Un sobre vacío no hace cambios. Se utiliza el espacio axs-treasury del Blob privado existente; las intenciones persistentes permiten recuperar un almacenamiento confirmado antes de su acuse en CORE. Límites iniciales: 100 documentos / 100 MiB por residencial, 10 MiB por archivo.

## Verificación y promoción

Pruebas HTTP con FastAPI, JWT AUP, SQLAlchemy, auditoría y almacén privado de prueba: aislamiento entre tenants/convivientes, consulta, revocaciones, políticas, configuración, procedencia MSP, reintentos, integridad, versiones, conflictos, exports y límites. Regresión de Servicios S1/S2, lectura CFE y configuración de desarrollo. Build Next.js y tipos; las claves públicas de fixture solo se usan localmente, el despliegue conserva Clerk de desarrollo.

En el piloto real se comprueban el rol axs_core_app, FORCE RLS y ausencia de filas de otro tenant. El predespliegue verifica el esquema, importa el reporte autorizado y descarga el PDF con hash idéntico. Esa comprobación no sustituye la sesión Clerk manual del operador.

La promoción usa el mismo código y migración revisados. Se activan expresamente políticas/asignaciones por condominio y se decide el traslado del expediente validado. La etiqueta piloto/productivo no demuestra aceptación operativa ni activa otros residenciales.
