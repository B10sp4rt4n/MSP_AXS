# Servicios y recibos S2: carga privada y consulta

Entrega implementada sobre S1 (`9e0f423`). El estado de las verificaciones del
HEAD final se registra en el PR. Esta entrega prepara código y migraciones;
no activa condominios ni modifica despliegues o bases reales.

## Recorrido implementado

La ruta `/dashboard/servicios` requiere sesión Clerk. Ofrece Mi vivienda y
Servicios comunes; las opciones proceden de CORE y no de un rol enviado por el
navegador. Cambiar identidad, vivienda, condominio o expediente desmonta el
estado anterior y cancela solicitudes pendientes. Los errores tienen acción
de actualización y no se presentan como listas vacías exitosas.

Se puede crear un expediente con alias, registrar recibos manualmente y cargar
un PDF, JPEG o PNG de hasta 10 MiB. El recibo conserva referencia, periodo,
emisión, vencimiento, importe decimal y moneda MXN/USD. Las fechas son DATE;
los instantes de historia son UTC y la pantalla usa la zona del condominio.
No se interpreta el registro como confirmación de pago.

Cada sustitución añade una versión; la anterior queda identificada como
sustituida y sigue disponible para personas autorizadas. La sustitución cambia
el archivo, no los datos financieros del recibo. Se comprueban extensión,
MIME, estructura, límites y contenido activo de PDF; las imágenes se vuelven a
codificar sin EXIF. Un hash repetido genera aviso exclusivamente dentro del
mismo expediente autorizado para lectura.

Los administradores con Authority FIRST_TIER de ese condominio y política
`relationship.validate` pueden declarar o revocar vínculos usando personas y
viviendas existentes. Un scope ADMIN_CONDOMINIO por sí solo no valida vínculos.
La fuente y el validador se conservan; no se infiere propiedad u ocupación de
la asignación heredada de casa. Esta autoridad tampoco concede lectura de
expedientes particulares existentes.

## Persistencia y autorización

- S1 conserva su contrato por expediente. S2 comprueba además el encadenamiento
  condominio → expediente → recibo → versión → objeto de almacenamiento.
- `service_bills` guarda datos del recibo; `service_document_versions`, versiones
  inmutables; `service_uploads`, intención, integridad, clave privada y estado.
  `service_storage_limits` fija límites positivos de bytes y archivos por
  condominio; sin configuración no se admiten cargas.
- Las tablas usan FORCE RLS. El runtime no borra recibos ni versiones y no
  modifica custodia, contenido de archivos, importes o procedencia de vínculos.
  Sólo puede avanzar versión actual, estado de carga y revocación de vínculo,
  con triggers que restringen sus transiciones.
- Se serializan escrituras por expediente con un advisory lock transaccional;
  la reserva de capacidad por condominio usa el bloqueo del catálogo existente.
  No se concede UPDATE sobre custodia para obtener un bloqueo de lectura.
- No se exponen URLs del proveedor. El backend descarga bytes privados, verifica
  SHA-256 y tamaño, y vuelve a autorizar antes de la entrega. Las respuestas
  usan no-store, nosniff y descarga como attachment; los bytes no se entregan
  si cambia el permiso durante el I/O del almacén.

Cada operación exitosa confirma su cambio y evento en una transacción CORE.
La entrega a EVENT usa el worker existente y puede quedar pendiente. La
integridad del archivo no equivale a una certificación de custodia inmutable:
el hash histórico existente no cubre todos los metadatos adicionales.

## Reintentos y cargas incompletas

El navegador conserva el identificador del intento al reintentar el mismo
comando y archivo. Antes de escribir al proveedor se confirma una intención
con clave privada única, fingerprint del comando y hash normalizado. Se libera
la transacción antes del I/O remoto. Un fallo o una respuesta perdida no borra
un objeto que pudiera estar ya confirmado por otro reintento.

La asociación final comprueba otra vez permisos y versión esperada. Los
reintentos coincidentes recuperan la versión existente; un cuerpo diferente o
una versión concurrente producen conflicto. Las intenciones pendientes siguen
reservando cuota, incluso si el proveedor falla, hasta su recuperación o
limpieza.

El mantenimiento explícito puede retirar hasta 25 cargas sin asociación y con
más de una hora. Primero confirma `cleanup_pending`, luego elimina el objeto,
y después confirma `deleted`. Una caída conserva el estado para reanudar la
limpieza. Nunca selecciona versiones asociadas. No se instala un cron ni se
hereda el borrado periódico de identificaciones.

## Activación y configuración

1. Aplicar como propietario de CORE las migraciones S1 y luego S2, inicialmente
   en un sandbox aislado. La migración no habilita el módulo para nadie.
2. Configurar `service_storage_limits` por condominio mediante operación de
   gobierno controlada; el runtime sólo consulta esos límites. No hay valores
   productivos creados por esta entrega.
3. Configurar las políticas TENANT versionadas de S1, más `service.create` y,
   sólo para validadores, `relationship.validate`. El mantenimiento de cargas
   exige su política propia `document.cleanup`. Mantener las relaciones y
   la autoridad explícita correspondientes.
4. Confirmar un almacén Vercel Blob privado con `BLOB_READ_WRITE_TOKEN` en el
   backend. Se usa el namespace separado `axs-servicios`, sin reutilizar las
   evidencias o los plazos de identificaciones.
5. Habilitar `AXS_SERVICES_ENABLED=true` en backend sólo después de comprobar el
   esquema. El arranque exige PostgreSQL migrado, runtime sin privilegios
   elevados, columnas restringidas, RLS y triggers. `create_all` excluye siempre
   las ocho tablas del dominio; nunca aplica estas migraciones.
6. En el frontend, configurar `NEXT_PUBLIC_API_URL` y compilar con
   `NEXT_PUBLIC_SERVICES_ENABLED=true` para mostrar el acceso en Inicio. No se
   usa un fallback productivo al faltar el destino del nuevo cliente.
7. Activar únicamente el condominio de ensayo con datos sintéticos y comprobar
   Clerk + UI + API + Blob privado antes de aceptar operadores reales.

Ambas banderas quedan deshabilitadas por defecto. No se ejecutó esta secuencia
en infraestructura real durante la preparación del código.

## Evidencia de verificación

Las pruebas de API usan sesiones JWT locales sintéticas y validación real de
identidad, relaciones, permisos, datos y outbox. El almacén de objetos es un
adaptador sintético; se comprueba también el contrato privado del SDK.

El gate PostgreSQL aplica el SQL real dos veces en esquemas desechables, con
propietario y runtime separados; cubre grants por columna, RLS, fallos reales
del outbox, revocación desde otra conexión y carreras de versiones/reintentos.
El recorrido Chromium usa componentes reales, HTTP de loopback y PostgreSQL
real. Se sustituye el proveedor Clerk y el almacén de objetos; no es una sesión
Clerk real ni una prueba de conectividad con Vercel Blob.

El frontend se verifica con TypeScript y ESLint. Las capturas de CI contienen
sólo identidades y recibos ficticios. El entorno local no permite abrir sockets,
por lo que la prueba PostgreSQL/navegador conectada corresponde al gate de CI.

## Alcance siguiente

Pagos/aportaciones, publicaciones, permisos compartidos desde UI y conservación
productiva del expediente corresponden a S3/S4. No se activa cobro, conciliación,
OCR o borrado de documentos. Antes del piloto real sigue siendo necesaria la
verificación integrada con Clerk y el almacén privado configurado del sandbox.
