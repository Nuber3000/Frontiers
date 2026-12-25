import {EndpointError} from 'sdk';
import {rpc,user} from '../lib/coordinator.js';
import {play,revision,RuleError} from '../lib/engine.js';
export default async function(input,ctx) {
  const u=user(ctx), code=input?.code;
  if(!/^[A-Z2-9]{8}$/.test(code)||!input.action||typeof input.action!=='object')throw new EndpointError("Проверьте команду.");
  const packet=await rpc({operation:'export',user_id:u.id,code,revision,action:input.action});
  let game;
  try { game=play(packet.game,packet.side,packet.action,packet.version,packet.ids); }
  catch(e) { if(e instanceof RuleError)throw new EndpointError(e.message);throw e; }
  return rpc({operation:'commit',user_id:u.id,code,revision,receipt:packet.receipt,game});
}
