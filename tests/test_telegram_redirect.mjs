import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {runInNewContext} from 'node:vm';
const source=await readFile(new URL('../src/frontiers/static/telegram.js',import.meta.url),'utf8');

function start({coordinator='https://frontiersgame.top',origin='https://app123.tgcloud.ai',status=401,enabled=true}={}) {
  const destinations=[],bodies=[];
  let redirected;
  const redirect=new Promise(resolve=>{redirected=resolve;});
  const window={FrontiersCoordinatorOrigin:coordinator,Telegram:{WebApp:{
    initData:'signed-launch-fixture',ready(){},expand(){},
    Serverless:{call(name,input,callback){callback(null,{proof:'one-use-proof'});}}
  }}};
  const location={origin,search:'?room=ABC23456',hash:'#tgWebAppData=fixture%26value',
    replace(url){destinations.push(url);redirected(url);}};
  const fetch=async (url,options)=>{
    if(url.endsWith('/api/serverless/config'))return {json:async()=>({enabled})};
    if(url.endsWith('/api/serverless/launch'))return {json:async()=>({challenge:'browser-challenge'})};
    bodies.push(JSON.parse(options.body));
    return {ok:status===200,status,json:async()=>status===200?{name:'Player'}:{detail:'Launch refused'}};
  };
  runInNewContext(source,{window,location,fetch,URL,AbortSignal,setTimeout,clearTimeout});
  return {ready:window.FrontiersTelegram.ready,redirect,destinations,bodies};
}

test('blocked cross-site session retries at the coordinator and preserves the launch',async()=>{
  const flow=start();
  const url=await Promise.race([flow.redirect,flow.ready]);
  assert.equal(url,'https://frontiersgame.top/telegram?room=ABC23456#tgWebAppData=fixture%26value');
  assert.deepEqual(flow.bodies,[{cloud_proof:'one-use-proof'}]);
  assert.equal(flow.destinations.length,1);
});

test('same-origin rejection stays an error and cannot redirect in a loop',async()=>{
  const flow=start({coordinator:'',origin:'https://frontiersgame.top'});
  await assert.rejects(flow.ready,/Launch refused/);
  assert.deepEqual(flow.destinations,[]);
});

test('cloud service errors are reported without changing domains',async()=>{
  const flow=start({status:503});
  await assert.rejects(flow.ready,/Launch refused/);
  assert.deepEqual(flow.destinations,[]);
});

test('successful cloud and legacy launches do not redirect',async()=>{
  for(const enabled of [true,false]){
    const flow=start({status:200,enabled});
    assert.equal((await flow.ready).name,'Player');
    assert.deepEqual(flow.destinations,[]);
    assert.deepEqual(flow.bodies,[enabled?{cloud_proof:'one-use-proof'}:{init_data:'signed-launch-fixture'}]);
  }
});
