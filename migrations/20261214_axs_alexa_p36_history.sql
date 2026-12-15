-- AXS San Luis pilot: restricted source for the Pensamientos 36 Alexa beta.
-- Apply to the pilot CORE database. Provision the dedicated login separately.
CREATE SCHEMA IF NOT EXISTS axs_alexa_p36;
REVOKE ALL ON SCHEMA axs_alexa_p36 FROM PUBLIC;

CREATE OR REPLACE VIEW axs_alexa_p36.latest_movement
WITH (security_barrier = true) AS
SELECT v.visita_id, v.nombre_visitante, v.entrada_registrada_en, v.salida_registrada_en
FROM public.usuarios u
LEFT JOIN LATERAL (
    SELECT v.visita_id, v.nombre_visitante, v.entrada_registrada_en, v.salida_registrada_en
    FROM public.visitas v
    WHERE v.condominio_id = u.condominio_id
      AND v.destino_id = u.casa_id
      AND v.destino_tipo = 'vivienda'
      AND v.casa_unidad = u.casa_unidad
      AND v.entrada_registrada_en IS NOT NULL
      AND ((v.estado = 'entrada_registrada' AND v.salida_registrada_en IS NULL)
        OR (v.estado = 'salida_registrada' AND v.salida_registrada_en >= v.entrada_registrada_en))
      AND COALESCE(v.salida_registrada_en, v.entrada_registrada_en)
          BETWEEN (statement_timestamp() AT TIME ZONE 'UTC') - INTERVAL '24 hours'
              AND statement_timestamp() AT TIME ZONE 'UTC'
    ORDER BY COALESCE(v.salida_registrada_en, v.entrada_registrada_en) DESC, v.visita_id
    LIMIT 1
) v ON true
WHERE u.usuario_id = '8cc2f1dc-de70-4413-a3a0-3b70008e65af'
  AND u.rol = 'RESIDENTE'
  AND u.condominio_id = 'condo_b6b00ba13ba5'
  AND u.casa_id = 'casa_727d0f6630'
  AND u.casa_unidad = 'Pensamientos 36'
  AND EXISTS (
    SELECT 1 FROM public.casas c
    WHERE c.casa_id = u.casa_id AND c.condominio_id = u.condominio_id
      AND c.numero = u.casa_unidad
  )
  AND EXISTS (
    SELECT 1 FROM public.user_tenant_scope s
    WHERE s.usuario_id = u.usuario_id AND s.tenant_id = u.condominio_id
      AND s.estado = 'ACTIVO' AND s.access_level = 'RESIDENTE'
  );

REVOKE ALL ON axs_alexa_p36.latest_movement FROM PUBLIC;
