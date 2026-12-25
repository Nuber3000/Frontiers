import {api} from 'sdk';
import {rpc} from '../lib/coordinator.js';
import {appOrigin} from '../lib/connection.js';
export default async function(message) {
  const u=message.from;
  if(message.chat?.type!=='private'||!u||u.is_bot||message.chat.id!==u.id||typeof message.text!=='string')return;
  if(!/^\/(?:start(?:@frontiers_game)?(?: [a-zA-Z0-9_-]{1,64})?|play)$/.test(message.text.trim()))return;
  const {reply}=await rpc({operation:'bot',user_id:u.id,name:(u.language_code||'').slice(0,32),text:message.text.trim()});
  if(reply) {
    if(reply.reply_markup)reply.reply_markup.inline_keyboard[0][0].web_app.url=appOrigin+'/telegram';
    await api.sendMessage(reply);
  }
}
