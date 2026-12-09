-- Additive Treasury schema. Apply as CORE owner on the selected pilot branch.
-- This migration contains no tenant activation, people or financial data.
BEGIN;
CREATE UNIQUE INDEX IF NOT EXISTS uq_casas_tenant_casa ON public.casas (condominio_id,casa_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_scope_tenant_id ON public.user_tenant_scope (tenant_id,id);
CREATE TABLE IF NOT EXISTS public.treasury_settings (
 condominio_id varchar PRIMARY KEY REFERENCES public.condominios_exo(condominio_id),
 enabled boolean NOT NULL DEFAULT false, release_stage varchar NOT NULL DEFAULT 'piloto',
 timezone_name varchar NOT NULL DEFAULT 'America/Mexico_City', version integer NOT NULL DEFAULT 1,
 CHECK(release_stage IN ('piloto','productivo')), CHECK(version>0)
);
CREATE TABLE IF NOT EXISTS public.treasury_access (
 access_id varchar PRIMARY KEY, condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
 usuario_id varchar NOT NULL REFERENCES public.usuarios(usuario_id), role varchar NOT NULL,
 origin_scope_id integer, origin_msp_id varchar, origin_contract_id varchar,
 source_ref varchar NOT NULL, valid_from timestamptz NOT NULL DEFAULT now(), valid_until timestamptz, revoked_at timestamptz,
 CONSTRAINT uq_treasury_access_tenant UNIQUE(condominio_id,access_id),
 FOREIGN KEY(condominio_id,origin_scope_id) REFERENCES public.user_tenant_scope(tenant_id,id),
 CHECK(role IN ('consulta','conciliador')),
 CHECK((origin_scope_id IS NOT NULL AND origin_msp_id IS NULL AND origin_contract_id IS NULL) OR (origin_scope_id IS NULL AND origin_msp_id IS NOT NULL)),
 CHECK(length(trim(source_ref))>0), CHECK(valid_until IS NULL OR valid_until>valid_from)
);
CREATE INDEX IF NOT EXISTS ix_treasury_access_actor ON public.treasury_access(usuario_id,condominio_id);
CREATE TABLE IF NOT EXISTS public.treasury_reports (
 report_id varchar PRIMARY KEY, condominio_id varchar NOT NULL REFERENCES public.condominios_exo(condominio_id),
 reference_casa_id varchar, title varchar NOT NULL, period_start date NOT NULL, period_end date NOT NULL,
 currency varchar, snapshot jsonb NOT NULL, fingerprint varchar NOT NULL, source_sha256 varchar NOT NULL,
 created_by varchar NOT NULL REFERENCES public.usuarios(usuario_id), created_at timestamptz NOT NULL DEFAULT now(),
 CONSTRAINT uq_treasury_report_tenant UNIQUE(condominio_id,report_id),
 CONSTRAINT uq_treasury_report_source UNIQUE(condominio_id,source_sha256),
 FOREIGN KEY(condominio_id,reference_casa_id) REFERENCES public.casas(condominio_id,casa_id),
 CHECK(period_end>=period_start), CHECK(currency IS NULL OR currency IN ('MXN','USD')),
 CHECK(source_sha256 ~ '^[0-9a-f]{64}$'), CHECK(fingerprint ~ '^[0-9a-f]{64}$')
);
CREATE TABLE IF NOT EXISTS public.treasury_documents (
 document_id varchar PRIMARY KEY, condominio_id varchar NOT NULL, report_id varchar NOT NULL,
 case_id varchar, kind varchar NOT NULL, name varchar NOT NULL, mime_type varchar NOT NULL,
 size_bytes integer NOT NULL, sha256 varchar NOT NULL, blob_key varchar NOT NULL,
 state varchar NOT NULL DEFAULT 'pending', created_by varchar NOT NULL REFERENCES public.usuarios(usuario_id),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(condominio_id,report_id) REFERENCES public.treasury_reports(condominio_id,report_id),
 CONSTRAINT uq_treasury_document_tenant UNIQUE(condominio_id,report_id,document_id),
 CHECK(state IN ('pending','ready')),
 CHECK((kind='source' AND case_id IS NULL) OR (kind='support' AND case_id IS NOT NULL)),
 CHECK(mime_type IN ('application/pdf','image/jpeg','image/png')),
 CHECK(kind!='source' OR mime_type='application/pdf'),
 CHECK(size_bytes>0 AND size_bytes<=10485760), CHECK(sha256 ~ '^[0-9a-f]{64}$')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_treasury_source_document ON public.treasury_documents(condominio_id,report_id) WHERE kind='source';
CREATE INDEX IF NOT EXISTS ix_treasury_document_case ON public.treasury_documents(condominio_id,report_id,case_id);
CREATE TABLE IF NOT EXISTS public.treasury_reviews (
 review_id varchar PRIMARY KEY, condominio_id varchar NOT NULL, report_id varchar NOT NULL, case_id varchar NOT NULL,
 version integer NOT NULL, status varchar NOT NULL, note text NOT NULL, method varchar NOT NULL,
 document_ids jsonb NOT NULL DEFAULT '[]'::jsonb, fingerprint varchar NOT NULL,
 created_by varchar NOT NULL REFERENCES public.usuarios(usuario_id), created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(condominio_id,report_id) REFERENCES public.treasury_reports(condominio_id,report_id),
 CONSTRAINT uq_treasury_review_version UNIQUE(condominio_id,report_id,case_id,version),
 CHECK(version>0), CHECK(status IN ('pendiente','en_revision','validada')),
 CHECK(method IN ('pdf_fuente','soporte_adjunto')), CHECK(length(trim(note))>=15 AND length(note)<=6000)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['treasury_settings','treasury_access','treasury_reports','treasury_documents','treasury_reviews'] LOOP
  EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',tab);
  IF NOT EXISTS(SELECT 1 FROM pg_policy WHERE polrelid=format('public.%I',tab)::regclass AND polname='treasury_tenant') THEN
   EXECUTE format('CREATE POLICY treasury_tenant ON public.%I USING (condominio_id=current_setting(''app.tenant_id'',true)) WITH CHECK (condominio_id=current_setting(''app.tenant_id'',true))',tab);
  END IF;
  EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,axs_core_app',tab);
  EXECUTE format('GRANT SELECT ON public.%I TO axs_core_app',tab);
 END LOOP;
END $$;
GRANT INSERT ON public.treasury_reports,public.treasury_documents,public.treasury_reviews TO axs_core_app;
GRANT UPDATE(state) ON public.treasury_documents TO axs_core_app;
CREATE OR REPLACE FUNCTION public.treasury_document_transition() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF OLD.state!='pending' OR NEW.state!='ready' OR (to_jsonb(NEW)-'state') IS DISTINCT FROM (to_jsonb(OLD)-'state') THEN
  RAISE EXCEPTION 'Immutable treasury document or invalid transition';
 END IF;
 RETURN NEW;
END $$;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='public.treasury_documents'::regclass AND tgname='treasury_document_transition') THEN
  CREATE TRIGGER treasury_document_transition BEFORE UPDATE ON public.treasury_documents FOR EACH ROW EXECUTE FUNCTION public.treasury_document_transition();
 END IF;
END $$;
COMMIT;
