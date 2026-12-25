import {fetch,EndpointError} from 'sdk';
import {origin,key} from './connection.js';

export function user(ctx) {
  const u=ctx?.initData?.user;
  if(!u||!Number.isSafeInteger(u.id)||u.id<=0||u.id>=2**53)throw new EndpointError("Откройте игру через бота Telegram.");
  return u;
}

export async function rpc(body) {
  const response=await fetch(origin+'/api/serverless/rpc',{
    method:'POST',headers:{Authorization:'Bearer '+key},body:fetch.body.json(body),
  });
  const result=await response.json();
  if(!response.ok)throw new EndpointError(typeof result.detail==='string'?result.detail:"Сервис игры недоступен.");
  return result;
}
