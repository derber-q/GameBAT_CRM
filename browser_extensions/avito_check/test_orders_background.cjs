const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

function runtime(){
  let listener,calls=0,lastData,url='/crm/sales/avito-orders/1/create/';
  const tab={id:1,url:'http://127.0.0.1:8000/crm/sales/avito-extension/'};
  const chrome={runtime:{id:'test-extension',onMessage:{addListener(fn){listener=fn;}}},
    storage:{session:{async get(){return{};},async set(){}}},tabs:{
      async query(){calls++;return[tab];},async get(){return tab;},
      async sendMessage(id,message){if(message.data)lastData=message.data;return {ok:true,orders:{},url};},
      async create(){calls++;return tab;}
    }};
  const context=vm.createContext({chrome,URL,console,setTimeout,crypto:globalThis.crypto});
  for(const file of ['protocol.js','orders-background.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,file),'utf8'),context);
  const sender={id:chrome.runtime.id,frameId:0,tab:{id:2},url:'https://www.avito.ru/orders'};
  const send=(message,from=sender)=>new Promise(resolve=>assert.equal(listener({type:'resource-orders:action',...message},from,resolve),true));
  return {sender,send,get calls(){return calls;},get lastData(){return lastData;},setURL(value){url=value;}};
}

// Страница отдаёт код только при полноценном мобильном окружении, а не UA-заголовке.
function printingRuntime({existing=false,failEmulation=false,kind='128',failCapture=false,invalidClip=false,pendingMobile=false,relativeSource=false}={}){
  let listener,created=0,detached=0,removed=0,fetches=0,printData;
  const commands=[];
  const crm={id:1,url:'http://127.0.0.1:8000/crm/sales/avito-extension/'};
  const mobile={id:3,url:'about:blank'};
  const id='70000000000000001';
  const label={source:'https://avito.ru/web/1/barcode/generate?barcodeType='+kind+'&content=00123456789012',carrier:kind==='128'?'Почта России':'5Post'};
  if(relativeSource)label.source='/web/1/barcode/generate?barcodeType='+kind+'&content=00123456789012';
  let mobileReads=0;
  const chrome={runtime:{id:'test-extension',onMessage:{addListener(fn){listener=fn;}}},
    storage:{session:{async get(){return{};},async set(){}}},
    debugger:{async attach(target){assert.equal(target.tabId,3);},
      async sendCommand(target,method,params){
        assert.equal(target.tabId,3);commands.push({method,params});
        if(failEmulation)throw new Error('Mobile emulation unavailable');
        if(method==='Page.captureScreenshot'){
          if(failCapture)throw new Error('Capture failed');
          assert.equal(params.clip.width,200);assert.equal(params.clip.height,200);
          return {data:'original-rendered-png'};
        }
      },async detach(target){assert.equal(target.tabId,3);detached++;}},
    tabs:{async query(){return existing?[crm,{id:4,url:'https://m.avito.ru/orders/'+id}]:[crm];},
      async create(){created++;return mobile;},async update(tabId,{url}){mobile.url=url;return mobile;},
      async get(tabId){
        if(tabId===1)return crm;
        if(pendingMobile&&mobileReads++===0)return {id:mobile.id,status:'loading',pendingUrl:mobile.url};
        return mobile;
      },async remove(tabId){assert.equal(tabId,3);removed++;},
      async sendMessage(tabId,message){
        if(message.type==='resource-orders:label'){
          const ready=existing || commands.some(c=>c.method==='Emulation.setDeviceMetricsOverride'&&c.params.mobile&&c.params.width<=430) &&
            commands.some(c=>c.method==='Emulation.setUserAgentOverride'&&c.params.userAgentMetadata.mobile) &&
            commands.some(c=>c.method==='Emulation.setTouchEmulationEnabled'&&c.params.enabled);
          return {ok:true,label:ready?label:null};
        }
        if(message.type==='resource-orders:label_capture')return {ok:true,label,clip:{x:0,y:100,width:invalidClip?5000:200,height:200,scale:1}};
        printData=message.data;return {ok:true,job_id:5};
      }}};
  const context=vm.createContext({chrome,URL,console,AbortSignal,crypto:globalThis.crypto,
    fetch(){fetches++;throw new TypeError('Failed to fetch');},setTimeout(fn){queueMicrotask(fn);}});
  for(const file of ['protocol.js','orders-background.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,file),'utf8'),context);
  return {run:()=>new Promise(resolve=>listener({type:'resource-orders:action',action:'print',order:{order_id:id}},
    {id:chrome.runtime.id,frameId:0,tab:{id:2},url:'https://www.avito.ru/orders'},resolve)),
    get state(){return {created,detached,removed,fetches,printData};}};
}

// Только что созданная вкладка ещё не обязана иметь поле url.
function pendingCrmRuntime(){
  let listener,reads=0;
  const url='http://127.0.0.1:8000/crm/sales/avito-extension/';
  const chrome={runtime:{id:'test-extension',onMessage:{addListener(fn){listener=fn;}}},
    storage:{session:{async get(){return{};},async set(){}}},
    tabs:{async query(){return[];},async create(){return{id:1,status:'loading'};},
      async get(){return reads++===0?{id:1,status:'loading',pendingUrl:url}:{id:1,status:'complete',url};},
      async sendMessage(id,message){return message.type==='resource-orders:ping'?{ok:true}:{ok:true,orders:{}};}}};
  const context=vm.createContext({chrome,URL,console,crypto:globalThis.crypto,setTimeout(fn){queueMicrotask(fn);}});
  for(const file of ['protocol.js','orders-background.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,file),'utf8'),context);
  return ()=>new Promise(resolve=>listener({type:'resource-orders:action',action:'lookup',ids:[]},
    {id:chrome.runtime.id,frameId:0,tab:{id:2},url:'https://www.avito.ru/orders'},resolve));
}

function reconnectRuntime({login=false,concurrent=false}={}){
  let listener,live=false,reloads=0,requests=0;
  const tab={id:1,status:'complete',url:'http://127.0.0.1:8000/crm/sales/'+(login?'../accounts/login/':'avito-extension/')};
  if(login)tab.url='http://127.0.0.1:8000/crm/accounts/login/?next=/crm/sales/avito-extension/';
  const chrome={runtime:{id:'test-extension',onMessage:{addListener(fn){listener=fn;}}},
    storage:{session:{async get(){return {'resource-orders:connection':{id:1,origin:'http://127.0.0.1:8000'}};},async set(){}}},
    tabs:{async query(){return[tab];},async get(){return tab;},
      async reload(){reloads++;live=true;},
      async sendMessage(id,message){
        if(!live)throw new Error('Could not establish connection. Receiving end does not exist.');
        if(message.type==='resource-orders:ping')return {ok:true};
        requests++;return {ok:true,orders:{'70000000000000001':{sale_number:'SALE-000398',sale_url:'/crm/sales/398/'}}};
      }}};
  const context=vm.createContext({chrome,URL,console,crypto:globalThis.crypto,setTimeout(fn){queueMicrotask(fn);}});
  for(const file of ['protocol.js','orders-background.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,file),'utf8'),context);
  const run=()=>new Promise(resolve=>listener({type:'resource-orders:action',action:'lookup',ids:['70000000000000001']},
    {id:chrome.runtime.id,frameId:0,tab:{id:2},url:'https://www.avito.ru/orders'},resolve));
  return {run:()=>concurrent?Promise.all([run(),run()]):run(),get state(){return {reloads,requests};}};
}
function compositionRuntime(count,{incomplete=false,redirect=false,lostReceiver=false}={}){
  let listener,reads=0,removed=0,received,opened=0,reloads=0;
  const order_id='70000000000000001';
  const crm={id:1,url:'http://127.0.0.1:8000/crm/sales/avito-extension/'};
  const detail={id:3,url:redirect?'https://example.org/':'https://www.avito.ru/orders/'+order_id};
  const chrome={runtime:{id:'test-extension',onMessage:{addListener(fn){listener=fn;}}},
    storage:{session:{async get(){return{};},async set(){}}},tabs:{
      async query(){return [crm];},async get(id){return id===3?detail:crm;},
      async create({url,active}){if(active){opened++;return{id:4,url};}return detail;},
      async update(id,{url}){assert.equal(id,3);if(!redirect)detail.url=url;return detail;},
      async reload(id){assert.equal(id,3);reloads++;},
      async remove(id){assert.equal(id,3);removed++;},
      async sendMessage(id,message){
        if(id===3){
          assert.equal(message.type,'resource-orders:products');assert.equal(message.expected_count,count);
          if(lostReceiver&&!reloads)throw new Error('Receiving end does not exist');
          if(incomplete||++reads<3)return{ok:false,message:'Прочитаны только три превью'};
          return {ok:true,order_id,expected_count:count,items:Array.from({length:count},(_,n)=>({title:'Game '+n,listing_id:String(10000+n),quantity:1}))};
        }
        if(message.data)received=message.data;
        return {ok:true,url:'/crm/sales/avito-orders/1/create/'};
      }}};
  const context=vm.createContext({chrome,URL,console,crypto:globalThis.crypto,setTimeout(fn){queueMicrotask(fn);}});
  for(const file of ['protocol.js','orders-background.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,file),'utf8'),context);
  return {run:()=>new Promise(resolve=>listener({type:'resource-orders:action',action:'draft',order:{order_id,expected_count:count,titles:Array.from({length:Math.min(count,3)},(_,n)=>'Game '+n)}},
    {id:chrome.runtime.id,frameId:0,tab:{id:2},url:'https://www.avito.ru/orders'},resolve)),
    get state(){return{reads,removed,received,opened,reloads};}};
}
(async()=>{
  for(const count of [1,2,3]){
    const small=compositionRuntime(count);
    assert.equal((await small.run()).ok,true);
    assert.equal(small.state.reads,0,'Малый заказ не открывает дополнительную вкладку');
    assert.equal(small.state.received.order.items.length,count);
    assert.equal(small.state.removed,0);assert.equal(small.state.opened,1);
  }
  for(const count of [5,9]){
    const full=compositionRuntime(count);
    assert.equal((await full.run()).ok,true);
    assert.equal(full.state.received.order.items.length,count);
    assert.equal(full.state.reads,4);assert.equal(full.state.removed,1);assert.equal(full.state.opened,1);
  }
  for(const options of [{incomplete:true},{redirect:true}]){
    const partial=compositionRuntime(9,options);
    assert.equal((await partial.run()).ok,false);
    assert.equal(partial.state.received,undefined);assert.equal(partial.state.opened,0);assert.equal(partial.state.removed,1);
  }
  const reconnect=compositionRuntime(9,{lostReceiver:true});
  assert.equal((await reconnect.run()).ok,true);assert.equal(reconnect.state.reloads,1);
  assert.equal(reconnect.state.received.order.items.length,9);
  const app=runtime();
  for(const sender of [{...app.sender,id:'other'},{...app.sender,frameId:1},{...app.sender,url:'https://evil.example/orders'}])
    assert.equal((await app.send({action:'lookup',ids:[]},sender)).ok,false);
  assert.equal(app.calls,0);
  assert.equal((await app.send({action:'draft',order:{order_id:70000000000000001}})).ok,false);
  assert.equal(app.calls,0);
  assert.equal((await app.send({action:'lookup',ids:['70000000000000001']})).origin,'http://127.0.0.1:8000');
  assert.equal((await app.send({action:'sale_status',order_id:70000000000000001})).ok,false);
  assert.equal((await app.send({action:'sale_status',order_id:'70000000000000001',field:'order',value:'assembled',version:'v1',confirmed:true})).ok,true);
  assert.equal(app.lastData.field,'order');assert.equal(app.lastData.value,'assembled');
  assert.equal((await app.send({action:'cancel_sale',order_id:'70000000000000001',version:'v1',comment:'Test',confirmed:true,sale_id:999})).ok,true);
  assert.equal(app.lastData.comment,'Test');assert.equal(app.lastData.sale_id,undefined);
  app.setURL('https://evil.example/');
  assert.equal((await app.send({action:'draft',order:{order_id:'70000000000000001'}})).ok,false);
  const printing=printingRuntime();assert.equal((await printing.run()).ok,true);
  assert.equal((await pendingCrmRuntime()()).ok,true);
  const pending=printingRuntime({pendingMobile:true,kind:'QR'});
  assert.equal((await pending.run()).ok,true);
  const relative=printingRuntime({existing:true,relativeSource:true,kind:'QR'});
  assert.equal((await relative.run()).ok,true);
  assert.equal(relative.state.printData.symbol.content,'00123456789012');
  assert.equal(printing.state.printData.symbol.content,'00123456789012');
  assert.equal(printing.state.detached,1);assert.equal(printing.state.removed,1);
  const failed=printingRuntime({failEmulation:true});assert.equal((await failed.run()).ok,false);
  assert.equal(failed.state.detached,1);assert.equal(failed.state.removed,1);assert.equal(failed.state.printData,undefined);
  const opened=printingRuntime({existing:true});assert.equal((await opened.run()).ok,true);
  assert.equal(opened.state.created,0);assert.equal(opened.state.detached,0);assert.equal(opened.state.removed,0);
  assert.equal(opened.state.printData.symbol.content,'00123456789012');
  for(const kind of ['QR','QR_CODE','QrCode','qrcode']){
    const local=printingRuntime({existing:true,kind});assert.equal((await local.run()).ok,true);
    assert.equal(local.state.printData.symbol.type,'QR');
    assert.equal(local.state.printData.symbol.content,'00123456789012');
    assert.equal(local.state.fetches,0);assert.equal(local.state.created,0);
  }
  const qr=printingRuntime({existing:true,kind:'QR_IMAGE'});assert.equal((await qr.run()).ok,true);
  assert.equal(qr.state.printData.image,'original-rendered-png');assert.equal(qr.state.printData.order.carrier,'5Post');
  assert.equal(qr.state.fetches,0);assert.equal(qr.state.created,1);assert.equal(qr.state.detached,1);assert.equal(qr.state.removed,1);
  for(const options of [{kind:'QR_IMAGE',failCapture:true},{kind:'QR_IMAGE',invalidClip:true}]){
    const broken=printingRuntime(options);assert.equal((await broken.run()).ok,false);
    assert.equal(broken.state.printData,undefined);assert.equal(broken.state.detached,1);assert.equal(broken.state.removed,1);
  }
  const stale=reconnectRuntime({concurrent:true});
  const restored=await stale.run();assert.equal(restored[0].ok,true);assert.equal(restored[1].ok,true);
  assert.equal(restored[0].orders['70000000000000001'].sale_number,'SALE-000398');
  assert.equal(stale.state.reloads,1);assert.equal(stale.state.requests,2);
  const login=reconnectRuntime({login:true});assert.equal((await login.run()).ok,false);
  assert.equal(login.state.reloads,0);assert.equal(login.state.requests,0);
  console.log('Avito orders: sender/frame/origin guards, string IDs and CRM URL validation OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
