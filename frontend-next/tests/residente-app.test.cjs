const test = require('node:test'), assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), ts = require('typescript');
function load(name) {
  const file = path.join(__dirname, '../src/lib', name + '.ts');
  const source = ts.transpileModule(fs.readFileSync(file, 'utf8'), {compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
  const module = {exports:{}};
  new Function('require','module','exports',source)(dep => dep.startsWith('.') ? load(dep.slice(2)) : require(dep), module, module.exports);
  return module.exports;
}
const {residentTab,movimientosResidente,invitacionesResidente} = load('residente-app');
const visit = {visita_id:'v',estado:'pendiente',created_at:'2026-12-10T10:00:00',entrada_registrada_en:null,salida_registrada_en:null,qr_token:'qr',qr_vigencia:'2026-12-10T20:00:00'};
test('movement history uses recorded entry and exit, not creation', () => {
  assert.deepEqual(movimientosResidente([visit]),[]);
  const result=movimientosResidente([{...visit,entrada_registrada_en:'2026-12-10T12:00:00',salida_registrada_en:'2026-12-10T13:00:00Z'}]);
  assert.deepEqual(result.map(r=>r.tipo),['Salida','Entrada']);
  assert.equal(result[1].timestamp,Date.parse('2026-12-10T12:00:00Z'));
});
test('invitations exclude expired QR, cancelled and already entered visits', () => {
  const source=[visit,{...visit,visita_id:'expired',qr_vigencia:'2026-12-10T11:00:00Z'},{...visit,visita_id:'cancelled',estado:'cancelada'},{...visit,visita_id:'inside',entrada_registrada_en:'2026-12-10T12:00:00Z'}];
  assert.deepEqual(invitacionesResidente(source,Date.parse('2026-12-10T14:00:00Z')).map(v=>v.visita_id),['v']);
  assert.equal(source.length,4);
});
test('bad timestamps cannot make a QR appear valid', () => {
  assert.deepEqual(invitacionesResidente([{...visit,qr_vigencia:'not-a-date'}],Date.now()),[]);
});
test('deep links accept only resident navigation names', () => {
  assert.equal(residentTab('movimientos'),'movimientos');
  assert.equal(residentTab('vivienda'),'vivienda');
  assert.equal(residentTab('/dashboard/admin'),'inicio');
});
