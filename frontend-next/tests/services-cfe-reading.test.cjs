const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const source = ts.transpileModule(fs.readFileSync('src/components/LecturaReciboCfe.tsx', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
}).outputText;

function render(total, due, state = {}, canCreate = true) {
  const reading = {
    source_version: 1, period_matches_receipt: true, status: 'pending_review', ...state,
    data: { period_start: '2026-01-01', period_end: '2026-02-28', due_on: '2026-03-10', cutoff_from: '2026-03-11',
      tariff: '01', consumption_kwh: 100, displayed_total: due, previous_net_balance: '0.00',
      charges: { energy: '100.00', vat: '16.00', period_charge: '116.00', public_lighting: '0.00', total },
      bands: [], history: [] },
  };
  const states = [reading, 'ready', ''];
  const mod = { exports: {} };
  vm.runInThisContext(`(function(require,module,exports){${source}\n})`)(name => {
    if (name === 'react') return { ...React, useState: () => [states.shift(), () => {}], useEffect: () => {} };
    if (name === '@clerk/nextjs') return { useAuth: () => ({ getToken: () => {} }) };
    if (name === '@/lib/services-api') return {};
    return require(name);
  }, mod, mod.exports);
  return renderToStaticMarkup(React.createElement(mod.exports.default, { path: '/fixture', canCreate, timeZone: 'America/Mexico_City' }));
}

test('conserva ambos importes y muestra el redondeo hacia abajo como nota, no como alerta', () => {
  const html = render('123.20', '123.00');
  assert.match(html, /Importe total del recibo<\/dt><dd[^>]*>\$123\.20/);
  assert.match(html, /Importe a cobrar por el sistema<\/dt><dd[^>]*>\$123\.00/);
  assert.match(html, /Redondeo inferido: -\$0\.20/);
  assert.doesNotMatch(html, /role="alert"/);
});

test('reconoce redondeo hacia arriba sin perder el signo de la diferencia', () => {
  assert.match(render('123.80', '124.00'), /Redondeo inferido: \+\$0\.20/);
});

test('si los importes coinciden no muestra nota ni alerta', () => {
  assert.doesNotMatch(render('123.00', '123.00'), /Redondeo inferido|Diferencia por revisar|role="alert"/);
});

test('no infiere redondeo en empate, monto no entero o diferencia mayor a medio peso', () => {
  for (const [total, due] of [['123.50', '124.00'], ['123.35', '123.33'], ['123.49', '124.00']]) {
    const html = render(total, due);
    assert.match(html, /role="alert"[^>]*>Diferencia por revisar:/);
    assert.doesNotMatch(html, /Redondeo inferido/);
  }
});

test('un importe no válido no genera una inferencia', () => {
  const html = render('123.20', '');
  assert.match(html, /No se pudieron comparar los importes/);
  assert.doesNotMatch(html, /Redondeo inferido/);
});

test('ofrece una decisión sólo con la revisión habilitada, permiso de escritura y ficha pendiente', () => {
  assert.doesNotMatch(render('123.20', '123.00'), /Confirmar lectura|Marcar para revisión/);
  const enabled = { review_enabled: true };
  const pending = render('123.20', '123.00', enabled);
  assert.match(pending, /Confirmar lectura/);
  assert.match(pending, /Marcar para revisión/);
  assert.doesNotMatch(render('123.20', '123.00', enabled, false), /Confirmar lectura|Marcar para revisión/);
  for (const [status, label] of [['confirmed', 'Lectura confirmada'], ['needs_review', 'Marcada para revisión']]) {
    const reviewed = render('123.20', '123.00', { ...enabled, status, reviewed_at: '2026-12-08T16:00:00Z' });
    assert.match(reviewed, new RegExp(label));
    assert.match(reviewed, /<time dateTime="2026-12-08T16:00:00Z"/);
    assert.doesNotMatch(reviewed, /Confirmar lectura|Marcar para revisión/);
  }
});
