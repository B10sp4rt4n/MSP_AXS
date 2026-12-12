# App instalada y operación de caseta · San Luis

El servicio `axs-resident-gateway` utiliza las mismas conexiones CORE, EVENT y
GOV que el servicio operativo `web`, mediante referencias de Railway. Parte del
commit operativo `ab5e02a6944e87bb2b557ca90a12208447e841a2` y mantiene al vigilante
en su servicio y despliegue actuales. No importa `backend.main` ni ejecuta DDL.

La confianza entre instancias es explícita y limitada: firma RS256 del emisor
`https://vocal-bee-4163.clerk.accounts.dev`, subject
`user_3Jxx0xKxi59fgRM9YCEUPGXsuRb` y authorized party
`https://axs-services-frontend-production.up.railway.app`. Ese contexto se
vincula únicamente al usuario operativo
`8cc2f1dc-de70-4413-a3a0-3b70008e65af`, cuyo vínculo Clerk operativo debe seguir
siendo `user_3KvHKOeBiNlb6nuqETboYCfhN3V`, con rol RESIDENTE, scope activo,
condominio `condo_b6b00ba13ba5` y casa `casa_727d0f6630` / Pensamientos 36.
No hay vinculación por email ni aceptación de JWT locales en los endpoints.

La API publica únicamente creación, consulta, recuperación de QR, cancelación,
autorización y bandeja de solicitudes del residente, junto con consulta de
reglas y reloj. Reutiliza los handlers operativos y sus controles GOV, destino,
vigencia, autorización y auditoría. No publica escaneo/registro de entradas,
salidas del guardia, administración, login local o configuración de reglas.
La caseta consume el mismo `AXS|visita_id|token` guardado en la visita real.

`resident_gateway_operations` conserva el identificador de reintento, hash del
cuerpo y visita generada, sin duplicar el QR. La tabla tiene RLS forzado y una
política limitada al residencial y residente vinculados. La creación usa una
transacción exterior y savepoints para que los commits del servicio canónico
no dejen una visita huérfana si falla el mapeo o la respuesta. Repetir la misma
operación recupera la visita original; cambiar su cuerpo devuelve 409.

Aplicar `migrations/20261212_resident_gateway_operations.sql` como owner de CORE
operativo. El runtime conserva el rol `axs_core_app`; EVENT/GOV utilizan sus
roles operativos sin superusuario ni bypass RLS. El gate
`scripts/check_resident_gateway.py` verifica endpoint, identidad, scope,
reglas de gobierno, permisos, RLS y claves públicas sin crear visitas.

El backend instalado valida también la identidad y vivienda del piloto y
reenvía únicamente las rutas autorizadas, conservando el token Clerk original.
Un error operativo se muestra como error; no crea una invitación en la base
aislada. La app conserva origen, instalación y consentimiento push. Para
suspender el enlace se deshabilita el gateway manteniendo el proxy activo, de
modo que la app reciba 503 y no vuelva a producir QR aislados.

Pruebas: firma/emisor/subject/origen, sesión ausente/local, cambio de scope,
tenant ajeno, denegación GOV, reintentos, recuperación/cancelación, consumo del
QR por el handler real del guardia y salida. PostgreSQL desechable valida
competencia entre solicitudes, rollback después de commits internos y RLS.
El ensayo móvil prueba recuperación y reintento con la misma operación.
La prueba física de cámara en caseta requiere una invitación real del usuario;
los ensayos automáticos no se presentan como entradas físicas.
