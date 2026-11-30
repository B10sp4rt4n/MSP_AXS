// One-shot synthetic test. No listener, credentials or document bytes in logs.
import { createHmac, createHash } from 'node:crypto';

const API = 'https://axs-services-backend-production.up.railway.app';
const TENANT = 'axs_services_demo_a';
const ACTOR = 'axs_services_alice';
const ADMIN = 'axs_demo_admin_a';
const env = process.env;
let checks = 0;
function check(value: unknown, label: string): asserts value {
  if (!value) throw new Error(label);
  checks++;
  console.log('SERVICES_CHECK ' + label);
}
function token(actor: string) {
  check([ACTOR, ADMIN, 'axs_services_bob'].includes(actor), 'synthetic actor');
  const encode = (v: object) => Buffer.from(JSON.stringify(v)).toString('base64url');
  const now = Math.floor(Date.now() / 1000);
  const body = encode({ alg: 'HS256', typ: 'JWT' }) + '.' +
    encode({ sub: actor, method: 'local', iat: now, exp: now + 300 });
  return body + '.' + createHmac('sha256', env.AXS_TEST_SECRET!).update(body).digest('base64url');
}
async function req(actor: string | null, method: string, path: string, expected: number, body?: object | FormData) {
  const multipart = body instanceof FormData;
  const response = await fetch(API + path, { method, redirect: 'error', signal: AbortSignal.timeout(45000),
    headers: { ...(actor ? { Authorization: 'Bearer ' + token(actor) } : {}),
      ...(!multipart && body ? { 'Content-Type': 'application/json' } : {}) },
    ...(body ? { body: multipart ? body : JSON.stringify(body) } : {}) });
  check(response.status === expected, `${method} ${path.split('?')[0]} HTTP ${response.status} expected ${expected}`);
  check(response.headers.get('cache-control')?.includes('no-store'), 'private response no-store');
  return response;
}
function query(ctx: any) {
  const params = new URLSearchParams({ purpose: ctx.purpose });
  if (ctx.relationship_id) params.set('relationship', ctx.relationship_id);
  if (ctx.admin_scope_id) params.set('admin_scope_id', String(ctx.admin_scope_id));
  return '?' + params;
}
async function run() {
  check(env.APP_ENV === 'development' && env.NEON_DEV_ENDPOINT === 'ep-young-cherry-b5d13jph', 'isolated endpoints');
  check(!!env.AXS_TEST_SECRET && !env.AXS_TEST_SECRET.includes('${{'), 'resolved signing reference');
  if (env.AXS_SERVICES_SMOKE_ENABLED !== 'true') { console.log('SERVICES_SMOKE_DISABLED'); return; }
  const content = Buffer.from(env.AXS_SYNTHETIC_PDF_BASE64!, 'base64');
  check(content.toString('ascii', 0, 5) === '%PDF-', 'static synthetic PDF');
  await req(null, 'GET', '/servicios/contextos', 401);
  const contexts = await (await req(ACTOR, 'GET', '/servicios/contextos', 200)).json() as any[];
  const own = contexts.find(c => c.tenant_id === TENANT && c.relationship_id === 'axs_services_rel_a');
  const other = contexts.find(c => c.tenant_id === 'axs_services_demo_b');
  check(own && other, 'two independent housing contexts');
  const base = `/servicios/${TENANT}/expedientes`;
  const account = 'c104632e-6c8b-4869-85be-8d4740af4924';
  const bill = '068918ba-9ccf-481e-904d-a9c12491a9b9';
  const v1 = '49b6f038-7b3b-4611-a58f-42d2bca4b45a';
  const v2 = '7c9c1c95-2f77-4f7c-a7f9-9770c3f7f6e9';
  const existing = await (await req(ACTOR, 'GET', base + query(own), 200)).json() as any[];
  if (!existing.some(a => a.account_id === account)) await req(ACTOR, 'POST', base + query(own), 200,
    { account_id: account, alias: 'Luz · Recibo ficticio automatizado' });
  const upload = (metadata: object) => {
    const form = new FormData(); form.set('metadata', JSON.stringify(metadata));
    form.set('archivo', new Blob([content], { type: 'application/pdf' }), 'recibo-ficticio.pdf'); return form;
  };
  const metadata = { bill_id: bill, operation_id: v1, reference: 'ENSAYO FICTICIO S2 20261130',
    period_start: '2026-11-01', period_end: '2026-11-30', issued_on: '2026-11-30',
    due_on: '2026-12-10', amount: '123.45', currency: 'MXN' };
  const billsPath = `${base}/${account}/recibos`;
  const first = await (await req(ACTOR, 'POST', billsPath + query(own), 200, upload(metadata))).json();
  const retry = await (await req(ACTOR, 'POST', billsPath + query(own), 200, upload(metadata))).json();
  check(JSON.stringify(first) === JSON.stringify(retry), 'idempotent upload');
  const versionsPath = `${billsPath}/${bill}/versiones`;
  const filePath = `${versionsPath}/${v1}/archivo`;
  const download = await req(ACTOR, 'GET', filePath + query(own), 200);
  check(download.headers.get('content-disposition')?.startsWith('attachment'), 'attachment delivery');
  check(createHash('sha256').update(Buffer.from(await download.arrayBuffer())).digest('hex') ===
    createHash('sha256').update(content).digest('hex'), 'private provider bytes SHA256');
  await req(null, 'GET', filePath + query(own), 401);
  const bobContexts = await (await req('axs_services_bob', 'GET', '/servicios/contextos', 200)).json() as any[];
  await req('axs_services_bob', 'GET', filePath + query(bobContexts.find(c => c.tenant_id === TENANT)), 404);
  await req(ACTOR, 'GET', filePath.replace(TENANT, 'axs_services_demo_b') + query(other), 404);
  const admins = await (await req(ADMIN, 'GET', '/servicios/contextos', 200)).json() as any[];
  const common = admins.find(c => c.tenant_id === TENANT && c.kind === 'comunes');
  check(common?.can_validate, 'governed common context');
  await req(ADMIN, 'GET', filePath + query(common), 404);
  const versions = await (await req(ACTOR, 'GET', versionsPath + query(own), 200)).json() as any[];
  if (versions.length === 1) await req(ACTOR, 'POST', versionsPath + query(own), 200,
    upload({ operation_id: v2, expected_version: 1 }));
  const history = await (await req(ACTOR, 'GET', versionsPath + query(own), 200)).json() as any[];
  check(history.length === 2 && history.some(v => v.version === 1) && history.some(v => v.version === 2), 'two preserved versions');
  await req(ADMIN, 'GET', `/servicios/${TENANT}/catalogo-vinculos` + query(common), 200);
  const commonAccount = '6080d69b-c574-4003-9fa2-faeebf6e0796';
  await req(ADMIN, 'POST', base + query(common), 200,
    { account_id: commonAccount, alias: 'Agua común · Ejemplo ficticio' });
  await req(ADMIN, 'POST', `${base}/${commonAccount}/recibos` + query(common), 200,
    upload({ ...metadata, bill_id: '36caf427-1c9f-4ec0-938e-47a3e23f21b2',
      operation_id: '6bbd69e9-03ae-425c-9e10-bb37d99d5e24' }));
  const relation = '19753ec9-7ca5-436a-891c-bc8c37e03c50';
  await req(ADMIN, 'POST', `/servicios/${TENANT}/relaciones` + query(common), 200,
    { relationship_id: relation, usuario_id: ACTOR, casa_id: 'axs_services_home_a', kind: 'autorizado',
      source_ref: 'Ensayo sintético de revocación S2', valid_from: '2026-11-30T00:00:00Z' });
  const temporary = { ...own, relationship_id: relation };
  const revokedAccount = '672d2bf2-b67c-4f53-8eeb-2c42a8b5ede3';
  await req(ACTOR, 'POST', base + query(temporary), 200,
    { account_id: revokedAccount, alias: 'Ensayo de revocación · Ficticio' });
  const revokedBill = 'b0d4d723-d8c2-4adf-85fd-7287d58f02a8';
  const revokedVersion = 'd2fe674b-8718-4fe9-b6f6-6ba249c8ebd0';
  const revokedPath = `${base}/${revokedAccount}/recibos/${revokedBill}/versiones/${revokedVersion}/archivo`;
  await req(ACTOR, 'POST', `${base}/${revokedAccount}/recibos` + query(temporary), 200,
    upload({ ...metadata, bill_id: revokedBill, operation_id: revokedVersion }));
  await req(ACTOR, 'GET', revokedPath + query(temporary), 200);
  await req(ADMIN, 'POST', `/servicios/${TENANT}/relaciones/${relation}/revocar` + query(common), 200,
    { expected_version: 1 });
  await req(ACTOR, 'GET', revokedPath + query(temporary), 404);
  console.log('SERVICES_SMOKE_RESULT ' + JSON.stringify({ status: 'PASS', checks, provider: 'private Blob', tenant: TENANT }));
}
run().catch(() => { console.error('SERVICES_SMOKE_RESULT FAIL; inspect bounded check labels'); process.exitCode = 1; });
