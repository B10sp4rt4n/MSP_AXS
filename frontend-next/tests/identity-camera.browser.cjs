const fs=require('fs'),path=require('path'),ts=require('typescript'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const modules=[],ids=new Map();
const mocks={
 '@clerk/nextjs':`const getToken=async()=>'synthetic';exports.useAuth=()=>({getToken});`,
 '@/lib/api':`exports.ApiError=class ApiError extends Error{};exports.api={download:async p=>window.savedPhotos[p.includes('/front?')?'frente':'reverso'],get:async()=>({evidencias:window.savedRows||[]}),upload:async(p,body)=>{window.savedPhotos={frente:body.get('frente'),reverso:body.get('reverso')};window.uploads.push({frente:{type:body.get('frente').type,size:body.get('frente').size},reverso:{type:body.get('reverso').type,size:body.get('reverso').size}});return {evidencias:window.savedRows=[{evidencia_id:'front',lado:'ine_frente',nombre:'Visita sintética',created_at:new Date().toISOString()},{evidencia_id:'back',lado:'ine_reverso',nombre:'Visita sintética',created_at:new Date().toISOString()}]}}};`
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
 const react=bundle('react'),dom=bundle('react-dom/client'),component=bundle(path.join(process.cwd(),'src/components/IdentificacionVisita.tsx'));
 const script=`const mods=[${modules.join(',')}],cache={};function require(id){if(!cache[id]){const m={exports:{}};cache[id]=m;mods[id](require,m,m.exports)}return cache[id].exports}window.root=require(${dom}).createRoot(document.getElementById('root'));window.root.render(require(${react}).createElement(require(${component}).default,{visitaId:'synthetic',condominioId:'synthetic-tenant',nombreInvitado:'Visita sintética'}));`;
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||undefined,args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream']});
 try {
  const page=await browser.newPage({viewport:{width:1366,height:768}});
  const errors=[];let fileChoosers=0;
  page.on('pageerror',e=>errors.push(e.message));
  page.on('filechooser',()=>fileChoosers++);
  await page.route('http://127.0.0.1:47894/**',r=>r.fulfill({contentType:'text/html',body:'<div id="root"></div>'}));
  await page.addInitScript(()=>{
   window.streams=[];window.requests=[];window.uploads=[];
   const getUserMedia=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
   navigator.mediaDevices.getUserMedia=async constraints=>{
    window.requests.push(constraints);
    if(window.denyCamera)throw new DOMException('Synthetic permission denial','NotAllowedError');
    const stream=await getUserMedia(constraints);window.streams.push(stream);
    if(window.delayCamera)await new Promise(resolve=>window.resolveCamera=resolve);
    return stream;
   };
  });
  async function open(){
   await page.goto('http://127.0.0.1:47894/');await page.addScriptTag({content:script});
   await page.getByRole('button',{name:'Capturar o ver identificación',exact:true}).click();
   await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).waitFor();
  }
  async function allStopped(){await page.waitForFunction(()=>window.streams.every(s=>s.getTracks().every(t=>t.readyState==='ended')));}
  await open();
  assert.equal(await page.evaluate(()=>window.requests.length),0,'camera must wait for a user action');
  await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).click();
  await page.getByRole('dialog',{name:'Cámara · Frente',exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.getByRole('button',{name:'Capturar frente',exact:true}).click();
  await page.getByAltText('Vista previa del frente',{exact:true}).waitFor();
  await allStopped();
  assert.equal(fileChoosers,0,'desktop camera must never open a file chooser');
  assert.equal(await page.evaluate(()=>window.uploads.length),0,'capture must not upload automatically');
  assert.equal(await page.evaluate(()=>window.requests[0].audio),false);
  await page.getByRole('button',{name:'Tomar foto del reverso',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.getByRole('button',{name:'Capturar reverso',exact:true}).click();
  await page.getByAltText('Vista previa del reverso',{exact:true}).waitFor();
  await allStopped();
  await page.getByRole('checkbox').check();
  await page.getByRole('button',{name:'Guardar identificación',exact:true}).click();
  await page.getByText('Frente y reverso guardados',{exact:true}).waitFor();
  await page.getByAltText('Frente guardado',{exact:true}).waitFor();
  await page.getByAltText('Reverso guardado',{exact:true}).waitFor();
  const uploads=await page.evaluate(()=>window.uploads);
  assert.equal(uploads.length,1);for(const side of ['frente','reverso']){assert.equal(uploads[0][side].type,'image/jpeg');assert.ok(uploads[0][side].size>100);}
  console.log('PASS desktop: live camera, front/back JPEG, no file chooser, explicit save, tracks stopped');

  await open();
  await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.getByRole('button',{name:'Cerrar cámara',exact:true}).click();await allStopped();
  assert.equal(await page.getByAltText('Vista previa del frente',{exact:true}).count(),0);
  await page.getByRole('button',{name:'Tomar foto del reverso',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.keyboard.press('Escape');await allStopped();
  await page.getByRole('dialog').waitFor({state:'detached'});
  console.log('PASS cancel and Escape: no captured photo, camera released');

  await open();await page.evaluate(()=>window.denyCamera=true);
  await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).click();
  await page.getByText('Permite el uso de la cámara para AXS en tu navegador y vuelve a intentar.',{exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'Capturar frente',exact:true}).isDisabled(),true);
  assert.equal(fileChoosers,0,'denied camera must not silently open files');
  await page.evaluate(()=>window.denyCamera=false);
  await page.getByRole('button',{name:'Reintentar cámara',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.getByRole('button',{name:'Cerrar cámara',exact:true}).click();await allStopped();
  const choose=page.waitForEvent('filechooser');
  await page.getByRole('button',{name:'Elegir archivo del frente',exact:true}).click();
  const chooser=await choose;
  await chooser.setFiles({name:'synthetic.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aEJ8AAAAASUVORK5CYII=','base64')});
  await page.getByAltText('Vista previa del frente',{exact:true}).waitFor();
  console.log('PASS permissions: actionable denial, retry, separate file selection');

  await open();await page.evaluate(()=>window.delayCamera=true);
  await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).click();
  await page.waitForFunction(()=>typeof window.resolveCamera==='function');
  await page.getByRole('button',{name:'Cerrar cámara',exact:true}).click();
  await page.evaluate(()=>window.resolveCamera());await allStopped();
  assert.equal(await page.getByRole('dialog').count(),0);
  console.log('PASS delayed permission: camera stopped after dialog closes');

  await open();
  await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.evaluate(()=>window.root.unmount());await allStopped();
  assert.deepEqual(errors,[]);
  console.log('PASS navigation: all tracks released on unmount; no browser exceptions');
  await page.setViewportSize({width:390,height:844});await open();
  await page.getByRole('button',{name:'Tomar foto del frente',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('video')?.videoWidth>0);
  await page.getByRole('button',{name:'Capturar frente',exact:true}).click();
  await page.getByAltText('Vista previa del frente',{exact:true}).waitFor();await allStopped();
  assert.deepEqual(errors,[]);
  console.log('PASS mobile viewport: capture and preview remain usable');
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
