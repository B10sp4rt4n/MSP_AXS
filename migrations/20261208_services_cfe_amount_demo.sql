-- Disposable CORE only, after the CFE review migration. Not for shared staging or production.
BEGIN;
CREATE TABLE public.service_receipt_amount_grants (
    condominio_id varchar NOT NULL,
    grant_id varchar NOT NULL,
    bill_id varchar NOT NULL,
    account_id varchar NOT NULL,
    source_version integer NOT NULL,
    document_id varchar NOT NULL,
    issuer_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    issuer_relationship_id varchar NOT NULL,
    recipient_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (condominio_id, grant_id),
    FOREIGN KEY (condominio_id, bill_id, source_version)
        REFERENCES public.service_receipt_reading_reviews(condominio_id, bill_id, source_version),
    FOREIGN KEY (condominio_id, account_id, bill_id)
        REFERENCES public.service_bills(condominio_id, account_id, bill_id),
    CHECK (issuer_id <> recipient_id AND expires_at = issued_at + interval '24 hours')
);
ALTER TABLE public.service_receipt_amount_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.service_receipt_amount_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY services_tenant ON public.service_receipt_amount_grants
    USING (condominio_id = current_setting('app.tenant_id', true))
    WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
REVOKE ALL ON public.service_receipt_amount_grants FROM PUBLIC, axs_core_app;
GRANT SELECT, INSERT ON public.service_receipt_amount_grants TO axs_core_app;

CREATE TABLE public.service_receipt_amount_openings (
    condominio_id varchar NOT NULL,
    grant_id varchar NOT NULL,
    opened_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (condominio_id, grant_id),
    FOREIGN KEY (condominio_id, grant_id) REFERENCES public.service_receipt_amount_grants(condominio_id, grant_id),
    CHECK (expires_at = opened_at + interval '10 minutes')
);
ALTER TABLE public.service_receipt_amount_openings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.service_receipt_amount_openings FORCE ROW LEVEL SECURITY;
CREATE POLICY services_tenant ON public.service_receipt_amount_openings
    USING (condominio_id = current_setting('app.tenant_id', true))
    WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
REVOKE ALL ON public.service_receipt_amount_openings FROM PUBLIC, axs_core_app;
GRANT SELECT, INSERT ON public.service_receipt_amount_openings TO axs_core_app;
COMMIT;
