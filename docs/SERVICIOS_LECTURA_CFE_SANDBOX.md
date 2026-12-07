# Lectura CFE · candidato para sandbox

En `Mi vivienda → expediente → recibo → Lectura del recibo`, el custodio del
expediente puede leer la versión PDF vigente y conservar una ficha **Pendiente
de confirmar**. El piloto no edita los datos registrados, no confirma pagos,
no descarga el archivo al navegador para analizarlo ni lo vuelve a cargar.
No habilita la lectura en expedientes comunes ni con permisos delegados.

El PDF se verifica mediante el flujo privado existente. El lector local sólo
acepta el formato PDF digital bimestral de CFE conocido, con máximo 2 MiB y
cuatro páginas. No usa IA ni OCR y, si no reconoce o no puede conciliar los
campos esenciales, no guarda una ficha. La portada y el total desglosado se
conservan por separado; las diferencias no se corrigen automáticamente.
La ficha omite nombre, domicilio, número de servicio, medidor, QR y texto crudo.
El historial usa la información impresa, no confirma pagos en AXS.

El borrador se guarda una sola vez por versión. Si se sustituye el PDF, una
lectura anterior no se muestra como vigente. El PDF y su historial permanecen
intactos. Sólo se anexa al outbox la evidencia de creación/consulta, sin
importes ni texto de recibos.

## Validación y activación posterior

1. Validar en PostgreSQL aislado con el rol de runtime: la migración
   `20261207_services_cfe_reading.sql` exige S1/S2; la tabla tiene RLS forzado
   y el runtime sólo SELECT/INSERT. Confirmar denegación entre tenants.
2. Si se autoriza activar, aplicar la migración sólo al CORE aislado de
   Servicios y recibos, desplegar el candidato al sandbox y configurar
   `AXS_SERVICES_CFE_READING_ENABLED=true` sólo allí. Está apagado por defecto.
3. Validar con cuenta nominada: PDF existente → ficha → no duplicados → recarga
   de la ficha → otra perspectiva sin acceso → sustitución sin ficha heredada.
   No activar en producción. No adjuntar el PDF real a GitHub, CI o pruebas.

El sandbox conserva sus revisiones desplegadas hasta una autorización de
activación. La confirmación humana de la ficha queda fuera de esta entrega.
