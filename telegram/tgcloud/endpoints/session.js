import {rpc,user} from '../lib/coordinator.js';
export default async function(input,ctx) {
  const u=user(ctx);
  return rpc({operation:'session',user_id:u.id,
    name:[u.first_name,u.last_name].filter(Boolean).join(' ').replace(/[\u0000-\u001f]/g,'').slice(0,32)||'Игрок',
    challenge:input?.challenge||''});
}
