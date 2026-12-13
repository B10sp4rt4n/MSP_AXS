const fs=require('fs'),path=require('path'),ts=require('typescript'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const modules=[],ids=new Map();
const mocks={
 '@clerk/nextjs':`const getToken=async()=>'synthetic';exports.useAuth=()=>({getToken});`,
 'next/navigation':`exports.useRouter=()=>({back(){},push(){}});`,
 '@/lib/api':`exports.ApiError=class ApiError extends Error {};const copy=v=>JSON.parse(JSON.stringify(v));exports.api={
 get:async p=>{
  if(p==='/condominios/')return [{condominio_id:'a',nombre:'Residencial de prueba'}];
  if(p.endsWith('/destinos'))return [{destino_id:'home',nombre:'Casa 101',tipo:'casa'}];
  if(p.endsWith('/reglas-acceso'))return copy(window.rules);
  if(p.startsWith('/solicitudes-acceso/'))return [];
  if(p.startsWith('/identificaciones/'))return {estado:window.photos.length?'guardada':'sin_identificacion',evidencias:copy(window.photos)};
  if(p.startsWith('/visitas/'))return copy(window.visit);
  throw Error(p);
 },post:async(p,b)=>{
  if(!p.startsWith('/visitas/pendiente/'))throw Error(p);
  window.creates.push(copy(b));
  if(!window.visit)window.visit={...b,visita_id:'CAS-'+b.registro_id.replaceAll('-',''),estado:'pendiente',destino_tipo:'vivienda',casa_unidad:'101',autorizada_por:null,autorizada_en:null,qr_token:null,entrada_registrada_en:null,salida_registrada_en:null};
  if(window.createFails)throw Error('Respuesta de creación perdida');
  return copy(window.visit);
 },upload:async(p,b)=>{
  window.captures.push(b.get('captura_id'));
  if(window.photoFails)throw Error('No se confirmó el guardado; conserva las capturas y reintenta');
  window.photos=['ine_frente','ine_reverso'].map((lado,i)=>({evidencia_id:'photo'+i,lado,nombre:b.get('nombre'),created_at:new Date().toISOString()}));
  return {evidencias:copy(window.photos)};
 },download:async()=>new Blob(['synthetic'],{type:'image/jpeg'}),
 patch:async(p,b)=>{
  window.entries++;
  if(!window.visit.autorizada_por||window.photos.length!==2)throw Error('Rechazo del servidor');
  window.visit.estado='entrada_registrada';window.visit.entrada_registrada_en=new Date().toISOString();
  throw Error('Respuesta de entrada perdida');
 }};`
};
function bundle(name, parent=path.join(process.cwd(),'entry.js')) {
  const alias = name.startsWith('@/') ? path.join(process.cwd(), 'src', name.slice(2)) : null;
  const candidate = alias || (name.startsWith('.') ? path.resolve(path.dirname(parent), name) : null);
  const local = candidate && ['', '.tsx', '.ts', '.js'].map(ext => candidate + ext).find(file => fs.existsSync(file) && fs.statSync(file).isFile());
  const file = mocks[name] ? name : local || require.resolve(name, {paths:[path.dirname(parent)]});
  if(ids.has(file)) return ids.get(file);
  const id=modules.length; ids.set(file,id); modules.push('');
  let source=mocks[name] || fs.readFileSync(file,'utf8');
  if(/\.tsx?$/.test(file)) source=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2020}}).outputText;
  source=source.replace(/process\.env\.NODE_ENV/g,'"production"').replace(/require\(["']([^"']+)["']\)/g,(_,dep)=>`require(${bundle(dep,file)})`);
  modules[id]=`function(require,module,exports){${source}\n}`;
  return id;
}

(async()=>{
 const react=bundle('react'),dom=bundle('react-dom/client'),component=bundle(path.join(process.cwd(),'src/app/dashboard/guardia/nueva/NuevaVisitaClient.tsx'));
 const script=`const mods=[${modules.join(',')}],cache={};function require(id){if(!cache[id]){const m={exports:{}};cache[id]=m;mods[id](require,m,m.exports)}return cache[id].exports}require(${dom}).createRoot(document.getElementById('root')).render(require(${react}).createElement(require(${component}).default,{initialCondominio:'a',initialDestino:'home'}));`;
 const browser=await chromium.launch({headless:true});
 try{
  const page=await browser.newPage({viewport:{width:390,height:844}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<div id="root"></div>'}));
  await page.goto('http://127.0.0.1:47893/');
  await page.evaluate(()=>{
   window.rules={exigir_autorizacion:true,exigir_proposito:false,exigir_identificacion_sin_preregistro:true,tipos_visita:['eventual','proveedor','frecuente']};
   window.visit=null;window.photos=[];window.creates=[];window.captures=[];window.entries=0;window.createFails=true;window.photoFails=true;
  });
  await page.addScriptTag({content:script});
  await page.getByRole('textbox').first().fill('Persona Sintética');
  await page.getByLabel('Destino *',{exact:true}).selectOption('home');
  await page.getByRole('button',{name:'Guardar visita y capturar identificación',exact:true}).click();
  await page.getByRole('button',{name:'Reintentar registro pendiente',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.entries),0);
  await page.evaluate(()=>window.createFails=false);
  await page.getByRole('button',{name:'Reintentar registro pendiente',exact:true}).click();
  await page.getByRole('heading',{name:'Visita pendiente: Persona Sintética',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.creates[0].registro_id===window.creates[1].registro_id),true);
  assert.deepEqual(await page.evaluate(()=>window.creates[0]),await page.evaluate(()=>window.creates[1]));
  await page.getByRole('heading',{name:'Capturar identificación de Persona Sintética',exact:true}).waitFor();
  const confirm=page.getByRole('button',{name:'Confirmar entrada de Persona Sintética',exact:true});
  assert.equal(await confirm.isDisabled(),true);
  const picture={name:'synthetic.jpg',mimeType:'image/jpeg',buffer:Buffer.from('synthetic image')};
  await page.getByLabel('Archivo del frente',{exact:true}).setInputFiles(picture);
  assert.equal(await confirm.isDisabled(),true);
  await page.getByLabel('Archivo del reverso',{exact:true}).setInputFiles(picture);
  await page.getByRole('button',{name:'Cerrar identificación',exact:true}).click();
  await page.getByRole('button',{name:'Capturar o ver identificación',exact:true}).click();
  await page.getByText('2 de 2 fotos listas',{exact:true}).waitFor();
  await page.getByText('Revisé el nombre y la legibilidad de ambas fotos.',{exact:true}).check();
  await page.getByRole('button',{name:'Guardar identificación',exact:true}).click();
  await page.getByText('No se confirmó el guardado; conserva las capturas y reintenta',{exact:true}).waitFor();
  assert.equal(await confirm.isDisabled(),true);
  await page.evaluate(()=>window.photoFails=false);
  await page.getByRole('button',{name:'Guardar identificación',exact:true}).click();
  await page.getByText('Frente y reverso guardados',{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.captures[0]===window.captures[1]),true);
  assert.equal(await confirm.isDisabled(),true); // Photos are not resident authorization.
  await page.evaluate(()=>{window.visit.autorizada_por='synthetic-resident';window.visit.autorizada_en=new Date().toISOString();});
  await page.getByRole('button',{name:'Comprobar registro',exact:true}).click();
  await confirm.click();
  await page.getByRole('heading',{name:'Entrada registrada',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.entries),1);
  assert.deepEqual(errors,[]);
  console.log('PASS caseta móvil: pendiente con autorización requerida, UUID estable, fotos visibles antes de entrar, cierre sin pérdida, fallo/reintento de fotos, autorización separada y respuesta de entrada perdida sin duplicación');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
