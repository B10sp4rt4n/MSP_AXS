-- CORE. Apply as owner before enabling AXS_WEB_PUSH_ENABLED.
BEGIN;
CREATE TABLE IF NOT EXISTS public.webpush_subscriptions (
 subscription_id varchar(64) PRIMARY KEY,
 condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
 usuario_id varchar NOT NULL REFERENCES public.usuarios(usuario_id),
 casa_id varchar NOT NULL REFERENCES public.casas(casa_id),
 subscription json NOT NULL, include_name boolean NOT NULL DEFAULT false,
 enabled boolean NOT NULL DEFAULT true, subscribed_at timestamp NOT NULL DEFAULT timezone('utc', now()),
 disabled_at timestamp
);
CREATE INDEX IF NOT EXISTS ix_webpush_subscriptions_condominio_id ON public.webpush_subscriptions(condominio_id);
CREATE INDEX IF NOT EXISTS ix_webpush_subscriptions_usuario_id ON public.webpush_subscriptions(usuario_id);
CREATE TABLE IF NOT EXISTS public.webpush_deliveries (
 delivery_id varchar(64) PRIMARY KEY, event_id varchar(64) NOT NULL,
 subscription_id varchar(64) NOT NULL REFERENCES public.webpush_subscriptions(subscription_id),
 condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
 usuario_id varchar NOT NULL, casa_id varchar NOT NULL, subscribed_at timestamp NOT NULL,
 visita_id varchar NOT NULL, movimiento varchar(8) NOT NULL, occurred_at timestamp NOT NULL,
 expires_at timestamp NOT NULL, status varchar(16) NOT NULL DEFAULT 'pending',
 attempts integer NOT NULL DEFAULT 0, next_attempt_at timestamp NOT NULL DEFAULT timezone('utc', now()),
 accepted_at timestamp, last_error varchar(64)
);
CREATE INDEX IF NOT EXISTS ix_webpush_delivery_pending ON public.webpush_deliveries(condominio_id,status,next_attempt_at);
ALTER TABLE public.webpush_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webpush_subscriptions FORCE ROW LEVEL SECURITY;
ALTER TABLE public.webpush_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webpush_deliveries FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS webpush_subscriptions_tenant ON public.webpush_subscriptions;
CREATE POLICY webpush_subscriptions_tenant ON public.webpush_subscriptions USING (condominio_id = current_setting('app.tenant_id', true)) WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
DROP POLICY IF EXISTS webpush_deliveries_tenant ON public.webpush_deliveries;
CREATE POLICY webpush_deliveries_tenant ON public.webpush_deliveries USING (condominio_id = current_setting('app.tenant_id', true)) WITH CHECK (condominio_id = current_setting('app.tenant_id', true));
GRANT SELECT, INSERT, UPDATE, DELETE ON public.webpush_subscriptions, public.webpush_deliveries TO axs_core_app;
COMMIT;
