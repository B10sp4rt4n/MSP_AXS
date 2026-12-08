// Actual React component, fake Clerk/API and no network or private data.
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),ts=require('typescript');
const {JSDOM,ResourceLoader}=require('jsdom');
class NoNetwork extends ResourceLoader{fetch(){throw Error('Network forbidden')}}
const dom=new JSDOM('<body></body>',{url:'http://localhost/',resources:new NoNetwork()});
Object.assign(global,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,
  IS_REACT_ACT_ENVIRONMENT:true});
const React=require('react'),{act}=React,{createRoot}=require('react-dom/client');
const filename=path.resolve(__dirname,'../src/components/MuseVinculacion.tsx');
const source=ts.transpileModule(fs.readFileSync(filename,'utf8'),{compilerOptions:{
  module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2022}}).outputText;

test('consent, one-time code, honest activation status and revocation',async t=>{
  const state={current:{estado:'no_vinculado',disponible:true},posts:[]};
  const api={get:async()=>({...state.current}),post:async(p,body)=>{
    state.posts.push({p,body});
    if(p.endsWith('/iniciar')){state.current={estado:'esperando_codigo'};return {publicacion:'preparada'}}
    if(p.endsWith('/confirmar')){state.current={estado:'vinculado',vence_en:'2026-12-10T16:00:00Z',fuente_habilitada:false,publicador_habilitado:false,nombre_visitante_incluido:true};return {}}
    state.current={estado:'no_vinculado',disponible:true};return {};
  }};
  const token=async()=>'synthetic',module={exports:{}};
  const mocked=name=>name==='@clerk/nextjs'?{useAuth:()=>({getToken:token})}:name==='@/lib/api'?{api}:require(name);
  vm.runInThisContext(`(function(require,module,exports){${source}\n})`,{filename})(mocked,module,module.exports);
  const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
  t.after(async()=>{await act(async()=>root.unmount());container.remove()});
  await act(async()=>root.render(React.createElement(module.exports.default,{condominioId:'a'})));
  const button=label=>[...container.querySelectorAll('button')].find(x=>x.textContent===label);
  assert.match(container.textContent,/avisos son genéricos y no incluyen el nombre/);
  assert.match(container.textContent,/Acepto recibir avisos genéricos/);
  assert.equal(button('Conectar con Muse').disabled,true);
  await act(async()=>container.querySelector('input[type=checkbox]').click());
  await act(async()=>button('Conectar con Muse').click());
  assert.match(container.textContent,/Código recibido por WhatsApp/);
  const input=container.querySelector('#muse-codigo');
  await act(async()=>{
    Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype,'value').set.call(input,'ABCDEF1234');
    input.dispatchEvent(new dom.window.Event('input',{bubbles:true}));
  });
  await act(async()=>container.querySelector('form').dispatchEvent(new dom.window.Event('submit',{bubbles:true,cancelable:true})));
  assert.match(container.textContent,/avisos aún no están activados/);
  assert.match(container.textContent,/incluyen el nombre registrado de la visita/);
  assert.match(container.textContent,/permanecen en su historial/);
  assert.deepEqual(state.posts.map(x=>x.body),[{consentimiento:true},{codigo:'ABCDEF1234'}]);
  await act(async()=>button('Cancelar avisos').click());
  assert.match(container.textContent,/La vinculación quedó cancelada/);
});

test('named sharing is disclosed before the resident grants consent',async t=>{
  const api={get:async()=>({estado:'no_vinculado',disponible:true,nombre_visitante_incluido:true})};
  const token=async()=>'synthetic',module={exports:{}};
  const mocked=name=>name==='@clerk/nextjs'?{useAuth:()=>({getToken:token})}:name==='@/lib/api'?{api}:require(name);
  vm.runInThisContext(`(function(require,module,exports){${source}\n})`,{filename})(mocked,module,module.exports);
  const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
  t.after(async()=>{await act(async()=>root.unmount());container.remove()});
  await act(async()=>root.render(React.createElement(module.exports.default,{condominioId:'a'})));
  assert.match(container.textContent,/incluyen el nombre registrado de la visita/);
  assert.match(container.textContent,/compartir con Muse el nombre registrado/);
  assert.match(container.textContent,/permanecen en su historial/);
});
