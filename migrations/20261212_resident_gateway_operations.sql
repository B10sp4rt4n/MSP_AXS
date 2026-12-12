-- Owner migration, operational CORE only. No business records are modified.
CREATE TABLE IF NOT EXISTS public.resident_gateway_operations (
    operation_id varchar(36) PRIMARY KEY,
    condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
    usuario_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    payload_hash varchar(64) NOT NULL,
    visita_id varchar REFERENCES public.visitas(visita_id),
    created_at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'UTC')
);
ALTER TABLE public.resident_gateway_operations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.resident_gateway_operations FORCE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public'
      AND tablename='resident_gateway_operations' AND policyname='resident_gateway_household') THEN
    CREATE POLICY resident_gateway_household ON public.resident_gateway_operations
      TO axs_core_app
      USING (condominio_id=current_setting('app.tenant_id',true)
        AND condominio_id='condo_b6b00ba13ba5'
        AND usuario_id='8cc2f1dc-de70-4413-a3a0-3b70008e65af')
      WITH CHECK (condominio_id=current_setting('app.tenant_id',true)
        AND condominio_id='condo_b6b00ba13ba5'
        AND usuario_id='8cc2f1dc-de70-4413-a3a0-3b70008e65af');
  END IF;
END $$;
GRANT SELECT, INSERT, UPDATE ON public.resident_gateway_operations TO axs_core_app;
