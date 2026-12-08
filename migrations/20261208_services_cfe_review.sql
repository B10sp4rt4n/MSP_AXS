-- CORE owner only. One-time additive migration after 20261207_services_cfe_reading.sql.
BEGIN;
CREATE TABLE public.service_receipt_reading_reviews (
    condominio_id varchar NOT NULL,
    bill_id varchar NOT NULL,
    source_version integer NOT NULL,
    decision varchar(20) NOT NULL CHECK (decision IN ('confirmed', 'needs_review')),
    reviewed_by varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    reviewed_at timestamptz NOT NULL,
    PRIMARY KEY (condominio_id, bill_id, source_version),
    FOREIGN KEY (condominio_id, bill_id, source_version)
        REFERENCES public.service_receipt_readings(condominio_id, bill_id, source_version)
);
ALTER TABLE public.service_receipt_reading_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.service_receipt_reading_reviews FORCE ROW LEVEL SECURITY;
CREATE POLICY services_tenant ON public.service_receipt_reading_reviews
    USING (condominio_id = current_setting('app.tenant_id', true))
    WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
REVOKE ALL ON public.service_receipt_reading_reviews FROM PUBLIC, axs_core_app;
GRANT SELECT, INSERT ON public.service_receipt_reading_reviews TO axs_core_app;
COMMIT;
