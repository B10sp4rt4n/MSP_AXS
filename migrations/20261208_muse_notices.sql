-- Candidate only: do not apply until the authenticated enrollment and channel
-- adapter are reviewed. The existing event_outbox remains the audit outbox.
CREATE TABLE IF NOT EXISTS public.muse_bindings (
    binding_id varchar PRIMARY KEY,
    condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
    casa_id varchar NOT NULL REFERENCES public.casas(casa_id),
    usuario_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
    consented_at timestamp without time zone NOT NULL,
    verified_at timestamp without time zone NOT NULL,
    starts_at timestamp without time zone NOT NULL,
    expires_at timestamp without time zone NOT NULL,
    revoked_at timestamp without time zone,
    CONSTRAINT uq_muse_binding_tenant UNIQUE (binding_id, condominio_id),
    CONSTRAINT uq_muse_binding_resident_home UNIQUE (condominio_id, usuario_id, casa_id),
    CONSTRAINT muse_binding_window CHECK (
        consented_at <= starts_at AND verified_at <= starts_at AND
        expires_at > starts_at AND expires_at <= starts_at + interval '48 hours')
);

CREATE TABLE IF NOT EXISTS public.muse_notices (
    notice_id varchar PRIMARY KEY,
    condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
    binding_id varchar NOT NULL,
    event_uid varchar NOT NULL REFERENCES public.event_outbox(event_uid),
    created_at timestamp without time zone NOT NULL,
    expires_at timestamp without time zone NOT NULL,
    status varchar NOT NULL DEFAULT 'queued',
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamp without time zone NOT NULL,
    attempted_at timestamp without time zone,
    published_at timestamp without time zone,
    published_commit varchar,
    error_code varchar,
    CONSTRAINT fk_muse_notice_binding_tenant FOREIGN KEY (binding_id, condominio_id)
        REFERENCES public.muse_bindings(binding_id, condominio_id),
    CONSTRAINT uq_muse_notice_binding_event UNIQUE (binding_id, event_uid),
    CONSTRAINT muse_notice_status CHECK (status IN
        ('queued', 'publishing', 'published', 'uncertain', 'blocked', 'suppressed', 'expired'))
);
CREATE INDEX IF NOT EXISTS ix_muse_notices_pending
    ON public.muse_notices (condominio_id, binding_id, status, created_at);
CREATE INDEX IF NOT EXISTS ix_event_outbox_muse_scan
    ON public.event_outbox (condominio_id, created_at, event_uid);

ALTER TABLE public.muse_bindings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.muse_bindings FORCE ROW LEVEL SECURITY;
ALTER TABLE public.muse_notices ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.muse_notices FORCE ROW LEVEL SECURITY;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = 'public.muse_bindings'::regclass
                   AND polname = 'muse_bindings_tenant') THEN
        CREATE POLICY muse_bindings_tenant ON public.muse_bindings
            USING (condominio_id = current_setting('app.tenant_id', true))
            WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = 'public.muse_notices'::regclass
                   AND polname = 'muse_notices_tenant') THEN
        CREATE POLICY muse_notices_tenant ON public.muse_notices
            USING (condominio_id = current_setting('app.tenant_id', true))
            WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
    END IF;
END $$;
-- Enrollment requires a separate trusted mechanism. This migration does not
-- grant the app permission to create or edit a verified binding.
GRANT SELECT ON public.muse_bindings TO axs_core_app;
GRANT SELECT, INSERT ON public.muse_notices TO axs_core_app;
GRANT UPDATE (status, attempts, next_attempt_at, attempted_at, published_at,
              published_commit, error_code) ON public.muse_notices TO axs_core_app;
