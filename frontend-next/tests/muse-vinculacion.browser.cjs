const fs = require('fs'), path = require('path'), ts = require('typescript');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const modules = [], ids = new Map();
const mocks = {
  '@clerk/nextjs': `const getToken=async()=>'synthetic';exports.useAuth=()=>({getToken});`,
  '@/lib/api': `exports.api={get:async()=>({...window.state}),post:async(path,body)=>{
    window.posts.push({path,body});
    if(path.endsWith('/iniciar')){window.state={estado:'esperando_codigo'};return {publicacion:'preparada'};}
    if(path.endsWith('/confirmar')){window.state={estado:'vinculado',vence_en:'2026-12-10T16:00:00Z',fuente_habilitada:false,publicador_habilitado:false,nombre_visitante_incluido:true};return {};}
    window.state={estado:'no_vinculado',disponible:true};return {};}};`,
};
function bundle(name, parent=path.join(process.cwd(),'entry.js')) {
  const alias=name.startsWith('@/')?path.join(process.cwd(),'src',name.slice(2)):null;
  const candidate=alias||(name.startsWith('.')?path.resolve(path.dirname(parent),name):null);
  const local=candidate&&['','.tsx','.ts','.js'].map(ext=>candidate+ext).find(file=>fs.existsSync(file)&&fs.statSync(file).isFile());
  const file=mocks[name]?name:local||require.resolve(name,{paths:[path.dirname(parent)]});
  if(ids.has(file))return ids.get(file);
  const id=modules.length;ids.set(file,id);modules.push('');
  let source=mocks[name]||fs.readFileSync(file,'utf8');
  if(/\.tsx?$/.test(file))source=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2020}}).outputText;
  source=source.replace(/process\.env\.NODE_ENV/g,'"production"').replace(/require\(["']([^"']+)["']\)/g,(_,dep)=>`require(${bundle(dep,file)})`);
  modules[id]=`function(require,module,exports){${source}\n}`;return id;
}
(async()=>{
  const react=bundle('react'),dom=bundle('react-dom/client');
  const component=bundle(path.join(process.cwd(),'src/components/MuseVinculacion.tsx'));
  const script=`const mods=[${modules.join(',')}],cache={};function require(id){if(!cache[id]){const m={exports:{}};cache[id]=m;mods[id](require,m,m.exports)}return cache[id].exports}require(${dom}).createRoot(document.getElementById('root')).render(require(${react}).createElement(require(${component}).default,{condominioId:'a'}));`;
  const browser=await chromium.launch({headless:true,
    ...(process.env.AXS_BROWSER_EXECUTABLE ? {executablePath:process.env.AXS_BROWSER_EXECUTABLE} : {})});
  try {
    const page=await browser.newPage({viewport:{width:390,height:844}});
    await page.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<div id="root"></div>'}));
    await page.goto('http://127.0.0.1:47981/');
    await page.evaluate(()=>{window.posts=[];window.state={estado:'no_vinculado',disponible:true};});
    await page.addScriptTag({content:script});
    const connect=page.getByRole('button',{name:'Conectar con Muse'});
    await connect.waitFor();assert.equal(await connect.isDisabled(),true);
    await page.getByText('Los avisos son genéricos y no incluyen el nombre de la visita.').waitFor();
    await page.getByRole('checkbox').check();await connect.click();
    await page.getByLabel('Código recibido por WhatsApp').fill('ABCDEF1234');
    await page.getByRole('button',{name:'Confirmar vinculación'}).click();
    await page.getByText('La conexión está verificada; los avisos aún no están activados.').waitFor();
    await page.getByText('Los avisos incluyen el nombre registrado de la visita y el movimiento.').waitFor();
    assert.deepEqual(await page.evaluate(()=>window.posts.map(x=>x.body)),[{consentimiento:true},{codigo:'ABCDEF1234'}]);
    await page.getByRole('button',{name:'Cancelar avisos'}).click();
    await page.getByText('La vinculación quedó cancelada.').waitFor();
    assert.equal(await page.evaluate(()=>window.posts.length),3);
    console.log('PASS Muse: consentimiento, código, estado honesto y revocación');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
