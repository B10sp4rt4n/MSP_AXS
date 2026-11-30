-- CORE owner, isolated sandbox first. Additive and reentrant; no activation.
-- S1 registers no HTTP routes and does not run this migration at app startup.
BEGIN;
CREATE UNIQUE INDEX IF NOT EXISTS uq_casas_tenant_casa ON public.casas (condominio_id, casa_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_scope_tenant_id ON public.user_tenant_scope (tenant_id, id);

CREATE TABLE IF NOT EXISTS public.service_module_settings (
    condominio_id varchar PRIMARY KEY REFERENCES public.condominios_exo(condominio_id),
    enabled boolean NOT NULL DEFAULT false,
    timezone_name varchar NOT NULL DEFAULT 'America/Mexico_City'
);
CREATE TABLE IF NOT EXISTS public.housing_relationships (
    relationship_id varchar PRIMARY KEY,
    condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
    casa_id varchar NOT NULL,
    usuario_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    kind varchar NOT NULL,
    source_ref varchar NOT NULL,
    validated_by varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    revoked_at timestamptz,
    version integer NOT NULL DEFAULT 1,
    FOREIGN KEY (condominio_id, casa_id) REFERENCES public.casas(condominio_id, casa_id),
    CONSTRAINT uq_housing_tenant_relationship UNIQUE (condominio_id, relationship_id),
    CONSTRAINT uq_housing_tenant_home_relationship UNIQUE (condominio_id, casa_id, relationship_id),
    CONSTRAINT ck_housing_kind CHECK (kind IN ('propietario', 'ocupante', 'autorizado')),
    CONSTRAINT ck_housing_source CHECK (length(trim(source_ref)) > 0),
    CONSTRAINT ck_housing_period CHECK (valid_until IS NULL OR valid_until > valid_from),
    CONSTRAINT ck_housing_version CHECK (version > 0)
);
CREATE INDEX IF NOT EXISTS ix_housing_person_tenant ON public.housing_relationships (usuario_id, condominio_id);
CREATE TABLE IF NOT EXISTS public.service_accounts (
    account_id varchar PRIMARY KEY,
    condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
    scope varchar NOT NULL,
    casa_id varchar,
    custodian_relationship_id varchar,
    alias varchar NOT NULL,
    archived_at timestamptz,
    CONSTRAINT uq_service_tenant_account UNIQUE (condominio_id, account_id),
    FOREIGN KEY (condominio_id, casa_id, custodian_relationship_id)
        REFERENCES public.housing_relationships(condominio_id, casa_id, relationship_id),
    CONSTRAINT ck_service_custody CHECK (
        (scope = 'comun' AND casa_id IS NULL AND custodian_relationship_id IS NULL) OR
        (scope = 'particular' AND casa_id IS NOT NULL AND custodian_relationship_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_service_tenant_home ON public.service_accounts (condominio_id, casa_id);
CREATE TABLE IF NOT EXISTS public.service_access_grants (
    grant_id varchar PRIMARY KEY,
    condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
    account_id varchar NOT NULL,
    recipient_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    recipient_relationship_id varchar,
    issuer_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    issuer_scope_id integer NOT NULL,
    issuer_relationship_id varchar,
    action varchar NOT NULL,
    purpose varchar NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_until timestamptz NOT NULL,
    revoked_at timestamptz,
    version integer NOT NULL DEFAULT 1,
    FOREIGN KEY (condominio_id, account_id) REFERENCES public.service_accounts(condominio_id, account_id),
    FOREIGN KEY (condominio_id, issuer_scope_id) REFERENCES public.user_tenant_scope(tenant_id, id),
    FOREIGN KEY (condominio_id, issuer_relationship_id)
        REFERENCES public.housing_relationships(condominio_id, relationship_id),
    FOREIGN KEY (condominio_id, recipient_relationship_id)
        REFERENCES public.housing_relationships(condominio_id, relationship_id),
    CONSTRAINT ck_service_grant_action CHECK
        (action IN ('service.read', 'document.read', 'document.upload', 'bill.register', 'payment.report')),
    CONSTRAINT ck_service_grant_purpose CHECK (length(trim(purpose)) > 0),
    CONSTRAINT ck_service_grant_period CHECK (valid_until > valid_from),
    CONSTRAINT ck_service_grant_version CHECK (version > 0)
);
CREATE INDEX IF NOT EXISTS ix_service_grant_recipient
    ON public.service_access_grants (condominio_id, recipient_id, account_id);

DO $$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['service_module_settings', 'housing_relationships', 'service_accounts', 'service_access_grants']
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tab);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', tab);
        IF NOT EXISTS (SELECT 1 FROM pg_policy WHERE polrelid=format('public.%I', tab)::regclass AND polname='services_tenant') THEN
            EXECUTE format('CREATE POLICY services_tenant ON public.%I USING '
                || '(condominio_id = current_setting(''app.tenant_id'', true)) WITH CHECK '
                || '(condominio_id = current_setting(''app.tenant_id'', true))', tab);
        END IF;
        -- S1 runtime is read-only. Issuance, revocation and activation are not
        -- delegated to the runtime until their audited APIs exist.
        EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC, axs_core_app', tab);
        EXECUTE format('GRANT SELECT ON public.%I TO axs_core_app', tab);
    END LOOP;
END $$;
COMMIT;
