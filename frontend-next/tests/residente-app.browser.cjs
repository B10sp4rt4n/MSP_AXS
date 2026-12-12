// Real mobile components, real service worker; only identity/API boundaries use synthetic data.
const fs=require('node:fs'),path=require('node:path'),http=require('node:http'),ts=require('typescript'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const modules=[],ids=new Map();
const mocks={
 '@clerk/nextjs':`const React=require('react');const getToken=async()=>'synthetic';const subscribe=cb=>{window.addEventListener('account',cb);return()=>window.removeEventListener('account',cb)};exports.useAuth=()=>({getToken,userId:React.useSyncExternalStore(subscribe,()=>window.accountId)});exports.UserButton=()=>null;`,
 'next/navigation':`const React=require('react');const subscribe=cb=>{window.addEventListener('route',cb);return()=>window.removeEventListener('route',cb)};exports.useSearchParams=()=>new URLSearchParams(React.useSyncExternalStore(subscribe,()=>location.search));exports.useRouter=()=>({replace:url=>{history.replaceState({},'',url);window.dispatchEvent(new Event('route'))}});`,
 '@/components/SolicitudesAcceso':`exports.default=()=>null;`,
 '@/components/ReglasAcceso':`exports.AutorizarVisita=()=>null;`,
 '@/lib/api':`exports.api={get:async(p)=>{window.calls.push(p);if(window.apiFailure)throw Error('Consulta de prueba fallida');if(p==='/auth/me')return {...window.profile};if(p==='/condominios/')return [{condominio_id:'pilot',nombre:'Residencial de prueba'}];if(p==='/notificaciones/configuracion')return {enabled:true,public_key:'BAAAAA'};if(p.startsWith('/visitas/movimientos-residente/'))return JSON.parse(JSON.stringify(window.historyVisits||window.visits));if(p.startsWith('/visitas/'))return JSON.parse(JSON.stringify(window.visits));throw Error(p)},post:async(p,b)=>{window.posts.push({p,b});if(p.endsWith('/estado'))return {active:window.pushActive,include_name:window.includeName};if(p.endsWith('/suscripciones')){window.pushActive=true;window.includeName=b.include_name;return {active:true}}if(p.endsWith('/desactivar')){window.pushActive=false;return {active:false}}},patch:async(p)=>{if(window.cancelFailure)throw Error('Cancelación de prueba fallida');window.visits=window.visits.map(v=>p.includes(v.visita_id)?{...v,estado:'cancelada'}:v);return {status:'ok'}}};`,
};
function bundle(name,parent=path.join(process.cwd(),'entry.js')) {
 const candidate=name.startsWith('@/')?path.join(process.cwd(),'src',name.slice(2)):name.startsWith('.')?path.resolve(path.dirname(parent),name):null;
 const local=candidate&&['','.tsx','.ts','.js'].map(ext=>candidate+ext).find(p=>fs.existsSync(p)&&fs.statSync(p).isFile());
 const file=mocks[name]?name:local||require.resolve(name,{paths:[path.dirname(parent)]});
 if(ids.has(file))return ids.get(file);const id=modules.length;ids.set(file,id);modules.push('');
 let source=mocks[name]||fs.readFileSync(file,'utf8');
 if(/\.tsx?$/.test(file))source=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2020}}).outputText;
 source=source.replace(/process\.env\.NODE_ENV/g,'"production"').replace(/require\(["']([^"']+)["']\)/g,(_,dep)=>`require(${bundle(dep,file)})`);
 modules[id]=`function(require,module,exports){${source}\n}`;return id;
}

(async()=>{
 const react=bundle('react'),dom=bundle('react-dom/client'),app=bundle(path.join(process.cwd(),'src/app/dashboard/residente/ResidenteClient.tsx')),runtime=bundle(path.join(process.cwd(),'src/components/PwaRuntime.tsx'));
 const script=`const mods=[${modules.join(',')}],cache={};function require(id){if(!cache[id]){const m={exports:{}};cache[id]=m;mods[id](require,m,m.exports)}return cache[id].exports}const React=require(${react});require(${dom}).createRoot(document.getElementById('root')).render(React.createElement(require(${runtime}).default,null,React.createElement(require(${app}).default)));`;
 const now=new Date();const stamp=new Date(now.getTime()-60000).toISOString();
 const initial=`window.accountId='resident-a';window.profile={rol:'RESIDENTE',nombre:'Ana de prueba',casa_unidad:'Casa de prueba 101',condominio_id:'pilot'};window.calls=[];window.posts=[];window.permissionRequests=0;window.pushActive=false;window.includeName=false;
 window.visits=[{visita_id:'invite',nombre_visitante:'Invitación de prueba',tipo_visita:'visita_personal',estado:'pendiente',created_at:${JSON.stringify(stamp)},qr_token:'synthetic-qr',qr_vigencia:${JSON.stringify(new Date(now.getTime()+3600000).toISOString())}},
 {visita_id:'movement',nombre_visitante:'Visita de prueba',tipo_visita:'visita_personal',estado:'salida_registrada',created_at:${JSON.stringify(stamp)},entrada_registrada_en:${JSON.stringify(stamp)},salida_registrada_en:${JSON.stringify(new Date(now.getTime()-30000).toISOString())}}];
 window.Notification.requestPermission=async()=>{window.permissionRequests++;return 'granted'};
 const sub={endpoint:'https://fcm.googleapis.com/fcm/send/synthetic-browser',toJSON:()=>({endpoint:'https://fcm.googleapis.com/fcm/send/synthetic-browser',keys:{p256dh:'test',auth:'test'}}),unsubscribe:async()=>{window.browserSub=null;return true}};
 Object.defineProperty(ServiceWorkerRegistration.prototype,'pushManager',{get(){return {getSubscription:async()=>window.browserSub||null,subscribe:async()=>{window.browserSub=sub;return sub}}}});`;
 const chunks=path.join(process.cwd(),'.next/static/chunks');
 const css=fs.existsSync(chunks)?fs.readdirSync(chunks).filter(n=>n.endsWith('.css')).map(n=>fs.readFileSync(path.join(chunks,n),'utf8')).join('\n'):'';
 const html=`<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AXS · Prueba con datos sintéticos</title><style>${css}</style></head><body><div id="root"></div><script>${initial}</script><script>${script.replaceAll('</script','<\\/script')}</script></body></html>`;
 const server=http.createServer((req,res)=>{
   const pathname=new URL(req.url,'http://localhost').pathname;
   const asset=path.join(process.cwd(),'public',pathname);
   if((pathname==='/sw.js'||pathname==='/offline.html'||pathname.startsWith('/brand/'))&&fs.existsSync(asset)){
     res.setHeader('Content-Type',pathname.endsWith('.js')?'application/javascript':pathname.endsWith('.html')?'text/html':pathname.endsWith('.png')?'image/png':'image/svg+xml');res.end(fs.readFileSync(asset));
   }else{res.setHeader('Content-Type','text/html');res.end(html)}
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const url=`http://127.0.0.1:${server.address().port}`;
 let browser;
 try{
   browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||undefined});
   const context=await browser.newContext({viewport:{width:390,height:844}}),page=await context.newPage(),errors=[];
   page.on('pageerror',e=>errors.push(e.message));await page.goto(url+'/dashboard/residente');
   await page.getByText('Hola, Ana').waitFor();
   await page.waitForFunction(()=>!!navigator.serviceWorker.controller,{},{timeout:15000});
   assert.equal(await page.evaluate(()=>window.permissionRequests),0);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   fs.mkdirSync(path.join(process.cwd(),'artifacts'),{recursive:true});
   await page.screenshot({path:path.join(process.cwd(),'artifacts/resident-app-mobile.png'),fullPage:true});
   const nav=page.getByRole('navigation',{name:'Navegación del residente'});
   await nav.getByRole('button',{name:'Invitaciones',exact:true}).click();
   await page.getByText('Invitación de prueba',{exact:true}).waitFor();
   await page.getByRole('button',{name:'Cancelar visita',exact:true}).click();
   await page.evaluate(()=>window.cancelFailure=true);await page.getByRole('button',{name:'Sí, cancelar visita'}).click();
   await page.getByRole('alert').filter({hasText:'Cancelación de prueba fallida'}).waitFor();
   await page.evaluate(()=>window.cancelFailure=false);await page.getByRole('button',{name:'Sí, cancelar visita'}).click();
   await page.getByText('No tienes invitaciones vigentes por llegar.').waitFor();
   await nav.getByRole('button',{name:'Movimientos',exact:true}).click();
   assert.equal(await page.getByText('Visita de prueba',{exact:true}).count(),2);
   await page.getByText('Entrada registrada',{exact:true}).waitFor();await page.getByText('Salida registrada',{exact:true}).waitFor();
   await page.evaluate(()=>{window.historyVisits=[{...window.visits.find(v=>v.visita_id==='movement'),visita_id:'guard-only',nombre_visitante:'Movimiento desde caseta'}];document.dispatchEvent(new Event('visibilitychange'));});
   await page.getByText('Movimiento desde caseta',{exact:true}).first().waitFor();
   assert.equal(await page.getByText('Movimiento desde caseta',{exact:true}).count(),2);
   assert.equal(await page.getByText('Visita de prueba',{exact:true}).count(),0);
   await nav.getByRole('button',{name:'Mi vivienda',exact:true}).click();
   await page.getByRole('button',{name:'Activar avisos',exact:true}).click();
   await page.getByText('Avisos activados en este dispositivo.').waitFor();
   assert.equal(await page.evaluate(()=>window.posts.find(r=>r.p.endsWith('/suscripciones')).b.include_name),false);
   await page.getByLabel('Mostrar nombre de la visita en el aviso').check();
   await page.getByRole('button',{name:'Guardar preferencia'}).click();
   assert.equal(await page.evaluate(()=>window.posts.filter(r=>r.p.endsWith('/suscripciones')).at(-1).b.include_name),true);
   await page.getByRole('button',{name:'Desactivar avisos',exact:true}).click();await page.getByText('Avisos desactivados en este dispositivo.').waitFor();
   await page.evaluate(()=>{window.profile={rol:'RESIDENTE',nombre:'Otra persona',casa_unidad:'Otra vivienda',condominio_id:'pilot'};window.visits=[];window.historyVisits=[];window.accountId='resident-b';window.dispatchEvent(new Event('account'));});
   await page.getByText('Otra vivienda',{exact:true}).last().waitFor();
   assert.equal(await page.getByText('Casa de prueba 101',{exact:true}).count(),0);
   const cached=await page.evaluate(async()=>{const c=await caches.open('axs-public-v1');return(await c.keys()).map(r=>new URL(r.url).pathname)});
   assert.deepEqual(cached.sort(),['/brand/axs-icon-192.png','/brand/axs-icon-512.png','/offline.html'].sort());
   await context.setOffline(true);await page.goto(url+'/dashboard/residente');await page.getByRole('heading',{name:'Sin conexión',exact:true}).waitFor();
   assert.equal(await page.getByText('Otra vivienda',{exact:true}).count(),0);
   await context.setOffline(false);await page.getByRole('button',{name:'Volver a intentar'}).click();await page.getByText('Hola, Ana').waitFor();
   assert.deepEqual(errors,[]);await context.close();
   const ios=await browser.newContext({viewport:{width:375,height:812},userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1'});
   const phone=await ios.newPage();await phone.goto(url+'/dashboard/residente?vista=vivienda');
   await phone.getByText('Primero agrega AXS a la pantalla de inicio y ábrela desde su icono.').waitFor();
   assert.equal(await phone.getByRole('button',{name:'Activar avisos',exact:true}).count(),0);await ios.close();
   console.log('PASS mobile navigation, UTC movements, explicit cancellation/retry, consent/name preference, account switch, real SW offline and public-only cache, iPhone installation guidance');
 }finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve))}
})().catch(e=>{console.error(e);process.exitCode=1});
