const fs=require('fs'),path=require('path'),ts=require('typescript'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const modules=[],ids=new Map();
const mocks={
 '@clerk/nextjs':`const getToken=async()=>'synthetic';exports.useAuth=()=>({getToken});`,
 '@/components/IdentificacionVisita':`exports.default=()=>null;`,
 '@/lib/api':`exports.api={get:async p=>{window.calls.push(p);
 if(p.startsWith('/solicitudes-acceso/'))return [];
 if(p==='/condominios/')return [{condominio_id:'a',nombre:'Caseta A'},{condominio_id:'b',nombre:'Caseta B'}];
 if(p.endsWith('/casas'))return {casas:[{casa_id:'home24',numero:'24',tipo:'casa',residentes:[{nombre:'Laura Gómez'}]}, {casa_id:'home25',numero:'25',tipo:'casa',residentes:[{nombre:'Laura González'}]}, {casa_id:'home30',numero:'30',tipo:'casa',residentes:[{nombre:'Pedro Hogar'}]}]};
 if(p.includes('reglas-acceso'))return {exigir_autorizacion:true,exigir_proposito:true,tipos_visita:['eventual'],foto_salida:window.photoMode};
 if(p.includes('/condominio/'))return window.rows;
 if(p.startsWith('/qr/validar/')){window.qrWrites++;const v=window.rows.find(x=>p.includes('/'+x.visita_id+'/'));v.estado='entrada_registrada';v.entrada_registrada_en=new Date().toISOString();return {status:'aprobado'};}
 if(window.readFails)throw Error('Failed to fetch');
 const id=p.split('/')[2].split('?')[0];const v=window.rows.find(x=>x.visita_id===id);if(!v)throw Error('Visita no encontrada');return {...v};
 },upload:async(p,body)=>{window.photoWrites++;window.order.push('photo');window.photoFiles.push({type:body.get('foto').type,size:body.get('foto').size,name:body.get('foto').name});window.captures.push(body.get("captura_id"));if(window.photoFails)throw Error("Synthetic storage failure");return {};},patch:async p=>{window.writes++;window.order.push('exit');const id=p.split('/')[2];const v=window.rows.find(x=>x.visita_id===id);v.estado='salida_registrada';v.salida_registrada_en=new Date().toISOString();if(window.uncertain)window.readFails=true;throw Error('Failed to fetch');}};`,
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
 const react=bundle('react'),dom=bundle('react-dom/client'),component=bundle(path.join(process.cwd(),'src/app/dashboard/guardia/GuardiaClient.tsx'));
 const script=`const mods=[${modules.join(',')}],cache={};function require(id){if(!cache[id]){const m={exports:{}};cache[id]=m;mods[id](require,m,m.exports)}return cache[id].exports}require(${dom}).createRoot(document.getElementById('root')).render(require(${react}).createElement(require(${component}).default));`;
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||undefined,args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream']});
 try{
  const page=await browser.newPage({viewport:{width:390,height:844}});
  const errors=[];let fileChoosers=0;
  page.on('pageerror',e=>errors.push(e.message));
  page.on('filechooser',()=>fileChoosers++);
  await page.addInitScript(()=>{
   window.cameraStreams=[];
   const original=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
   navigator.mediaDevices.getUserMedia=async constraints=>{
    if(window.denyCamera)throw new DOMException('Synthetic permission denial','NotAllowedError');
    const stream=await original(constraints);window.cameraStreams.push(stream);return stream;
   };
  });
  await page.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<div id="root"></div>'}));
  async function open(uncertain=false){
   await page.goto('http://127.0.0.1:47893/');
   await page.evaluate(uncertain=>{
    window.photoMode="bajo_demanda";window.photoWrites=0;window.photoFiles=[];window.order=[];window.captures=[];window.photoFails=false;window.calls=[];window.writes=0;window.qrWrites=0;window.readFails=false;window.uncertain=uncertain;
    const now=Date.now();const base={condominio_id:'a',nombre_visitante:'María Pérez',tipo_visita:'eventual',proposito:'Entrega',autorizada_por:'resident',autorizada_en:new Date(now-3600000).toISOString(),vigencia:new Date(now-86400000).toISOString(),qr_vigencia:new Date(now-80000000).toISOString(),estado:'entrada_registrada',entrada_registrada_en:new Date(now-86400000).toISOString(),salida_registrada_en:null,qr_token:'expired'};
    window.rows=[{...base,visita_id:'one',casa_unidad:'24',placa:'ABC123'},{...base,visita_id:'two',casa_unidad:'25'}, {...base,visita_id:'closed',casa_unidad:'26',estado:'salida_registrada',salida_registrada_en:new Date(now-3600000).toISOString()}, {...base,visita_id:'qr',nombre_visitante:'Pedro QR',casa_unidad:'30',estado:'pendiente',entrada_registrada_en:null,vigencia:new Date(now).toISOString(),qr_vigencia:new Date(now+3600000).toISOString(),qr_token:'valid'}];
   },uncertain);
   await page.addScriptTag({content:script});
   await page.getByRole('button',{name:'Entrada',exact:true}).waitFor();
   assert.equal(await page.getByLabel('Nombre del residente, casa o lugar').count(),0);
   await page.getByRole('button',{name:'Entrada',exact:true}).click();
   await page.getByRole('heading',{name:'¿A quién visita o a qué casa va?',exact:true}).waitFor();
   await page.getByRole('button',{name:'Entrada',exact:true}).click();
   assert.equal(await page.getByLabel('Nombre del residente, casa o lugar').count(),0);
   await page.getByRole('button',{name:'Entrada',exact:true}).click();
  }
  await open();
  assert.equal(await page.getByText('María Pérez',{exact:true}).count(),0);
  await page.getByRole('button',{name:'Salida',exact:true}).click();
  await page.getByLabel('Nombre del residente, casa o lugar').fill('Laura');
  await page.getByRole('button',{name:/Elegir Casa 24: Laura Gómez/}).click();
  await page.getByRole('heading',{name:'¿Cómo se llama el visitante?',exact:true}).waitFor();
  await page.getByLabel('Nombre del visitante o placa').fill('maria');
  await page.getByRole('button',{name:'Buscar visita',exact:true}).click();
  await page.getByRole('button',{name:/María Pérez · 24/}).waitFor();
  assert.equal(await page.getByRole('button',{name:/María Pérez · 25/}).count(),0);
  assert.equal(await page.evaluate(()=>window.writes),0);
  await page.getByRole('button',{name:/María Pérez · 24/}).click();
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).waitFor();
  assert.equal(await page.getByText('Hora programada:',{exact:true}).count(),0);
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).click();
  await page.getByRole('heading',{name:'Salida registrada',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.writes),1);
  // A lost response plus unavailable read locks retry until read-back succeeds.
  await open(true);
  await page.getByRole('button',{name:'Salida',exact:true}).click();
  await page.getByLabel('Nombre del residente, casa o lugar').fill('Laura');
  await page.getByRole('button',{name:/Elegir Casa 24: Laura Gómez/}).click();
  await page.getByRole('heading',{name:'¿Cómo se llama el visitante?',exact:true}).waitFor();
  await page.getByLabel('Nombre del visitante o placa').fill('ABC123');
  await page.getByRole('button',{name:'Buscar visita',exact:true}).click();
  await page.getByRole('button',{name:/María Pérez · 24/}).click();
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).click();
  await page.getByRole('button',{name:'Comprobar registro',exact:true}).waitFor();
  assert.equal(await page.getByLabel('Estás operando en').isDisabled(),true);
  assert.equal(await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).count(),0);
  await page.evaluate(()=>{window.readFails=false;});
  await page.getByRole('button',{name:'Comprobar registro',exact:true}).click();
  await page.getByRole('heading',{name:'Salida registrada',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.writes),1);
  // Scanning only identifies: mutation happens after explicit identity confirmation.
  await open();
  await page.getByLabel('Nombre del residente, casa o lugar').fill('24');
  await page.getByRole('button',{name:/Elegir Casa 24: Laura Gómez/}).click();
  await page.getByText('Usar lector QR o pegar código',{exact:true}).click();
  await page.getByLabel('Código AXS').fill('AXS|qr|valid');
  await page.getByRole('button',{name:'Revisar QR',exact:true}).click();
  await page.getByText('Esta visita corresponde a otro destino. Confirma la casa con el visitante y vuelve a elegirla.').waitFor();
  assert.equal(await page.evaluate(()=>window.qrWrites),0);
  await page.getByRole('button',{name:'Cambiar casa o persona visitada',exact:true}).click();
  await page.getByLabel('Nombre del residente, casa o lugar').fill('30');
  await page.getByRole('button',{name:/Elegir Casa 30: Pedro Hogar/}).click();
  await page.getByText('Usar lector QR o pegar código',{exact:true}).click();
  await page.getByLabel('Código AXS').fill('AXS|qr|valid');
  await page.getByRole('button',{name:'Revisar QR',exact:true}).click();
  await page.getByRole('heading',{name:'Pedro QR',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.qrWrites),0);
  await page.getByRole('button',{name:'Confirmar entrada de Pedro QR',exact:true}).click();
  await page.getByRole('heading',{name:'Entrada registrada',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.qrWrites),1);
  // Photo policy controls visibility; failed photo never repeats the exit.
  async function selectExit(mode) {
    await open();
    await page.evaluate(mode=>{window.photoMode=mode;},mode);
    await page.getByRole('button',{name:'Salida',exact:true}).click();
    await page.getByLabel('Nombre del residente, casa o lugar').fill('Laura');
    await page.getByRole('button',{name:/Elegir Casa 24: Laura Gómez/}).click();
    await page.getByLabel('Nombre del visitante o placa').fill('ABC123');
    await page.getByRole('button',{name:'Buscar visita',exact:true}).click();
    await page.getByRole('button',{name:/María Pérez · 24/}).click();
    await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).waitFor();
  }
  await selectExit('deshabilitada');
  assert.equal(await page.getByRole('button',{name:'Agregar foto',exact:true}).count(),0);
  assert.equal(await page.locator('input[type=file]').count(),0);
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).click();
  await page.getByRole('heading',{name:'Salida registrada',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.photoWrites),0);
  await selectExit('siempre_visible');
  await page.getByRole('button',{name:'Tomar foto de salida',exact:true}).waitFor();
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).click();
  await page.getByRole('heading',{name:'Salida registrada',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.photoWrites),0);
  await selectExit('bajo_demanda');
  assert.equal(await page.locator('input[type=file]').count(),0);
  await page.getByRole('button',{name:'Agregar foto',exact:true}).click();
  await page.getByLabel('Archivo de evidencia de salida').setInputFiles({name:'synthetic.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS1cAAAAASUVORK5CYII=','base64')});
  await page.evaluate(()=>{window.photoFails=true;});
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).click();
  await page.getByRole('heading',{name:'Salida registrada',exact:true}).waitFor();
  await page.getByRole('button',{name:'Reintentar foto',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.writes),1);
  await page.evaluate(()=>{window.photoFails=false;});
  await page.getByRole('button',{name:'Reintentar foto',exact:true}).click();
  await page.getByText('Foto de salida guardada.',{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.writes),1);
  assert.equal(await page.evaluate(()=>window.photoWrites),2);
  assert.equal(await page.evaluate(()=>new Set(window.captures).size),1);
  // Desktop exit evidence opens a live camera, with no file picker or writes.
  await page.setViewportSize({width:1366,height:768});
  await selectExit('siempre_visible');fileChoosers=0;
  await page.getByRole('button',{name:'Tomar foto de salida',exact:true}).click();
  await page.getByRole('dialog',{name:'Cámara · Salida',exact:true}).waitFor();
  await page.getByText('La foto quedará en la vista previa. Se enviará al confirmar la salida.',{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.getByRole('button',{name:'Capturar salida',exact:true}).click();
  const preview=page.getByAltText('Foto seleccionada como evidencia de salida',{exact:true});
  await preview.waitFor();
  await page.waitForFunction(()=>window.cameraStreams.every(s=>s.getTracks().every(t=>t.readyState==='ended')));
  assert.equal(fileChoosers,0);
  assert.equal(await page.evaluate(()=>window.writes),0);
  assert.equal(await page.evaluate(()=>window.photoWrites),0);
  const firstPreview=await preview.getAttribute('src');
  await page.getByRole('button',{name:'Repetir foto de salida',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.keyboard.press('Escape');
  await page.getByRole('dialog').waitFor({state:'detached'});
  await page.waitForFunction(()=>window.cameraStreams.every(s=>s.getTracks().every(t=>t.readyState==='ended')));
  assert.equal(await preview.getAttribute('src'),firstPreview,'cancelled retake preserves the photo');
  await page.getByRole('button',{name:'Confirmar salida de María Pérez',exact:true}).click();
  await page.getByText('Foto de salida guardada.',{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.writes),1);
  assert.equal(await page.evaluate(()=>window.photoWrites),1);
  assert.deepEqual(await page.evaluate(()=>window.order),['exit','photo']);
  const captured=await page.evaluate(()=>window.photoFiles[0]);
  assert.equal(captured.type,'image/jpeg');assert.equal(captured.name,'evidencia-salida.jpg');assert.ok(captured.size>100);
  // Permission failure stays explicit; only the separate file action opens files.
  await selectExit('siempre_visible');fileChoosers=0;
  await page.evaluate(()=>window.denyCamera=true);
  await page.getByRole('button',{name:'Tomar foto de salida',exact:true}).click();
  await page.getByText('Permite el uso de la cámara para AXS en tu navegador y vuelve a intentar.',{exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'Capturar salida',exact:true}).isDisabled(),true);
  assert.equal(fileChoosers,0);
  await page.getByRole('button',{name:'Cerrar cámara',exact:true}).click();
  const choose=page.waitForEvent('filechooser');
  await page.getByRole('button',{name:'Elegir archivo de salida',exact:true}).click();
  const chooser=await choose;
  await chooser.setFiles({name:'synthetic.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS1cAAAAASUVORK5CYII=','base64')});
  await page.getByAltText('Foto seleccionada como evidencia de salida',{exact:true}).waitFor();
  assert.equal(fileChoosers,1);assert.equal(await page.evaluate(()=>window.writes),0);assert.equal(await page.evaluate(()=>window.photoWrites),0);
  await page.setViewportSize({width:390,height:844});
  // Cancelled records remain readable in history with their actual state.
  await open();
  await page.evaluate(()=>window.rows.push({...window.rows[0],visita_id:'cancelled',nombre_visitante:'Andres Fernandez',estado:'cancelada',entrada_registrada_en:null,salida_registrada_en:null,qr_token:null}));
  await page.getByLabel('Nombre del residente, casa o lugar').fill('24');
  await page.getByRole('button',{name:/Elegir Casa 24: Laura Gómez/}).click();
  await page.getByLabel('Nombre del visitante o placa').fill('andres');
  await page.getByRole('button',{name:'Buscar visita',exact:true}).click();
  assert.equal(await page.getByRole('button',{name:/Andres Fernandez · 24/}).count(),0);
  await page.getByLabel('No lo encuentro: revisar otros registros de esta casa').check();
  const cancelled=page.getByRole('button',{name:/Andres Fernandez · 24/});
  await cancelled.waitFor();
  assert.ok((await cancelled.textContent()).includes('Visita cancelada'));
  assert.ok(!(await cancelled.textContent()).includes('Visita pendiente de entrada'));
  await cancelled.click();
  await page.getByText('Esta visita está cancelada o finalizada. Solicita una nueva autorización.',{exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'Confirmar entrada de Andres Fernandez',exact:true}).count(),0);
  assert.equal(await page.evaluate(()=>window.writes),0);
  assert.deepEqual(errors,[]);
  console.log('PASS: desktop exit camera, JPEG preview, permission failure, separate file picker, capture before exit and upload after confirmation; guided recovery, homonyms, plate, expired open visit, confirmed QR, uncertain response reconciliation without duplicate writes; exit photo modes, optionality and photo-only retry.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
