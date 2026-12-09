'use client';

import { useId, useState } from 'react';
import { money, type Month, type Observation, type ReportDetail } from '@/lib/treasury-api';
import { chartScale, monthlyVariation, observationsForMonth, periodMonths, periodTotals, unresolved } from './comparison-model';

const panel = 'rounded-xl border border-gray-700 bg-gray-900';
const button = 'inline-flex min-h-11 items-center justify-center rounded-lg border border-gray-600 px-4 py-2 text-sm text-gray-200 hover:bg-gray-800 focus-visible:outline-2 focus-visible:outline-teal-300 disabled:opacity-40';
const select = 'mt-1 min-h-11 w-full rounded-lg border border-gray-600 bg-gray-950 px-3 py-2 text-base text-white';
const compactMoney = (cents: number) => `${cents < 0 ? '−' : ''}$${new Intl.NumberFormat('es-MX', { notation: 'compact', maximumFractionDigits: 1 }).format(Math.abs(cents) / 100)}`;
const monthTitle = (month: Month) => `${month.label} ${month.id.slice(0, 4)}`;
const deltaMoney = (value: number) => `${value > 0 ? '+' : ''}${money(value)}`;
const statusLabels = { pendiente: 'Pendiente', en_revision: 'En revisión', validada: 'Validada' };

type Props = {
  data: ReportDetail;
  busy: boolean;
  onDownload: () => void;
  onObservation: (caseId: string) => void;
};

export default function MonthlyComparison({ data, busy, onDownload, onObservation }: Props) {
  const [from, setFrom] = useState(data.months[0]?.id ?? '');
  const [to, setTo] = useState(data.months.at(-1)?.id ?? '');
  const [selectedId, setSelectedId] = useState(data.months.at(-1)?.id ?? '');
  const months = periodMonths(data.months, from, to);
  const selected = months.find(month => month.id === selectedId) ?? months.at(-1);
  const totals = periodTotals(months);
  const pending = unresolved(data.observations, data.reviews);
  const mapped = new Set(data.months.flatMap(month => observationsForMonth(month, data.observations).map(observation => observation.case_id)));
  const general = data.observations.filter(observation => !mapped.has(observation.case_id));
  const relevantIds = new Set(months.flatMap(month => observationsForMonth(month, pending).map(observation => observation.case_id)));
  const pendingCount = new Set([...relevantIds, ...general.filter(observation => pending.some(row => row.case_id === observation.case_id)).map(observation => observation.case_id)]).size;
  const selectedObservations = selected ? observationsForMonth(selected, data.observations) : [];
  const previous = selected ? data.months.find(month => month.id === previousMonthId(selected.id)) : undefined;
  const selectedReviews = new Map(data.reviews.map(review => [review.case_id, review.status]));
  if (!selected) return <p role="status" className={`${panel} p-5`}>No hay meses disponibles en este reporte.</p>;

  return <div className="space-y-5">
    <section className={`${panel} p-5`} aria-labelledby="comparison-heading">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div><h3 id="comparison-heading" className="text-xl font-semibold">Comparativo mensual</h3><p className="mt-2 max-w-3xl text-sm leading-6 text-gray-400">Ingresos nuevos y egresos reportados por mes. Los ingresos excluyen el saldo anterior; los apartados para fondos se muestran por separado.</p></div>
        <button className={button} disabled={busy} onClick={onDownload}>CSV del reporte completo</button>
      </div>
      <div className="mt-5 flex flex-wrap items-end gap-3">
        <label className="min-w-40 flex-1 text-sm sm:max-w-60">Desde<select className={select} value={from} onChange={event => { setFrom(event.target.value); if (event.target.value > to) setTo(event.target.value); }}>{data.months.map(month => <option key={month.id} value={month.id}>{monthTitle(month)}</option>)}</select></label>
        <label className="min-w-40 flex-1 text-sm sm:max-w-60">Hasta<select className={select} value={to} onChange={event => { setTo(event.target.value); if (event.target.value < from) setFrom(event.target.value); }}>{data.months.map(month => <option key={month.id} value={month.id}>{monthTitle(month)}</option>)}</select></label>
        <button className={button} onClick={() => { setFrom(data.months[0].id); setTo(data.months.at(-1)!.id); }}>Ver todo el periodo</button>
      </div>
      <p role="status" className="mt-4 text-sm text-gray-400">{months.length} {months.length === 1 ? 'mes' : 'meses'} · {monthTitle(months[0])} a {monthTitle(months.at(-1)!)} · {pendingCount} {pendingCount === 1 ? 'observación por conciliar' : 'observaciones por conciliar'}</p>
    </section>

    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Metric title="Ingresos nuevos" value={totals.income} caption="Cobros del periodo seleccionado" />
      <Metric title="Egresos reportados" value={totals.expenses} caption="Importes de la fuente" />
      <Metric title="Flujo neto del periodo" value={totals.flow} caption="Ingresos − egresos − apartados" />
      <Metric title="Saldo al cierre" value={totals.closing} caption="Conserva el saldo arrastrado" />
    </div>

    <section className={`${panel} p-5`} aria-labelledby="income-chart-heading">
      <div className="flex flex-wrap items-center justify-between gap-3"><h3 id="income-chart-heading" className="text-lg font-semibold">Ingresos vs. egresos</h3><div className="flex flex-wrap gap-4 text-sm text-gray-300"><Legend color="bg-teal-400">Ingresos nuevos</Legend><Legend color="bg-orange-400">Egresos</Legend><Legend color="bg-amber-300">Observación pendiente</Legend></div></div>
      <p className="mt-2 text-sm text-gray-400">Selecciona un mes en las barras o con el teclado para ver sus cifras y aclaraciones.</p>
      <BarChart months={months} selected={selected.id} pending={pending} onSelect={setSelectedId} />
      <div aria-live="polite" aria-atomic="true" className="mt-3 flex flex-wrap gap-x-6 gap-y-2 rounded-lg border border-gray-700 bg-gray-950/60 p-4 text-sm">
        <b>{monthTitle(selected)}</b><span className="text-teal-200">Ingresos: {money(selected.calculated.income)}</span><span className="text-orange-200">Egresos: {money(selected.expenses)}</span><span className={selected.calculated.monthly_flow < 0 ? 'text-rose-300' : 'text-gray-200'}>Flujo después de apartados: {money(selected.calculated.monthly_flow)}</span>
      </div>
    </section>

    <section className={`${panel} p-5`} aria-labelledby="balance-chart-heading">
      <div className="flex flex-wrap items-center justify-between gap-3"><h3 id="balance-chart-heading" className="text-lg font-semibold">Saldo acumulado al cierre de cada mes</h3><Legend color="bg-sky-300">Cierre calculado</Legend></div>
      <p className="mt-2 text-sm leading-6 text-gray-400">Saldo inicial del tramo: <span className="tabular-nums text-gray-200">{money(totals.opening)}</span>. La línea conserva los saldos arrastrados del reporte al cambiar el periodo.</p>
      <BalanceChart months={months} selected={selected.id} onSelect={setSelectedId} />
      <p className="mt-3 text-sm text-gray-400">La zona bajo cero se marca en rojo. Los saldos calculados siguen pendientes de respaldo y conciliación.</p>
    </section>

    <section className={`${panel} p-5`} aria-labelledby="funds-heading">
      <h3 id="funds-heading" className="text-lg font-semibold">Apartados para fondos</h3>
      <p className="mt-2 text-sm leading-6 text-gray-400">Suma del desglose en el periodo seleccionado. Su naturaleza como reserva, transferencia o pago se confirma en la conciliación.</p>
      <dl className="mt-5 grid gap-4 sm:grid-cols-3">{[['Fin de año', totals.yearEndFund], ['Jardinería', totals.gardenFund], ['Total del desglose', totals.funds]].map(([title, value]) => <div key={String(title)} className="rounded-lg border border-gray-700 bg-gray-950/50 p-4"><dt className="text-sm text-gray-400">{title}</dt><dd className="mt-2 text-xl font-semibold tabular-nums text-violet-200">{money(Number(value))}</dd></div>)}</dl>
    </section>

    <section className={`${panel} p-5`} aria-labelledby="month-detail-heading">
      <div className="flex flex-wrap items-center justify-between gap-3"><h3 id="month-detail-heading" className="text-lg font-semibold">Detalle de {monthTitle(selected)}</h3><label className="text-sm">Mes a revisar<select className={select} value={selected.id} onChange={event => setSelectedId(event.target.value)}>{months.map(month => <option key={month.id} value={month.id}>{monthTitle(month)}</option>)}</select></label></div>
      <dl className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[['Mantenimiento', selected.maintenance], ['Regularizaciones', selected.regularizations], ['Extraordinarios', selected.extraordinary], ['Apartados del mes', selected.calculated.funds]].map(([title, value]) => <div key={String(title)} className="rounded-lg bg-gray-950/60 p-3"><dt className="text-sm text-gray-400">{title}</dt><dd className="mt-2 font-medium tabular-nums">{money(Number(value))}</dd></div>)}</dl>
      <div className="mt-4 grid gap-3 text-sm sm:grid-cols-2"><Variation label="Ingresos frente al mes anterior" current={selected.calculated.income} previous={previous?.calculated.income} /><Variation label="Egresos frente al mes anterior" current={selected.expenses} previous={previous?.expenses} /></div>
      <div className="mt-5 border-t border-gray-700 pt-5"><h4 className="font-medium">Observaciones de este mes</h4>{selectedObservations.length ? <ul className="mt-3 space-y-2">{selectedObservations.map(observation => <li key={observation.case_id}><button className="flex min-h-11 w-full flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-900/70 p-3 text-left text-sm hover:bg-amber-950/30 focus-visible:outline-2 focus-visible:outline-teal-300" onClick={() => onObservation(observation.case_id)}><span>{observation.title}</span><span className={selectedReviews.get(observation.case_id) === 'validada' ? 'text-emerald-300' : 'text-amber-200'}>{statusLabels[selectedReviews.get(observation.case_id) ?? 'pendiente']} →</span></button></li>)}</ul> : <p className="mt-2 text-sm text-gray-400">No hay observaciones específicas asociadas a este mes. Revisa también las observaciones generales.</p>}</div>
      {general.length > 0 && <div className="mt-5 border-t border-gray-700 pt-5"><h4 className="font-medium">Observaciones generales del reporte</h4><div className="mt-3 flex flex-wrap gap-2">{general.map(observation => <button key={observation.case_id} className={button} onClick={() => onObservation(observation.case_id)}>{observation.title} · {statusLabels[selectedReviews.get(observation.case_id) ?? 'pendiente']}</button>)}</div></div>}
    </section>

    <section className={`${panel} overflow-hidden`} aria-labelledby="monthly-table-heading">
      <div className="p-5"><h3 id="monthly-table-heading" className="text-lg font-semibold">Cifras exactas del periodo seleccionado</h3><p className="mt-2 text-sm text-gray-400">Saldo anterior + ingresos nuevos − egresos − apartados por desglose = cierre acumulado.</p></div>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Tabla mensual, desplazamiento horizontal"><table className="w-full text-right text-sm tabular-nums"><caption className="sr-only">Comparativo mensual, valores reportados y calculados. Los importes negativos llevan signo menos.</caption><thead className="bg-gray-800 text-gray-300"><tr>{['Mes', 'Saldo anterior', 'Ingresos nuevos', 'Egresos', 'Fondos desglose', 'Flujo mensual', 'Cierre calculado', 'Cierre PDF', 'Fondos PDF', 'Observaciones'].map((title, index) => <th scope="col" className={`whitespace-nowrap px-4 py-3 font-medium ${index === 0 ? 'text-left' : ''}`} key={title}>{title}</th>)}</tr></thead><tbody className="divide-y divide-gray-800">{months.map(month => <tr key={month.id} className={month.id === selected.id ? 'bg-teal-950/30' : 'hover:bg-gray-800/60'}><th scope="row" className="whitespace-nowrap px-4 py-3 text-left font-medium"><button className="min-h-11 rounded px-2 text-teal-200 underline decoration-teal-900 underline-offset-4 focus-visible:outline-2 focus-visible:outline-teal-300" onClick={() => setSelectedId(month.id)}>{monthTitle(month)}</button></th>{[month.opening, month.calculated.income, month.expenses, month.calculated.funds, month.calculated.monthly_flow, month.calculated.closing, month.reportedClosing].map((value, index) => <td key={index} className={`whitespace-nowrap px-4 py-4 ${value < 0 ? 'text-rose-300' : ''}`}>{money(value)}</td>)}<td className={`whitespace-nowrap px-4 py-4 ${month.calculated.funds_difference ? 'bg-amber-950/50 text-amber-200' : ''}`}>{money(month.reportedFunds)}{!!month.calculated.funds_difference && <span className="mt-1 block text-xs">Diferencia: {money(month.calculated.funds_difference)}</span>}</td><td className="min-w-56 px-4 py-3">{observationsForMonth(month, pending).length ? observationsForMonth(month, pending).map(observation => <button key={observation.case_id} className="block min-h-11 rounded px-2 text-left text-xs text-amber-200 underline underline-offset-4 hover:text-amber-100 focus-visible:outline-2 focus-visible:outline-teal-300" onClick={() => onObservation(observation.case_id)}>{observation.title} →</button>) : <span className="text-gray-400">Sin pendientes específicos</span>}</td></tr>)}</tbody></table></div>
      <p className="p-5 text-sm text-gray-400">Los valores del PDF se conservan. Las marcas señalan observaciones por conciliar y se actualizan al registrar su validación.</p>
    </section>
  </div>;
}

function previousMonthId(id: string) {
  const [year, month] = id.split('-').map(Number);
  return month === 1 ? `${year - 1}-12` : `${year}-${String(month - 1).padStart(2, '0')}`;
}

function Metric({ title, value, caption }: { title: string; value: number; caption: string }) {
  return <div className={`${panel} p-5`}><p className="text-sm text-gray-400">{title}</p><strong className={`mt-2 block text-2xl font-semibold tabular-nums ${value < 0 ? 'text-rose-300' : 'text-white'}`}>{money(value)}</strong><p className="mt-2 text-xs text-gray-400">{caption}</p></div>;
}

function Legend({ color, children }: { color: string; children: React.ReactNode }) {
  return <span className="inline-flex items-center gap-2 text-sm text-gray-300"><span className={`h-2.5 w-2.5 rounded-sm ${color}`} aria-hidden="true" />{children}</span>;
}

function Variation({ label, current, previous }: { label: string; current: number; previous?: number }) {
  const value = monthlyVariation(current, previous);
  return <p className="rounded-lg border border-gray-700 p-3"><span className="block text-gray-400">{label}</span><span className="mt-2 block tabular-nums">{value ? `${deltaMoney(value.amount)} · ${value.percent === null ? 'Sin base porcentual: mes anterior en cero' : `${new Intl.NumberFormat('es-MX', { signDisplay: 'exceptZero', maximumFractionDigits: 1 }).format(value.percent)}%`}` : 'Sin mes anterior disponible en la fuente'}</span></p>;
}

type ChartProps = { months: Month[]; selected: string; onSelect: (id: string) => void };
function chartDimensions(count: number) {
  const chart = { width: Math.max(680, 108 + count * 78), height: 304, left: 90, right: 18, top: 32, bottom: 64 };
  const plotWidth = chart.width - chart.left - chart.right;
  const plotHeight = chart.height - chart.top - chart.bottom;
  const chartX = (index: number) => chart.left + ((index + 0.5) * plotWidth) / count;
  return { chart, plotWidth, plotHeight, chartX };
}
function chooseKey(event: React.KeyboardEvent<SVGGElement>, action: () => void) {
  if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); action(); }
}

function BarChart({ months, selected, pending, onSelect }: ChartProps & { pending: Observation[] }) {
  const id = useId();
  const { chart, plotWidth, plotHeight, chartX } = chartDimensions(months.length);
  const scale = chartScale(months.flatMap(month => [month.calculated.income, month.expenses]));
  const y = (value: number) => chart.top + plotHeight * (1 - value / scale.max);
  const barWidth = Math.min(26, plotWidth / months.length / 3.5);
  return <div className="mt-5 overflow-x-auto pb-2" role="group" aria-label="Barras de ingresos y egresos por mes">
    <svg viewBox={`0 0 ${chart.width} ${chart.height}`} className="w-full" style={{ minWidth: chart.width }} aria-labelledby={`${id}-title ${id}-description`}>
      <title id={`${id}-title`}>Ingresos nuevos frente a egresos mensuales</title><desc id={`${id}-description`}>Barras agrupadas con escala común que comienza en cero. Cada grupo permite seleccionar el mes. Las cifras exactas están en la tabla.</desc>
      {scale.ticks.map(tick => <g key={tick}><line x1={chart.left} x2={chart.width - chart.right} y1={y(tick)} y2={y(tick)} stroke="#374151" /><text x={chart.left - 12} y={y(tick) + 4} textAnchor="end" fill="#9ca3af" fontSize="12">{compactMoney(tick)}</text></g>)}
      {months.map((month, index) => {
        const x = chartX(index); const alerts = observationsForMonth(month, pending); const active = selected === month.id;
        return <g key={month.id} role="button" tabIndex={0} aria-pressed={active} aria-label={`${monthTitle(month)}. Ingresos ${money(month.calculated.income)}. Egresos ${money(month.expenses)}. ${alerts.length} observaciones pendientes. Ver detalle.`} className="group cursor-pointer outline-none" onClick={() => onSelect(month.id)} onFocus={() => onSelect(month.id)} onKeyDown={event => chooseKey(event, () => onSelect(month.id))} onMouseEnter={() => onSelect(month.id)}>
          <title>{`${monthTitle(month)} · Ingresos: ${money(month.calculated.income)} · Egresos: ${money(month.expenses)}`}</title>
          <rect x={x - plotWidth / months.length / 2 + 2} y={chart.top - 23} width={plotWidth / months.length - 4} height={plotHeight + 71} rx="8" fill={active ? '#0d3537' : 'transparent'} stroke={active ? '#5eead4' : 'transparent'} className="group-focus-visible:stroke-teal-200" />
          <rect x={x - barWidth - 2} y={y(month.calculated.income)} width={barWidth} height={chart.top + plotHeight - y(month.calculated.income)} rx="3" fill="#2dd4bf" />
          <rect x={x + 2} y={y(month.expenses)} width={barWidth} height={chart.top + plotHeight - y(month.expenses)} rx="3" fill="#fb923c" />
          {alerts.length > 0 && <g aria-hidden="true"><circle cx={x} cy={chart.top - 12} r="9" fill="#fcd34d" /><text x={x} y={chart.top - 8} textAnchor="middle" fill="#422006" fontWeight="700" fontSize="12">!</text></g>}
          <text x={x} y={chart.height - 37} textAnchor="middle" fill={active ? '#99f6e4' : '#d1d5db'} fontSize="12">{month.label.slice(0, 3)}</text><text x={x} y={chart.height - 19} textAnchor="middle" fill="#9ca3af" fontSize="11">{month.id.slice(0, 4)}</text>
        </g>;
      })}
    </svg>
  </div>;
}

function BalanceChart({ months, selected, onSelect }: ChartProps) {
  const id = useId();
  const { chart, plotWidth, plotHeight, chartX } = chartDimensions(months.length);
  const scale = chartScale(months.map(month => month.calculated.closing), true);
  const y = (value: number) => chart.top + (plotHeight * (scale.max - value)) / (scale.max - scale.min);
  const points = months.map((month, index) => ({ x: chartX(index), y: y(month.calculated.closing), month }));
  return <div className="mt-4 overflow-x-auto pb-2" role="group" aria-label="Saldo acumulado al cierre de cada mes">
    <svg viewBox={`0 0 ${chart.width} ${chart.height}`} className="w-full" style={{ minWidth: chart.width }} aria-labelledby={`${id}-title ${id}-description`}>
      <title id={`${id}-title`}>Saldo acumulado calculado por mes</title><desc id={`${id}-description`}>La línea incluye el saldo anterior de la fuente. Las posiciones bajo cero se muestran en rojo. Cada punto permite seleccionar el mes.</desc>
      {scale.min < 0 && <rect x={chart.left} y={y(0)} width={plotWidth} height={chart.top + plotHeight - y(0)} fill="#4c1423" opacity="0.35" />}
      {scale.ticks.map(tick => <g key={tick}><line x1={chart.left} x2={chart.width - chart.right} y1={y(tick)} y2={y(tick)} stroke={tick === 0 ? '#d1d5db' : '#374151'} strokeDasharray={tick === 0 ? '5 5' : undefined} /><text x={chart.left - 12} y={y(tick) + 4} textAnchor="end" fill="#9ca3af" fontSize="12">{compactMoney(tick)}</text></g>)}
      <polyline fill="none" stroke="#7dd3fc" strokeWidth="3" strokeLinejoin="round" points={points.map(point => `${point.x},${point.y}`).join(' ')} />
      {points.map(({ month, x, y: pointY }) => <g key={month.id} role="button" tabIndex={0} aria-pressed={selected === month.id} aria-label={`${monthTitle(month)}. Saldo al cierre ${money(month.calculated.closing)}. Ver detalle.`} className="group cursor-pointer outline-none" onClick={() => onSelect(month.id)} onFocus={() => onSelect(month.id)} onKeyDown={event => chooseKey(event, () => onSelect(month.id))} onMouseEnter={() => onSelect(month.id)}>
        <title>{`${monthTitle(month)} · Saldo al cierre: ${money(month.calculated.closing)}`}</title><circle cx={x} cy={pointY} r="22" fill="transparent" className="group-focus-visible:stroke-teal-200" stroke={selected === month.id ? '#5eead4' : 'transparent'} /><circle cx={x} cy={pointY} r={selected === month.id ? 6 : 4} fill={month.calculated.closing < 0 ? '#fda4af' : '#7dd3fc'} stroke="#111827" strokeWidth="2" /><text x={x} y={chart.height - 37} textAnchor="middle" fill="#d1d5db" fontSize="12">{month.label.slice(0, 3)}</text><text x={x} y={chart.height - 19} textAnchor="middle" fill="#9ca3af" fontSize="11">{month.id.slice(0, 4)}</text>
      </g>)}
    </svg>
    <p aria-live="polite" className="mt-3 text-sm tabular-nums text-gray-300">{monthTitle(months.find(month => month.id === selected) ?? months.at(-1)!)} · Saldo: {money((months.find(month => month.id === selected) ?? months.at(-1)!).calculated.closing)}</p>
  </div>;
}
