-- CORE owner only; use after S1/S2 and before opting in on the isolated sandbox.
BEGIN;
CREATE TABLE IF NOT EXISTS public.service_receipt_readings (
    condominio_id varchar NOT NULL,
    bill_id varchar NOT NULL,
    source_version integer NOT NULL,
    account_id varchar NOT NULL,
    parser_version varchar(40) NOT NULL,
    data jsonb NOT NULL CHECK (jsonb_typeof(data) = 'object'),
    created_by varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (condominio_id, bill_id, source_version),
    FOREIGN KEY (condominio_id, account_id, bill_id)
        REFERENCES public.service_bills(condominio_id, account_id, bill_id),
    FOREIGN KEY (condominio_id, bill_id, source_version)
        REFERENCES public.service_document_versions(condominio_id, bill_id, version)
);
ALTER TABLE public.service_receipt_readings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.service_receipt_readings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS services_tenant ON public.service_receipt_readings;
CREATE POLICY services_tenant ON public.service_receipt_readings
    USING (condominio_id = current_setting('app.tenant_id', true))
    WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
REVOKE ALL ON public.service_receipt_readings FROM PUBLIC, axs_core_app;
GRANT SELECT, INSERT ON public.service_receipt_readings TO axs_core_app;
COMMIT;
