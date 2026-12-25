import {api} from 'sdk';
import {rpc} from '../lib/coordinator.js';
import {revision} from '../lib/engine.js';
export default async function() {
  const bot=await api.getMe(), server=await rpc({operation:'status'});
  return {bot:bot.username,compatible:server.revision===revision,enabled:server.enabled};
}
