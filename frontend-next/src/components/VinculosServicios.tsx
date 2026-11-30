'use client';

import { useAuth } from '@clerk/nextjs';
import { useEffect, useRef, useState } from 'react';
import { contextPath, servicesRequest, type ServiceContext } from '@/lib/services-api';

type Catalog = { people: { id: string; name: string }[]; homes: { id: string; number: string }[] };
type Relationship = { relationship_id: string; usuario_id: string; casa_id: string; kind: string; version: number; revoked_at: string | null };
const field = 'mt-1 w-full rounded-lg border border-gray-600 bg-gray-900 px-3 py-2.5';
const button = 'min-h-11 rounded-lg border border-gray-600 px-4 py-2 disabled:opacity-40';

export default function VinculosServicios({ ctx }: { ctx: ServiceContext }) {
  const { getToken } = useAuth();
  const { root, query } = contextPath(ctx);
  const [data, setData] = useState<{ catalog: Catalog; rows: Relationship[] } | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [confirmation, setConfirmation] = useState(false);
  const [revoking, setRevoking] = useState<Relationship | null>(null);
  const [opened, setOpened] = useState(false);
  const lifetime = useRef<AbortController | null>(null);
  const intent = useRef<{ signature: string; body: object } | null>(null);
  useEffect(() => {
    const abort = new AbortController(); lifetime.current = abort;
    if (opened) void (async () => {
      try {
        const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
        const [catalog, rows] = await Promise.all([
          servicesRequest<Catalog>(`${root}/catalogo-vinculos${query}`, token, { signal: abort.signal }),
          servicesRequest<Relationship[]>(`${root}/relaciones${query}`, token, { signal: abort.signal }),
        ]);
        if (!abort.signal.aborted) setData({ catalog, rows });
      } catch (failure) { if (!abort.signal.aborted) { setData(null); setError(failure instanceof Error ? failure.message : 'No se pudieron consultar los vínculos.'); } }
    })();
    return () => abort.abort();
  }, [getToken, root, query, opened, attempt]);
  async function validate(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault(); if (busy || !confirmation) return;
    const values = Object.fromEntries(new FormData(event.currentTarget));
    const signature = JSON.stringify(values);
    if (!intent.current || intent.current.signature !== signature) intent.current = { signature,
      body: { ...values, relationship_id: crypto.randomUUID(), valid_from: new Date().toISOString() } };
    await mutate('/relaciones', intent.current.body);
  }
  async function mutate(path: string, body: object) {
    setBusy(true); setError('');
    const abort = lifetime.current!;
    try {
      const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
      await servicesRequest(`${root}${path}${query}`, token, { method: 'POST', body, signal: abort.signal });
      if (!abort.signal.aborted) { intent.current = null; setConfirmation(false); setRevoking(null); setData(null); setAttempt(v=>v+1); }
    } catch (failure) { if (!abort.signal.aborted) { setData(null); setError(failure instanceof Error ? failure.message : 'No se confirmó el cambio.'); } }
    finally { if (!abort.signal.aborted) setBusy(false); }
  }
  return <details className="rounded-xl border border-gray-700 p-4" onToggle={event => setOpened(event.currentTarget.open)}>
    <summary className="cursor-pointer py-1 font-medium">Personas y viviendas</summary>
    <p className="mt-3 text-sm text-gray-400">Declara una relación validada para habilitar expedientes propios. Esta asignación no comparte archivos existentes.</p>
    {error ? <div role="alert" className="mt-3"><p className="text-red-300">{error}</p><button className={`${button} mt-2`} onClick={() => { setError(''); setData(null); setAttempt(v=>v+1); }}>Revisar permisos</button></div>
      : !data ? <p role="status" className="mt-3">Consultando personas y viviendas…</p>
      : <><form onSubmit={validate} className="mt-4 space-y-3">
        <div className="grid gap-3 sm:grid-cols-2"><label className="text-sm">Persona<select aria-label="Persona" className={field} name="usuario_id" required disabled={busy} defaultValue=""><option value="" disabled>Selecciona una persona</option>
          {data.catalog.people.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label className="text-sm">Vivienda<select aria-label="Vivienda" className={field} name="casa_id" required disabled={busy} defaultValue=""><option value="" disabled>Selecciona una vivienda</option>
            {data.catalog.homes.map(h => <option key={h.id} value={h.id}>{h.number}</option>)}</select></label>
          <label className="text-sm">Relación<select aria-label="Relación" className={field} name="kind" disabled={busy}><option value="ocupante">Ocupante</option><option value="propietario">Propietario</option><option value="autorizado">Autorizado</option></select></label>
          <label className="text-sm">Referencia de validación<input className={field} name="source_ref" maxLength={200} required disabled={busy} placeholder="Contrato o registro verificado" /></label>
        </div>
        <label className="flex items-start gap-2 text-sm"><input className="mt-1" type="checkbox" checked={confirmation} disabled={busy} onChange={e=>setConfirmation(e.target.checked)} />Confirmo que validé esta relación. Tendrá vigencia desde ahora hasta su revocación.</label>
        <button className={button} disabled={busy || !confirmation}>{busy ? 'Guardando…' : 'Registrar vínculo validado'}</button>
      </form>
      <ul className="mt-5 space-y-2">{data.rows.map(row => <li key={row.relationship_id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-gray-900 p-3 text-sm">
        <span>{data.catalog.people.find(p=>p.id===row.usuario_id)?.name || 'Persona'} · Vivienda {data.catalog.homes.find(h=>h.id===row.casa_id)?.number || 'sin referencia'} · {row.kind} · {row.revoked_at ? 'Revocado' : 'Registrado'}</span>
        {!row.revoked_at && <button type="button" className={button} disabled={busy} onClick={()=>setRevoking(row)}>Revocar vínculo</button>}
      </li>)}</ul>
      {revoking && <section role="alertdialog" aria-label="Confirmar revocación" className="mt-4 rounded-xl border border-amber-700 p-4">
        <p>Se cortará el acceso que depende de este vínculo. Su historia y documentos se conservarán.</p>
        <div className="mt-3 flex flex-wrap gap-3"><button className={button} disabled={busy} onClick={()=>mutate(`/relaciones/${encodeURIComponent(revoking.relationship_id)}/revocar`, { expected_version: revoking.version })}>Confirmar revocación</button>
          <button className={button} disabled={busy} onClick={()=>setRevoking(null)}>Cancelar</button></div>
      </section>}</>}
  </details>;
}
