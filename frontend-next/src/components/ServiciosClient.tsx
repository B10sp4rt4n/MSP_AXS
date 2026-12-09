'use client';

import { useAuth } from '@clerk/nextjs';
import { useEffect, useRef, useState } from 'react';
import { ApiError } from '@/lib/api';
import { contextPath, servicesRequest, type ServiceContext, type ServiceAccount, type ServiceBill, type DocumentVersion } from '@/lib/services-api';
import VinculosServicios from './VinculosServicios';
import TreasuryEntry from './TreasuryEntry';
import LecturaReciboCfe from './LecturaReciboCfe';

const field = 'w-full rounded-lg border border-gray-600 bg-gray-900 px-3 py-2.5 text-white';
const button = 'min-h-11 rounded-lg bg-blue-600 px-4 py-2 font-medium text-white hover:bg-blue-500 disabled:opacity-40';
const secondary = 'min-h-11 rounded-lg border border-gray-600 px-4 py-2 text-gray-200 hover:bg-gray-800 disabled:opacity-40';
const message = (error: unknown) => error instanceof Error ? error.message : 'No se pudo completar la operación.';
export const dateLabel = (value: string) => value.split('-').reverse().join('/');

export default function ServiciosClient() {
  const { userId, isLoaded } = useAuth();
  if (!isLoaded) return <p role="status" className="p-6">Comprobando sesión…</p>;
  if (!userId) return <p role="alert" className="p-6">Inicia sesión para consultar tus servicios.</p>;
  return <Workspace key={userId} />;
}

function Workspace() {
  const { getToken } = useAuth();
  const [contexts, setContexts] = useState<ServiceContext[] | null>(null);
  const [selected, setSelected] = useState('');
  const [kind, setKind] = useState<'vivienda' | 'comunes'>('vivienda');
  const [failure, setFailure] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    let active = true;
    async function load() {
      try {
        const token = await getToken();
        if (!token) throw new Error('La sesión terminó. Vuelve a iniciar sesión.');
        const data = await servicesRequest<ServiceContext[]>('/contextos', token, { signal: abort.signal });
        if (active) {
          setContexts(data);
          const first = data[0];
          if (first) { setKind(first.kind); setSelected(first.id); }
        }
      } catch (error) {
        if (active) { setContexts(null); setFailure(error instanceof ApiError && error.status === 404 ? 'Servicios y recibos aún no está habilitado para tu cuenta.' : message(error)); }
      }
    }
    void load();
    return () => { active = false; abort.abort(); };
  }, [getToken, attempt]);
  const options = contexts?.filter(ctx => ctx.kind === kind) || [];
  const ctx = options.find(item => item.id === selected);
  function changeKind(value: 'vivienda' | 'comunes') {
    setKind(value);
    setSelected(contexts?.find(item => item.kind === value)?.id || '');
  }
  return <div className="min-h-screen bg-gray-950 text-white">
    <header className="border-b border-gray-800 px-4 py-5"><div className="mx-auto max-w-5xl">
      <a href="/dashboard" className="text-sm text-blue-300">← Inicio</a>
      <h1 className="mt-3 text-2xl font-semibold">Servicios y recibos</h1>
      <p className="mt-2 text-gray-400">Tus documentos, organizados por vivienda y por servicio.</p>
    </div></header>
    <main className="mx-auto max-w-5xl space-y-5 p-4 pb-12">
      <TreasuryEntry/>
      <nav aria-label="Ámbito del servicio" className="flex flex-wrap gap-2">
        <button type="button" aria-pressed={kind === 'vivienda'} onClick={() => changeKind('vivienda')} className={kind === 'vivienda' ? button : secondary}>Mi vivienda</button>
        <button type="button" aria-pressed={kind === 'comunes'} onClick={() => changeKind('comunes')} className={kind === 'comunes' ? button : secondary}>Servicios comunes</button>
      </nav>
      {failure ? <div role="alert" className="rounded-xl border border-amber-800 p-4"><p>{failure}</p>
        <button className={`${secondary} mt-3`} onClick={() => { setFailure(''); setContexts(null); setSelected(''); setAttempt(v => v+1); }}>Actualizar accesos</button></div>
        : contexts === null ? <p role="status">Consultando tus accesos…</p>
        : options.length === 0 ? <section className="rounded-xl border border-gray-700 p-5"><h2 className="text-lg font-medium">Sin accesos en esta vista</h2>
          <p className="mt-2 text-gray-400">Necesitas una relación vigente con la vivienda o una asignación de administración. Solicita su revisión al administrador.</p></section>
        : <><label className="block text-sm">Actuar desde<select aria-label="Actuar desde" className={`${field} mt-2`} value={selected} onChange={e => setSelected(e.target.value)}>
          {options.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}</select></label>
          {ctx && <AccountWorkspace key={ctx.id} ctx={ctx} />}</>}
    </main>
  </div>;
}

function AccountWorkspace({ ctx }: { ctx: ServiceContext }) {
  const { getToken } = useAuth();
  const { root, query } = contextPath(ctx);
  const [accounts, setAccounts] = useState<ServiceAccount[] | null>(null);
  const [selected, setSelected] = useState('');
  const [alias, setAlias] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  const lifecycle = useRef<AbortController | null>(null);
  const requestId = useRef<{ alias: string; id: string } | null>(null);
  useEffect(() => {
    const controller = new AbortController(); lifecycle.current = controller;
    async function load() {
      try {
        const token = await getToken();
        if (!token) throw new Error('La sesión terminó.');
        const data = await servicesRequest<ServiceAccount[]>(`${root}/expedientes${query}`, token, { signal: controller.signal });
        if (!controller.signal.aborted) { setAccounts(data); setSelected(previous => data.some(a => a.account_id === previous) ? previous : data[0]?.account_id || ''); }
      } catch (failure) { if (!controller.signal.aborted) { setAccounts(null); setSelected(''); setError(message(failure)); } }
    }
    void load();
    return () => controller.abort();
  }, [getToken, root, query, attempt]);
  const account = accounts?.find(item => item.account_id === selected);
  async function create(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault(); if (busy) return;
    const controller = lifecycle.current!;
    setBusy(true); setError(''); setNotice('');
    if (!requestId.current || requestId.current.alias !== alias.trim()) requestId.current = { alias: alias.trim(), id: crypto.randomUUID() };
    try {
      const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
      await servicesRequest(`${root}/expedientes${query}`, token, { method: 'POST', signal: controller.signal,
        body: { account_id: requestId.current.id, alias: requestId.current.alias } });
      if (!controller.signal.aborted) { setAlias(''); requestId.current = null; setNotice('Expediente creado.'); setAttempt(v => v+1); }
    } catch (failure) { if (!controller.signal.aborted) { setError(message(failure)); if (failure instanceof ApiError && [401,403,404].includes(failure.status)) { setAccounts(null); setSelected(''); } } }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }
  return <div className="space-y-5">
    <p className="rounded-xl border border-gray-700 bg-gray-900/60 p-4 text-sm text-gray-300">{ctx.kind === 'vivienda'
      ? 'Los expedientes particulares pertenecen a la relación con la que estás actuando. Compartir vivienda no comparte sus documentos.'
      : 'Estos expedientes corresponden a servicios comunes. Los recibos permanecen dentro de los accesos autorizados.'}</p>
    {ctx.can_validate && <VinculosServicios ctx={ctx} />}
    {ctx.can_create && <form onSubmit={create} className="rounded-xl border border-gray-700 p-4">
      <h2 className="font-semibold">Agregar un servicio</h2><p className="mt-1 text-sm text-gray-400">Ejemplo: Luz CFE, agua o internet.</p>
      <label className="mt-3 block text-sm">Nombre del servicio<input className={`${field} mt-1`} required maxLength={120} value={alias} disabled={busy} onChange={e => setAlias(e.target.value)} /></label>
      <button className={`${button} mt-3`} disabled={busy || !alias.trim()}>{busy ? 'Guardando…' : 'Crear expediente'}</button>
    </form>}
    {notice && <p role="status" className="text-emerald-300">{notice}</p>}
    {error ? <div role="alert" className="rounded-xl border border-red-800 p-4"><p>{error}</p><button className={`${secondary} mt-3`} onClick={() => { setError(''); setAccounts(null); setSelected(''); setAttempt(v=>v+1); }}>Actualizar expedientes</button></div>
      : accounts === null ? <p role="status">Consultando expedientes…</p>
      : accounts.length === 0 ? <p className="rounded-xl border border-dashed border-gray-700 p-6 text-gray-400">Todavía no tienes expedientes visibles en esta perspectiva.</p>
      : <><label className="block text-sm">Expediente<select aria-label="Expediente" className={`${field} mt-1`} value={selected} onChange={e => setSelected(e.target.value)}>
        {accounts.map(item => <option key={item.account_id} value={item.account_id}>{item.alias}</option>)}</select></label>
        {account && <Receipts key={account.account_id} account={account} ctx={ctx} />}</>}
  </div>;
}

function Receipts({ account, ctx }: { account: ServiceAccount; ctx: ServiceContext }) {
  const { getToken } = useAuth();
  const { root, query } = contextPath(ctx);
  const path = `${root}/expedientes/${encodeURIComponent(account.account_id)}/recibos`;
  const [bills, setBills] = useState<ServiceBill[] | null>(null);
  const [notice, setNotice] = useState('');
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    async function load() {
      try {
        const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
        const data = await servicesRequest<ServiceBill[]>(`${path}${query}`, token, { signal: abort.signal });
        if (!abort.signal.aborted) { setBills(data); setSelected(previous => data.some(b => b.bill_id === previous) ? previous : data[0]?.bill_id || ''); }
      } catch (failure) { if (!abort.signal.aborted) { setBills(null); setSelected(''); setError(message(failure)); } }
    }
    void load(); return () => abort.abort();
  }, [getToken, path, query, attempt]);
  const bill = bills?.find(item => item.bill_id === selected);
  const writable = account.actions.includes('document.upload') && account.actions.includes('bill.register');
  function refresh(warning?: string) { setNotice(warning || ''); setError(''); setBills(null); setSelected(''); setAttempt(v=>v+1); }
  return <section className="space-y-4" aria-label={`Recibos de ${account.alias}`}>
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-xl font-semibold">{account.alias}</h2><button className={secondary} onClick={() => refresh()}>Actualizar recibos</button></div>
    {notice && <p role="status" className="rounded-lg border border-amber-700 p-3 text-amber-200">{notice}</p>}
    {error ? <p role="alert" className="text-red-300">{error}</p>
      : bills === null ? <p role="status">Consultando recibos…</p>
      : <>{writable && <ReceiptForm key={`new:${attempt}`} path={path} query={query} onSaved={refresh} />}
        {bills.length === 0 ? <p className="rounded-xl border border-gray-700 p-6 text-gray-400">Aún no hay recibos registrados.</p>
          : <div className="grid gap-3 sm:grid-cols-2">{bills.map(item => <button key={item.bill_id} type="button" onClick={() => setSelected(item.bill_id)} aria-pressed={selected === item.bill_id}
            className={`min-w-0 rounded-xl border p-4 text-left ${selected === item.bill_id ? 'border-blue-400 bg-blue-950/30' : 'border-gray-700 bg-gray-900'}`}>
            <span className="block break-words font-semibold">{item.reference}</span>
            <span className="mt-2 block text-xl">{new Intl.NumberFormat('es-MX', { style: 'currency', currency: item.currency }).format(Number(item.amount))} {item.currency}</span>
            <span className="mt-2 block text-sm text-gray-400">{dateLabel(item.period_start)} — {dateLabel(item.period_end)}</span>
            <span className="mt-1 block text-sm text-gray-300">Vence: {dateLabel(item.due_on)} · Versión {item.current_version}</span>
          </button>)}</div>}
        {bill && <ReceiptDetail key={`${bill.bill_id}:${bill.current_version}`} bill={bill} ctx={ctx} account={account} path={path} query={query} onSaved={refresh} />}</>}
  </section>;
}

function ReceiptForm({ path, query, onSaved, bill }: { path: string; query: string; onSaved: (warning?: string) => void; bill?: ServiceBill }) {
  const { getToken } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const lifetime = useRef<AbortController | null>(null);
  const intent = useRef<{ signature: string; file: File; command: object } | null>(null);
  useEffect(() => { const abort = new AbortController(); lifetime.current = abort; return () => abort.abort(); }, []);
  async function save(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault(); if (busy || !file) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const fields = bill ? { expected_version: bill.current_version } : Object.fromEntries(
      ['reference','period_start','period_end','issued_on','due_on','amount','currency'].map(key => [key, values.get(key)]));
    const signature = JSON.stringify(fields);
    if (!intent.current || intent.current.signature !== signature || intent.current.file !== file) {
      intent.current = { signature, file, command: { ...fields, operation_id: crypto.randomUUID(), ...(bill ? {} : { bill_id: crypto.randomUUID() }) } };
    }
    const abort = lifetime.current!;
    setBusy(true); setError('');
    try {
      const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
      const body = new FormData(); body.set('metadata', JSON.stringify(intent.current.command)); body.set('archivo', file);
      const saved = await servicesRequest<DocumentVersion & { duplicate_in_account?: boolean }>(`${path}${bill ? `/${encodeURIComponent(bill.bill_id)}/versiones` : ''}${query}`, token,
        { method: 'POST', body, signal: abort.signal });
      if (!abort.signal.aborted) { intent.current = null; onSaved(saved.duplicate_in_account ? 'Hay otro recibo con el mismo archivo en este expediente. Revisa los registros para evitar duplicados.' : undefined); }
    } catch (failure) { if (!abort.signal.aborted) {
      if (failure instanceof ApiError && [401,403,404].includes(failure.status)) onSaved();
      else setError(`${message(failure)} Conserva el archivo; puedes reintentar el mismo envío.`);
    } }
    finally { if (!abort.signal.aborted) setBusy(false); }
  }
  return <details className="rounded-xl border border-gray-700 p-4"><summary className="cursor-pointer py-1 font-medium">{bill ? 'Sustituir archivo' : 'Registrar un recibo'}</summary>
    <form onSubmit={save} className="mt-4 space-y-4">
      {bill ? <p className="text-sm text-gray-400">Se conservará la versión {bill.current_version} en el historial. Los datos del recibo permanecen iguales.</p>
        : <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-sm sm:col-span-2">Referencia del recibo<input name="reference" className={`${field} mt-1`} required maxLength={120} disabled={busy} /></label>
          {([['period_start','Periodo inicial'],['period_end','Periodo final'],['issued_on','Fecha de emisión'],['due_on','Fecha de vencimiento']] as const).map(([name,label]) =>
            <label key={name} className="min-w-0 text-sm">{label}<input className={`${field} mt-1 min-w-0`} type="date" name={name} required disabled={busy} /></label>)}
          <label className="text-sm">Importe del recibo<input className={`${field} mt-1`} name="amount" inputMode="decimal" type="number" min="0" step="0.01" required disabled={busy} /></label>
          <label className="text-sm">Moneda<select aria-label="Moneda" className={`${field} mt-1`} name="currency" disabled={busy}><option>MXN</option><option>USD</option></select></label>
        </div>}
      <label className="block text-sm">Archivo del recibo<input className={`${field} mt-1 text-sm file:mr-3 file:rounded file:border-0 file:bg-gray-700 file:px-2 file:py-1 file:text-white`} type="file"
        accept=".pdf,.jpg,.jpeg,.png" required disabled={busy} onChange={e => { setFile(e.target.files?.[0] || null); intent.current = null; }} /></label>
      <p className="text-xs text-gray-400">PDF estático, JPEG o PNG · Máximo 10 MiB. El registro del recibo no confirma su pago.</p>
      {file && file.size > 10*1024*1024 && <p role="alert" className="text-amber-300">El archivo supera 10 MiB. Selecciona uno más pequeño.</p>}
      {error && <p role="alert" className="text-red-300">{error}</p>}
      <button className={button} disabled={busy || !file || file.size > 10*1024*1024}>{busy ? 'Guardando…' : bill ? 'Guardar nueva versión' : 'Guardar recibo'}</button>
    </form>
  </details>;
}

function ReceiptDetail({ bill, ctx, account, path, query, onSaved }: {
  bill: ServiceBill; ctx: ServiceContext; account: ServiceAccount; path: string; query: string; onSaved: (warning?: string) => void;
}) {
  const { getToken } = useAuth();
  const [versions, setVersions] = useState<DocumentVersion[] | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [attempt, setAttempt] = useState(0);
  const lifetime = useRef<AbortController | null>(null);
  const versionPath = `${path}/${encodeURIComponent(bill.bill_id)}/versiones`;
  const readable = account.actions.includes('document.read');
  const currentPdf = versions?.find(row => row.version === bill.current_version && row.mime_type === 'application/pdf');
  useEffect(() => {
    const abort = new AbortController(); lifetime.current = abort;
    if (readable) void (async () => {
      try {
        const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
        const rows = await servicesRequest<DocumentVersion[]>(`${versionPath}${query}`, token, { signal: abort.signal });
        if (!abort.signal.aborted) setVersions(rows);
      } catch (failure) { if (!abort.signal.aborted) { setVersions(null); setError(message(failure)); } }
    })();
    return () => abort.abort();
  }, [getToken, readable, versionPath, query, attempt]);
  async function download(row: DocumentVersion) {
    if (busy) return;
    const abort = lifetime.current!; setBusy(row.version_id); setError('');
    try {
      const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
      const blob = await servicesRequest<Blob>(`${versionPath}/${encodeURIComponent(row.version_id)}/archivo${query}`, token, { signal: abort.signal, file: true });
      if (abort.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      try {
        const link = document.createElement('a'); link.href = url;
        link.download = `recibo-v${row.version}.${row.mime_type === 'application/pdf' ? 'pdf' : row.mime_type === 'image/png' ? 'png' : 'jpg'}`;
        document.body.append(link); link.click(); link.remove();
      } finally { setTimeout(() => URL.revokeObjectURL(url), 0); }
    } catch (failure) { if (!abort.signal.aborted) { setError(message(failure)); if (failure instanceof ApiError && [401,403,404].includes(failure.status)) { setVersions(null); onSaved(); } } }
    finally { if (!abort.signal.aborted) setBusy(''); }
  }
  return <section className="space-y-4 rounded-xl border border-gray-700 bg-gray-900/50 p-4" aria-label="Detalle del recibo">
    <h3 className="break-words text-lg font-semibold">{bill.reference}</h3>
    <p className="text-sm text-gray-400">Historial de archivos · Horas en {ctx.timezone}</p>
    {error && <div role="alert"><p className="text-red-300">{error}</p><button className={`${secondary} mt-2`} onClick={() => { setError(''); setVersions(null); setAttempt(v=>v+1); }}>Revisar acceso</button></div>}
    {readable && !error && (versions === null ? <p role="status">Consultando versiones…</p> : <ul className="space-y-3">{versions.map(row => <li key={row.version_id} className="flex min-w-0 flex-wrap items-center justify-between gap-3 rounded-lg border border-gray-700 p-3">
      <div className="min-w-0"><p>Versión {row.version} · {row.status === 'vigente' ? 'Vigente' : 'Sustituida'}</p><p className="mt-1 text-xs text-gray-400">{new Date(row.created_at).toLocaleString('es-MX', { timeZone: ctx.timezone })} · {(row.size_bytes/1024).toFixed(1)} KiB</p></div>
      <button className={secondary} disabled={!!busy} onClick={() => download(row)}>{busy === row.version_id ? 'Descargando…' : `Descargar versión ${row.version}`}</button>
    </li>)}</ul>)}
    {!error && currentPdf && account.actions.includes('cfe.reading.view') && <LecturaReciboCfe
      key={currentPdf.version_id} path={`${versionPath}/${encodeURIComponent(currentPdf.version_id)}/lectura${query}`}
      canCreate={account.actions.includes('cfe.reading.create')} timeZone={ctx.timezone} />}
    {!error && account.actions.includes('document.upload') && <ReceiptForm bill={bill} path={path} query={query} onSaved={onSaved} />}
  </section>;
}
