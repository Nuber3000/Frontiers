import {api} from 'sdk';
import {appOrigin} from '../lib/connection.js';
export default async function() {
  await api.setChatMenuButton({menu_button:{type:'web_app',text:'Frontiers',web_app:{url:appOrigin+'/telegram'}}});
  return {configured:true,url:appOrigin+'/telegram'};
}
