-- Apply only to MSP_AXS production CORE as owner. No visit data is modified.
-- Create the login separately with read_only access to axs_resident_p36 only.
CREATE SCHEMA IF NOT EXISTS axs_resident_p36;

CREATE OR REPLACE VIEW axs_resident_p36.authorized_home
WITH (security_barrier=true) AS
SELECT u.usuario_id FROM public.usuarios u
WHERE u.usuario_id='8cc2f1dc-de70-4413-a3a0-3b70008e65af'
  AND u.rol='RESIDENTE' AND u.condominio_id='condo_b6b00ba13ba5'
  AND u.casa_id='casa_727d0f6630' AND u.casa_unidad='Pensamientos 36'
  AND EXISTS (SELECT 1 FROM public.user_tenant_scope s
      WHERE s.usuario_id=u.usuario_id AND s.tenant_id=u.condominio_id
        AND s.estado='ACTIVO' AND s.access_level='RESIDENTE');

CREATE OR REPLACE VIEW axs_resident_p36.movements
WITH (security_barrier=true) AS
SELECT v.visita_id,v.condominio_id,v.nombre_visitante,v.casa_unidad,
       v.tipo_visita,v.vigencia,v.estado,v.entrada_registrada_en,
       v.salida_registrada_en,v.created_at,v.destino_id,v.destino_tipo,
       NULL::varchar AS qr_token,NULL::timestamp AS qr_vigencia
FROM public.visitas v
WHERE v.condominio_id='condo_b6b00ba13ba5'
  AND v.destino_tipo='vivienda' AND v.destino_id='casa_727d0f6630'
  AND v.casa_unidad='Pensamientos 36'
  AND EXISTS (SELECT 1 FROM axs_resident_p36.authorized_home);
