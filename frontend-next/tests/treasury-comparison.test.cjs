const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

// Run the actual financial projection and chart components, with synthetic data.
const cache = new Map();
function load(filename) {
  if (cache.has(filename)) return cache.get(filename);
  const module = { exports: {} };
  const source = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    fileName: filename,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  }).outputText;
  function localRequire(name) {
    if (name.startsWith('@/') || name.startsWith('.')) {
      const base = name.startsWith('@/') ? path.resolve(__dirname, '../src', name.slice(2)) : path.resolve(path.dirname(filename), name);
      const candidate = ['.tsx', '.ts', '.js'].map(ext => base + ext).find(file => fs.existsSync(file));
      if (candidate) return load(candidate);
    }
    return require(name);
  }
  vm.runInThisContext(`(function(require,module,exports){${source}\n})`, { filename })(localRequire, module, module.exports);
  cache.set(filename, module.exports);
  return module.exports;
}
const root = path.resolve(__dirname, '../src/components/treasury');
const model = load(path.join(root, 'comparison-model.ts'));
const Comparison = load(path.join(root, 'MonthlyComparison.tsx')).default;

function month(id, fields = {}) {
  const value = { id, label: ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto'][Number(id.slice(5)) - 1] || 'Mes',
    opening: 0, maintenance: 0, regularizations: 0, extraordinary: 0, expenses: 0, yearEndFund: 0, gardenFund: 0, ...fields };
  const income = value.maintenance + value.regularizations + value.extraordinary;
  const funds = value.yearEndFund + value.gardenFund;
  const flow = income - value.expenses - funds;
  return { ...value, reportedIncome: value.opening + income, reportedFunds: funds, reportedClosing: value.opening + flow,
    calculated: { income, funds, monthly_flow: flow, closing: value.opening + flow, funds_difference: 0, closing_difference: 0, income_difference: 0 } };
}
const months = [
  month('2026-01', { opening: 50000, maintenance: 100000, expenses: 120000, yearEndFund: 10000 }),
  month('2026-02', { opening: 20000, maintenance: 10000, expenses: 40000, gardenFund: 1000 }),
  month('2026-03', { opening: -11000, expenses: 20000 }),
];
function observation(case_id, period = 'Periodo completo') {
  return { case_id, period, title: `Aclaración ${case_id}`, category: 'Sintética', finding: 'Hallazgo de prueba ficticio.', action: 'Revisar el respaldo de prueba.', requires_support: true };
}
function report(changes = {}) {
  return { report_id: 'synthetic', title: 'Reporte ficticio', currency: null, months, reviews: [], observations: [observation('ingresos'), observation('saldo'), observation('fondos-2026-02', 'Febrero')], ...changes };
}
function render(data = report()) {
  return renderToStaticMarkup(React.createElement(Comparison, { data, busy: false, onDownload() {}, onObservation() {} }));
}

test('income excludes carryover and funds remain separate from reported expenses', () => {
  const totals = model.periodTotals(months);
  assert.deepEqual(totals, { income: 110000, expenses: 180000, flow: -81000, opening: 50000, closing: -31000, yearEndFund: 10000, gardenFund: 1000, funds: 11000 });
  assert.equal(totals.opening + totals.flow, totals.closing);
  assert.notEqual(totals.income, months.reduce((sum, value) => sum + value.reportedIncome, 0));
});

test('filtering to a month preserves its actual opening and closing rather than resetting to zero', () => {
  const visible = model.periodMonths(months, '2026-02', '2026-02');
  assert.equal(visible.length, 1);
  assert.deepEqual(model.periodTotals(visible), { income: 10000, expenses: 40000, flow: -31000, opening: 20000, closing: -11000, yearEndFund: 0, gardenFund: 1000, funds: 1000 });
  assert.equal(model.periodMonths(months, '2026-02', '2026-03').length, 2);
});

test('month alerts match month ids and periods without spilling into another year', () => {
  const august = month('2026-08');
  const observations = [observation('obra', 'Agosto de 2026'), observation('obra-antigua', 'Agosto de 2025'), observation('otra', 'Septiembre'), observation('fondos-2026-08', 'Periodo completo'), observation('ingresos')];
  assert.deepEqual(model.observationsForMonth(august, observations).map(row => row.case_id), ['obra', 'fondos-2026-08']);
  assert.deepEqual(model.observationsForMonth(months[0], [observation('saldo')]), []);
  assert.equal(model.observationsForMonth(months[1], [observation('saldo')]).length, 1);
});

test('validated cases stop being pending while in-review cases remain visible', () => {
  const observations = [observation('saldo'), observation('fondos-2026-02'), observation('ingresos')];
  const result = model.unresolved(observations, [{ case_id: 'saldo', status: 'validada' }, { case_id: 'ingresos', status: 'en_revision' }]);
  assert.deepEqual(result.map(row => row.case_id), ['fondos-2026-02', 'ingresos']);
});

test('percentage comparisons handle missing and zero previous months', () => {
  assert.equal(model.monthlyVariation(1000, undefined), null);
  assert.deepEqual(model.monthlyVariation(1000, 0), { amount: 1000, percent: null });
  assert.deepEqual(model.monthlyVariation(15000, 10000), { amount: 5000, percent: 50 });
});

test('chart scales contain zero and all amounts with a finite range for empty or zero data', () => {
  for (const values of [[], [0], [-100], [-31000, 20000], [1, 900000000000]]) {
    const scale = model.chartScale(values, true);
    assert.ok(scale.min <= Math.min(0, ...values));
    assert.ok(scale.max >= Math.max(0, ...values));
    assert.ok(scale.max > scale.min);
    assert.ok(scale.ticks.every(Number.isFinite));
  }
});

test('actual chart output includes grouped bars, balance, reserves and exact values without NaN', () => {
  const html = render();
  assert.match(html, /Ingresos vs\. egresos/);
  assert.match(html, /Saldo acumulado al cierre de cada mes/);
  assert.match(html, /Apartados para fondos/);
  assert.match(html, /Cifras exactas del periodo seleccionado/);
  assert.match(html, /role="button" tabindex="0"/);
  assert.match(html, /Ingresos \$1,000\.00\. Egresos \$1,200\.00/);
  assert.match(html, /−\$310\.00/);
  assert.match(html, /CSV del reporte completo/);
  assert.doesNotMatch(html, /NaN|Infinity/);
});

test('zero-only report renders finite selectable charts and no made-up percentage', () => {
  const html = render(report({ months: [month('2026-01')], observations: [] }));
  assert.doesNotMatch(html, /NaN|Infinity/);
  assert.match(html, /Sin mes anterior disponible/);
  assert.match(html, /0 observaciones por conciliar/);
});

test('month-specific observation is counted once across negative months', () => {
  const html = render(report({ observations: [observation('saldo')] }));
  assert.match(html, /1 observación por conciliar/);
  const validated = render(report({ observations: [observation('saldo')], reviews: [{ case_id: 'saldo', status: 'validada' }] }));
  assert.match(validated, /0 observaciones por conciliar/);
  assert.match(validated, /Validada/);
});
