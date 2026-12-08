import { useAuth } from '@clerk/nextjs';
import { useEffect, useRef, useState } from 'react';
import { servicesRequest } from '@/lib/services-api';

type ReviewDecision = 'confirmed' | 'needs_review';
type Reading = {
  status: 'pending_review' | ReviewDecision; source_version: number; period_matches_receipt: boolean;
  review_enabled?: boolean; reviewed_at?: string | null;
  data: {
    period_start: string; period_end: string; due_on: string; cutoff_from: string;
    tariff: string; consumption_kwh: number; displayed_total: string;
    previous_net_balance: string;
    charges: Record<'energy' | 'vat' | 'period_charge' | 'public_lighting' | 'total', string>;
    bands: { key: 'basic' | 'intermediate' | 'excess'; kwh: number; subtotal: string }[];
    history: { period_start: string; period_end: string; kwh: number; billed_amount: string }[];
  };
};

const money = (v: string) => Intl.NumberFormat('es-MX', { style: 'currency', currency: 'MXN', minimumFractionDigits: 2 }).format(Number(v));
const date = (v: string) => v.split('-').reverse().join('/');
const bandNames = { basic: 'Básico', intermediate: 'Intermedio', excess: 'Excedente' };

function amountInCents(value: string) {
  if (!/^\d+\.\d{2}$/.test(value)) return null;
  const cents = Number(value.replace('.', ''));
  return Number.isSafeInteger(cents) ? cents : null;
}

function ReceiptAmounts({ total, due }: { total: string; due: string }) {
  const totalCents = amountInCents(total);
  const dueCents = amountInCents(due);
  const delta = totalCents === null || dueCents === null ? null : dueCents - totalCents;
  // At an exact half peso, the closest whole peso is not unique.
  const inferred = delta !== null && dueCents !== null && dueCents % 100 === 0 && Math.abs(delta) < 50;
  const signed = delta === null ? null : new Intl.NumberFormat('es-MX', {
    style: 'currency', currency: 'MXN', signDisplay: 'exceptZero',
  }).format(delta / 100);
  return <>
    <dl className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
      <div className="rounded-lg bg-gray-800/70 p-2"><dt className="text-gray-300">Importe total del recibo</dt><dd className="font-medium">{totalCents === null ? 'No disponible' : money(total)}</dd></div>
      <div className="rounded-lg bg-gray-800/70 p-2"><dt className="text-gray-300">Importe a cobrar por el sistema</dt><dd className="font-medium">{dueCents === null ? 'No disponible' : money(due)}</dd></div>
    </dl>
    {delta === null
      ? <p role="alert" className="text-amber-200">No se pudieron comparar los importes.</p>
      : delta !== 0 && (inferred
        ? <p className="text-sm text-gray-300">Redondeo inferido: {signed}, calculado a partir de ambos importes.</p>
        : <p role="alert" className="text-amber-200">Diferencia por revisar: {signed} entre el importe a cobrar y el total del recibo.</p>)}
  </>;
}

export default function LecturaReciboCfe({ path, canCreate, timeZone }: { path: string; canCreate: boolean; timeZone: string }) {
  const { getToken } = useAuth();
  const [reading, setReading] = useState<Reading | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'reading' | 'reviewing' | 'error'>('loading');
  const [error, setError] = useState('');
  const current = useRef<AbortController | null>(null);
  useEffect(() => {
    const ctrl = new AbortController(); current.current = ctrl;
    void (async () => {
      try {
        const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
        const result = await servicesRequest<Reading | null>(path, token, { signal: ctrl.signal });
        if (!ctrl.signal.aborted) { setReading(result); setStatus('ready'); }
      } catch {
        if (!ctrl.signal.aborted) { setError('No se pudo consultar la ficha. Actualiza el recibo y vuelve a intentar.'); setStatus('error'); }
      }
    })();
    return () => ctrl.abort();
  }, [getToken, path]);

  async function generate() {
    const ctrl = current.current;
    if (!ctrl || !canCreate || status !== 'ready' || reading) return;
    setStatus('reading'); setError('');
    try {
      const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
      const result = await servicesRequest<Reading>(path, token, { method: 'POST', signal: ctrl.signal });
      if (!ctrl.signal.aborted) { setReading(result); setStatus('ready'); }
    } catch (failure) {
      if (!ctrl.signal.aborted) {
        setError(failure instanceof Error ? failure.message : 'No se pudo leer el recibo.');
        setStatus('ready');
      }
    }
  }

  async function recordReview(decision: ReviewDecision) {
    const ctrl = current.current;
    if (!ctrl || !canCreate || status !== 'ready' || !reading?.review_enabled || reading.status !== 'pending_review') return;
    const [resource, query] = path.split('?', 2);
    setStatus('reviewing'); setError('');
    try {
      const token = await getToken(); if (!token) throw new Error('La sesión terminó.');
      const result = await servicesRequest<Reading>(`${resource}/revision${query ? `?${query}` : ''}`, token, {
        method: 'POST', body: { decision }, signal: ctrl.signal,
      });
      if (!ctrl.signal.aborted) { setReading(result); setStatus('ready'); }
    } catch (failure) {
      if (!ctrl.signal.aborted) {
        setError(failure instanceof Error ? failure.message : 'No se pudo registrar la revisión.');
        setStatus('ready');
      }
    }
  }

  const data = reading?.data;
  return <section className="space-y-3 rounded-xl border border-gray-700 p-4" aria-label="Lectura del recibo">
    <h4 className="font-semibold">Lectura del recibo</h4>
    {status === 'loading' && <p role="status">Consultando ficha…</p>}
    {error && <p role="alert" className="text-amber-200">{error}</p>}
    {canCreate && !data && (status === 'ready' || status === 'reading') && <>
      <p className="text-sm text-gray-300">Sólo PDF de CFE con texto. No vuelve a cargar el archivo ni registra un pago.</p>
      <button type="button" className="min-h-11 rounded-lg bg-blue-600 px-4 py-2 text-white disabled:opacity-60"
        disabled={status === 'reading'} onClick={generate}>{status === 'reading' ? 'Leyendo PDF…' : 'Leer PDF de CFE'}</button>
    </>}
    {reading && data && <>
      <p role="status" className="font-medium text-amber-200">{reading.status === 'confirmed' ? 'Lectura confirmada'
        : reading.status === 'needs_review' ? 'Marcada para revisión' : 'Pendiente de confirmar'} · Versión {reading.source_version}</p>
      {reading.reviewed_at && <p className="text-sm text-gray-300">Decisión registrada el{' '}
        <time dateTime={reading.reviewed_at}>{new Date(reading.reviewed_at).toLocaleString('es-MX', { timeZone })}</time>.</p>}
      {!reading.period_matches_receipt && <p role="alert" className="text-amber-200">El periodo leído no coincide con el registrado. Revisa el expediente y el PDF.</p>}
      <ReceiptAmounts total={data.charges.total} due={data.displayed_total} />
      <dl className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
        {[['Periodo', `${date(data.period_start)} — ${date(data.period_end)}`], ['Tarifa', data.tariff],
          ['Consumo', `${data.consumption_kwh} kWh`], ['Límite de pago', date(data.due_on)],
          ['Corte a partir de', date(data.cutoff_from)], ['Energía', money(data.charges.energy)],
          ['IVA', money(data.charges.vat)], ['Cargo del periodo', money(data.charges.period_charge)],
          ['Alumbrado público', money(data.charges.public_lighting)], ['Saldo previo neto', money(data.previous_net_balance)]].map(([label, value]) =>
          <div key={label} className="rounded-lg bg-gray-800/70 p-2"><dt className="text-gray-300">{label}</dt><dd className="font-medium">{value}</dd></div>)}
      </dl>
      {data.bands.length > 0 && <ul aria-label="Tramos de consumo" className="flex flex-wrap gap-3 text-sm text-gray-300">
        {data.bands.map(band => <li key={band.key}>{bandNames[band.key]}: {band.kwh} kWh · {money(band.subtotal)}</li>)}
      </ul>}
      {data.history.length > 0 && <details className="text-sm">
        <summary className="cursor-pointer py-2 font-medium">Consumo histórico ({data.history.length})</summary>
        <ul className="space-y-1">{data.history.map(row => <li key={`${row.period_start}:${row.period_end}`}>
          {date(row.period_start)} — {date(row.period_end)} · {row.kwh} kWh · {money(row.billed_amount)}
        </li>)}</ul>
      </details>}
      <p className="text-sm text-gray-300">La ficha no cambia lo registrado ni confirma pagos.</p>
      {reading.review_enabled && canCreate && reading.status === 'pending_review' && <div className="space-y-2">
        <p className="text-sm text-gray-300">Compara la ficha con el PDF de esta versión. Tu decisión queda registrada y no se puede editar.</p>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="min-h-11 rounded-lg bg-blue-600 px-4 py-2 text-white disabled:opacity-60"
            disabled={status !== 'ready'} onClick={() => recordReview('confirmed')}>Confirmar lectura</button>
          <button type="button" className="min-h-11 rounded-lg border border-gray-600 px-4 py-2 disabled:opacity-60"
            disabled={status !== 'ready'} onClick={() => recordReview('needs_review')}>Marcar para revisión</button>
        </div>
        {status === 'reviewing' && <p role="status">Registrando decisión…</p>}
      </div>}
    </>}
  </section>;
}
