import type { Month, Observation, TreasuryReview } from '@/lib/treasury-api';

export function periodMonths(months: Month[], from: string, to: string) {
  return months.filter(month => (!from || month.id >= from) && (!to || month.id <= to));
}

export function periodTotals(months: Month[]) {
  return {
    income: months.reduce((sum, month) => sum + month.calculated.income, 0),
    expenses: months.reduce((sum, month) => sum + month.expenses, 0),
    flow: months.reduce((sum, month) => sum + month.calculated.monthly_flow, 0),
    opening: months[0]?.opening ?? 0,
    closing: months.at(-1)?.calculated.closing ?? 0,
    yearEndFund: months.reduce((sum, month) => sum + month.yearEndFund, 0),
    gardenFund: months.reduce((sum, month) => sum + month.gardenFund, 0),
    funds: months.reduce((sum, month) => sum + month.calculated.funds, 0),
  };
}

const normalized = (text: string) => text.toLocaleLowerCase('es-MX').normalize('NFD').replace(/[\u0300-\u036f]/g, '');
const monthNames = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];

export function observationsForMonth(month: Month, observations: Observation[]) {
  const monthName = monthNames[Number(month.id.slice(5)) - 1];
  return observations.filter(observation => {
    if (observation.case_id.endsWith('-' + month.id)) return true;
    if (observation.case_id === 'saldo') return month.calculated.closing < 0 || month.reportedClosing < 0;
    const period = normalized(observation.period);
    const years = period.match(/\b20\d{2}\b/g);
    if (years?.length && !years.includes(month.id.slice(0, 4))) return false;
    return period.includes(month.id) || period.split(/[^a-z]+/).includes(monthName);
  });
}

export function unresolved(observations: Observation[], reviews: TreasuryReview[]) {
  const states = new Map(reviews.map(review => [review.case_id, review.status]));
  return observations.filter(observation => states.get(observation.case_id) !== 'validada');
}

export function monthlyVariation(current: number, previous: number | undefined) {
  if (previous === undefined) return null;
  return { amount: current - previous, percent: previous === 0 ? null : ((current - previous) / Math.abs(previous)) * 100 };
}

// Geometry only: amounts remain integer cents throughout the financial model.
export function chartScale(values: number[], signed = false) {
  const low = signed ? Math.min(0, ...values) : 0;
  const high = Math.max(0, ...values);
  const span = high - low || 100;
  const rough = span / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = ([1, 2, 2.5, 5, 10].find(value => value * power >= rough) ?? 10) * power;
  const min = Math.floor(low / step) * step;
  const max = Math.ceil((high || (low === 0 ? span : 0)) / step) * step;
  const ticks = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) => min + index * step);
  return { min, max, ticks };
}
