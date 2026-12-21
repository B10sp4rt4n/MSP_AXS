-- CORE owner; apply S1 first. No activation and no production execution implied.
BEGIN;

CREATE TABLE IF NOT EXISTS public.service_bills (
	bill_id VARCHAR NOT NULL,
	condominio_id VARCHAR NOT NULL,
	account_id VARCHAR NOT NULL,
	reference VARCHAR NOT NULL,
	period_start DATE NOT NULL,
	period_end DATE NOT NULL,
	issued_on DATE NOT NULL,
	due_on DATE NOT NULL,
	amount NUMERIC(16, 2) NOT NULL,
	currency VARCHAR NOT NULL,
	current_version INTEGER NOT NULL,
	created_by VARCHAR NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (bill_id),
	FOREIGN KEY(condominio_id, account_id) REFERENCES public.service_accounts (condominio_id, account_id),
	CONSTRAINT uq_bill_tenant_account UNIQUE (condominio_id, account_id, bill_id),
	CONSTRAINT ck_bill_period CHECK (period_end >= period_start),
	CONSTRAINT ck_bill_amount CHECK (amount >= 0),
	CONSTRAINT ck_bill_currency CHECK (currency IN ('MXN','USD')),
	CONSTRAINT ck_bill_version CHECK (current_version > 0),
	FOREIGN KEY(created_by) REFERENCES public.usuarios (usuario_id)
)

;
CREATE INDEX IF NOT EXISTS ix_bill_account_period ON public.service_bills (condominio_id, account_id, period_start);

CREATE TABLE IF NOT EXISTS public.service_uploads (
	operation_id VARCHAR NOT NULL,
	condominio_id VARCHAR NOT NULL,
	account_id VARCHAR NOT NULL,
	bill_id VARCHAR NOT NULL,
	actor_id VARCHAR NOT NULL,
	fingerprint VARCHAR(64) NOT NULL,
	blob_key VARCHAR NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	size_bytes INTEGER NOT NULL,
	mime_type VARCHAR NOT NULL,
	state VARCHAR NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (operation_id),
	FOREIGN KEY(condominio_id, account_id) REFERENCES public.service_accounts (condominio_id, account_id),
	CONSTRAINT uq_upload_tenant_account UNIQUE (condominio_id, account_id, operation_id),
	CONSTRAINT ck_upload_state CHECK (state IN ('staged','attached','cleanup_pending','deleted')),
	CONSTRAINT ck_upload_size CHECK (size_bytes > 0 AND size_bytes <= 10485760),
	CONSTRAINT ck_upload_mime CHECK (mime_type IN ('application/pdf','image/jpeg','image/png')),
	FOREIGN KEY(actor_id) REFERENCES public.usuarios (usuario_id),
	UNIQUE (blob_key)
)

;
CREATE INDEX IF NOT EXISTS ix_service_upload_cleanup ON public.service_uploads (condominio_id, state, created_at);

CREATE TABLE IF NOT EXISTS public.service_document_versions (
	version_id VARCHAR NOT NULL,
	condominio_id VARCHAR NOT NULL,
	account_id VARCHAR NOT NULL,
	bill_id VARCHAR NOT NULL,
	version INTEGER NOT NULL,
	created_by VARCHAR NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (version_id),
	FOREIGN KEY(condominio_id, account_id, bill_id) REFERENCES public.service_bills (condominio_id, account_id, bill_id),
	FOREIGN KEY(condominio_id, account_id, version_id) REFERENCES public.service_uploads (condominio_id, account_id, operation_id),
	CONSTRAINT uq_document_bill_version UNIQUE (condominio_id, bill_id, version),
	CONSTRAINT ck_document_version CHECK (version > 0),
	FOREIGN KEY(created_by) REFERENCES public.usuarios (usuario_id)
)

;
CREATE TABLE IF NOT EXISTS public.service_storage_limits (
    condominio_id varchar PRIMARY KEY REFERENCES public.condominios_exo(condominio_id),
    max_bytes bigint NOT NULL,
    max_files integer NOT NULL,
    CONSTRAINT ck_service_storage_limit CHECK (max_bytes > 0 AND max_files > 0)
);
DO $$ DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['service_bills','service_uploads','service_document_versions','service_storage_limits'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',tab);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',tab);
        IF NOT EXISTS (SELECT 1 FROM pg_policy WHERE polrelid=format('public.%I',tab)::regclass AND polname='services_tenant') THEN
            EXECUTE format('CREATE POLICY services_tenant ON public.%I USING '
                || '(condominio_id=current_setting(''app.tenant_id'',true)) WITH CHECK '
                || '(condominio_id=current_setting(''app.tenant_id'',true))',tab);
        END IF;
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC,axs_core_app',tab);
        EXECUTE format('GRANT SELECT ON public.%I TO axs_core_app',tab);
        IF tab <> 'service_storage_limits' THEN
            EXECUTE format('GRANT INSERT ON public.%I TO axs_core_app',tab);
        END IF;
    END LOOP;
END $$;
GRANT INSERT ON public.service_accounts, public.housing_relationships TO axs_core_app;
GRANT UPDATE(current_version) ON public.service_bills TO axs_core_app;
GRANT UPDATE(state) ON public.service_uploads TO axs_core_app;
GRANT UPDATE(revoked_at,version) ON public.housing_relationships TO axs_core_app;

CREATE OR REPLACE FUNCTION public.service_upload_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.state=OLD.state THEN RETURN NEW; END IF;
    IF OLD.state='staged' AND NEW.state='attached' AND EXISTS
        (SELECT 1 FROM public.service_document_versions v WHERE v.version_id=OLD.operation_id AND v.condominio_id=OLD.condominio_id) THEN
        RETURN NEW;
    END IF;
    IF ((OLD.state='staged' AND NEW.state='cleanup_pending') OR
        (OLD.state='cleanup_pending' AND NEW.state='deleted')) AND NOT EXISTS
        (SELECT 1 FROM public.service_document_versions v WHERE v.version_id=OLD.operation_id AND v.condominio_id=OLD.condominio_id) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Invalid service upload state transition';
END $$;
DROP TRIGGER IF EXISTS service_upload_transition ON public.service_uploads;
CREATE TRIGGER service_upload_transition BEFORE UPDATE ON public.service_uploads
    FOR EACH ROW EXECUTE FUNCTION public.service_upload_guard();

CREATE OR REPLACE FUNCTION public.service_relationship_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL AND NEW.version=OLD.version+1 THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'Service relationships can only be revoked once';
END $$;
DROP TRIGGER IF EXISTS service_relationship_revoke ON public.housing_relationships;
CREATE TRIGGER service_relationship_revoke BEFORE UPDATE ON public.housing_relationships
    FOR EACH ROW EXECUTE FUNCTION public.service_relationship_guard();

CREATE OR REPLACE FUNCTION public.service_bill_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.current_version=OLD.current_version+1 THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'Service bill versions must advance by one';
END $$;
DROP TRIGGER IF EXISTS service_bill_version ON public.service_bills;
CREATE TRIGGER service_bill_version BEFORE UPDATE ON public.service_bills
    FOR EACH ROW EXECUTE FUNCTION public.service_bill_guard();
COMMIT;
