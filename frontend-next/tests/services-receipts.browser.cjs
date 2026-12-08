// Synthetic identities; real service API, PostgreSQL and production components.
const fs=require('fs'),path=require('path'),ts=require('typescript'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const {chromium}=require('playwright');
const modules=[],ids=new Map();
const base=process.env.AXS_SERVICES_BROWSER_BASE;
if(!base || !base.startsWith('http://127.0.0.1:')) throw Error('Disposable loopback API required');
const mocks={'@clerk/nextjs':`const getToken=async()=>window.fixtureSession.token;exports.useAuth=()=>({getToken,userId:window.fixtureSession.id,isLoaded:true});`};
function bundle(name,parent=path.join(process.cwd(),'entry.js')) {
 const alias=name.startsWith('@/')?path.join(process.cwd(),'src',name.slice(2)):null;
 const candidate=alias||(name.startsWith('.')?path.resolve(path.dirname(parent),name):null);
 const local=candidate&&['','.tsx','.ts','.js'].map(ext=>candidate+ext).find(f=>fs.existsSync(f)&&fs.statSync(f).isFile());
 const file=mocks[name]?name:local||require.resolve(name,{paths:[path.dirname(parent)]});
 if(ids.has(file))return ids.get(file);
 const id=modules.length;ids.set(file,id);modules.push('');
 let source=mocks[name]||fs.readFileSync(file,'utf8');
 if(/\.tsx?$/.test(file))source=ts.transpileModule(source,{fileName:file,compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2020}}).outputText;
 source=source.replace(/process\.env\.NODE_ENV/g,'"production"').replace(/process\.env\.NEXT_PUBLIC_API_URL/g,JSON.stringify(base))
  .replace(/require\(["']([^"']+)["']\)/g,(_,dep)=>`require(${bundle(dep,file)})`);
 modules[id]=`function(require,module,exports){${source}\n}`;return id;
}
(async()=>{
 const react=bundle('react'),dom=bundle('react-dom/client'),sync=bundle('react-dom'),component=bundle(path.join(process.cwd(),'src/components/ServiciosClient.tsx'));
 const script=`const mods=[${modules.join(',')}],cache={};function require(id){if(!cache[id]){const m={exports:{}};cache[id]=m;mods[id](require,m,m.exports)}return cache[id].exports}const root=require(${dom}).createRoot(document.getElementById('root'));window.renderSession=()=>require(${sync}).flushSync(()=>root.render(require(${react}).createElement(require(${component}).default)));window.renderSession();`;
 try{new (require('node:vm').Script)(script,{filename:'services-component-bundle.js'});}catch(error){
  const match=error.stack.match(/services-component-bundle\.js:(\d+)/);
  if(match)console.error('Bundle parse location:',script.split('\n')[Number(match[1])-1]);
  throw error;
 }
 if(process.env.AXS_SERVICES_BUNDLE_ONLY==='1'){console.log('PASS services component bundle syntax');return;}
 const postcss=require('postcss'),tailwind=require('@tailwindcss/postcss');
 const css=await postcss([tailwind()]).process(fs.readFileSync('src/app/globals.css','utf8'),{from:path.resolve('src/app/globals.css')});
 const browser=await chromium.launch({headless:true});
 let page; const errors=[],responses=[];
 try{
  page=await browser.newPage({viewport:{width:390,height:844},acceptDownloads:true});
  page.on('pageerror',e=>errors.push(e.message));
  page.on('response',r=>{if(r.url().includes('/servicios/'))responses.push({path:new URL(r.url()).pathname,status:r.status()})});
  await page.goto(`${base}/__services_fixture_ui`);
  await page.addStyleTag({content:css.css});
  await page.evaluate(token=>{window.fixtureSession={id:'synthetic-alice',token}},process.env.AXS_SERVICES_BROWSER_ALICE_TOKEN);
  await page.addScriptTag({content:script});
  await page.getByLabel('Expediente',{exact:true}).waitFor();
  await page.getByLabel('Expediente',{exact:true}).selectOption('alice_private');
  await page.getByText('Registrar un recibo',{exact:true}).click();
  await page.getByLabel('Referencia del recibo',{exact:true}).fill('Luz · Ensayo sintético');
  for(const [label,value] of [['Periodo inicial','2026-09-01'],['Periodo final','2026-11-01'],['Fecha de emisión','2026-11-02'],['Fecha de vencimiento','2026-11-21']])await page.getByLabel(label,{exact:true}).fill(value);
  await page.getByLabel('Importe del recibo',{exact:true}).fill('262.20');
  const pdf=Buffer.from(process.env.AXS_SERVICES_BROWSER_PDF,'base64');
  await page.getByLabel('Archivo del recibo',{exact:true}).setInputFiles({name:'bill.pdf',mimeType:'application/pdf',buffer:pdf});
  await page.getByRole('button',{name:'Guardar recibo',exact:true}).click();
  await page.getByRole('button',{name:'Descargar versión 1',exact:true}).waitFor();
  const downloadPromise=page.waitForEvent('download');
  await page.getByRole('button',{name:'Descargar versión 1',exact:true}).click();
  const download=await downloadPromise;
  const original=fs.readFileSync(await download.path());
  assert.equal(crypto.createHash('sha256').update(original).digest('hex'),crypto.createHash('sha256').update(pdf).digest('hex'));
  const reading=page.getByRole('region',{name:'Lectura del recibo'});
  await reading.getByRole('button',{name:'Leer PDF de CFE',exact:true}).click();
  await reading.getByText('Redondeo inferido:',{exact:false}).waitFor();
  await reading.getByRole('button',{name:'Confirmar lectura',exact:true}).click();
  await reading.getByText('Lectura confirmada · Versión 1',{exact:true}).waitFor();
  await page.getByText('Sustituir archivo',{exact:true}).click();
  const details=page.getByRole('region',{name:'Detalle del recibo'});
  await details.getByLabel('Archivo del recibo',{exact:true}).setInputFiles({name:'replacement.pdf',mimeType:'application/pdf',buffer:pdf});
  await details.getByRole('button',{name:'Guardar nueva versión',exact:true}).click();
  await page.getByRole('button',{name:'Descargar versión 2',exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'Descargar versión 1',exact:true}).count(),1);
  await page.getByText('Versión 1 · Sustituida',{exact:true}).waitFor();
  await reading.getByRole('button',{name:'Leer PDF de CFE',exact:true}).click();
  await reading.getByText('Pendiente de confirmar · Versión 2',{exact:true}).waitFor();
  await reading.getByRole('button',{name:'Marcar para revisión',exact:true}).click();
  await reading.getByText('Marcada para revisión · Versión 2',{exact:true}).waitFor();
  const screenshots=process.env.AXS_SERVICES_SCREENSHOTS;fs.mkdirSync(screenshots,{recursive:true});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.screenshot({path:path.join(screenshots,'services-mobile.png'),fullPage:true});
  await page.setViewportSize({width:1280,height:900});
  await page.screenshot({path:path.join(screenshots,'services-desktop.png'),fullPage:true});
  const selects=await page.getByLabel('Actuar desde',{exact:true}).locator('option').evaluateAll(options=>options.map(o=>({value:o.value,label:o.textContent})));
  const other=selects.find(o=>o.value==='v:rel_b');assert.ok(other);
  await page.getByLabel('Actuar desde',{exact:true}).selectOption(other.value);
  await page.getByLabel('Expediente',{exact:true}).selectOption('private_b');
  assert.equal(await page.getByText('Luz · Ensayo sintético',{exact:true}).count(),0);
  await page.getByRole('button',{name:'Servicios comunes',exact:true}).click();
  await page.getByRole('heading',{name:'Sin accesos en esta vista',exact:true}).waitFor();
  // Session switch clears all component state and fetches the new identity.
  await page.evaluate(token=>{window.fixtureSession={id:'synthetic-admin',token};window.renderSession()},process.env.AXS_SERVICES_BROWSER_ADMIN_TOKEN);
  await page.getByLabel('Expediente',{exact:true}).waitFor();
  await page.getByRole('button',{name:'Servicios comunes',exact:true}).click();
  await page.getByText('Personas y viviendas',{exact:true}).click();
  await page.getByLabel('Persona',{exact:true}).waitFor();
  await page.getByLabel('Persona',{exact:true}).selectOption('bob');
  await page.getByLabel('Vivienda',{exact:true}).selectOption('home_a');
  await page.getByLabel('Referencia de validación',{exact:true}).fill('Registro sintético validado');
  assert.equal(await page.getByRole('button',{name:'Registrar vínculo validado',exact:true}).isDisabled(),true);
  await page.getByRole('checkbox').check();
  const validated=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().includes('/relaciones?'));
  await page.getByRole('button',{name:'Registrar vínculo validado',exact:true}).click();
  assert.equal((await validated).status(),200);
  await page.getByLabel('Persona',{exact:true}).waitFor();
  assert.equal(await page.getByText('Luz · Ensayo sintético',{exact:true}).count(),0);
  await page.screenshot({path:path.join(screenshots,'services-common.png'),fullPage:true});
  await page.evaluate(token=>{window.fixtureSession={id:'synthetic-alice-again',token};window.renderSession()},process.env.AXS_SERVICES_BROWSER_ALICE_TOKEN);
  await page.getByLabel('Expediente',{exact:true}).waitFor();
  await page.getByLabel('Expediente',{exact:true}).selectOption('alice_private');
  await page.getByRole('button',{name:'Descargar versión 2',exact:true}).waitFor();
  const revoke=await fetch(`${base}/__services_fixture_revoke`,{method:'POST'});assert.equal(revoke.status,200);
  let extraDownloads=0;page.on('download',()=>extraDownloads++);
  await page.getByRole('button',{name:'Descargar versión 2',exact:true}).click();
  await page.getByRole('alert').waitFor();
  assert.equal(extraDownloads,0);
  assert.equal(await page.getByRole('button',{name:'Descargar versión 2',exact:true}).count(),0);
  assert.deepEqual(errors,[]);
  console.log('PASS services browser → real HTTP → PostgreSQL: upload/download, review of two independent versions, tenant/session isolation, governed relationship form, revocation. Clerk and private object storage are synthetic.');
 }catch(error){
  console.error('Synthetic browser errors:',JSON.stringify(errors));
  console.error('Synthetic API responses:',JSON.stringify(responses));
  if(page)console.error('Synthetic page state:',await page.locator('body').innerText());
  throw error;
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
