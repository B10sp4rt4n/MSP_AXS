import { ApiError } from './api';

const BASE = process.env.NEXT_PUBLIC_API_URL;

export async function servicesRequest<T>(path: string, token: string, options: {
  method?: string; body?: unknown; signal?: AbortSignal; file?: boolean;
} = {}): Promise<T> {
  if (!BASE) throw new ApiError('Servicios y recibos aún no está configurado.', 503);
  const isForm = options.body instanceof FormData;
  const response = await fetch(`${BASE}/servicios${path}`, {
    method: options.method || 'GET', cache: 'no-store', signal: options.signal,
    headers: { Authorization: `Bearer ${token}`, ...(!isForm && options.body ? { 'Content-Type': 'application/json' } : {}) },
    body: isForm ? options.body as FormData : options.body ? JSON.stringify(options.body) : undefined,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(typeof body.detail === 'string' ? body.detail : 'No se pudo completar la operación.', response.status);
  }
  return (options.file ? response.blob() : response.json()) as Promise<T>;
}

export type ServiceContext = {
  id: string; tenant_id: string; relationship_id: string | null; admin_scope_id: number | null;
  purpose: string; label: string; kind: 'vivienda' | 'comunes'; timezone: string;
  can_create: boolean; can_validate: boolean;
};
export type ServiceAccount = { account_id: string; alias: string; scope: string; actions: string[] };
export type ServiceBill = {
  bill_id: string; reference: string; period_start: string; period_end: string;
  issued_on: string; due_on: string; amount: string; currency: 'MXN' | 'USD'; current_version: number; created_at: string;
};
export type DocumentVersion = {
  version_id: string; version: number; status: string; mime_type: string; size_bytes: number; created_at: string; sha256: string;
};

export function contextPath(ctx: ServiceContext) {
  const query = new URLSearchParams({ purpose: ctx.purpose });
  if (ctx.relationship_id) query.set('relationship', ctx.relationship_id);
  if (ctx.admin_scope_id !== null) query.set('admin_scope_id', String(ctx.admin_scope_id));
  return { root: `/${encodeURIComponent(ctx.tenant_id)}`, query: `?${query}` };
}
