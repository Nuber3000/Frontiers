import {play} from '../telegram/tgcloud/lib/engine.js';
import readline from 'node:readline';
for await (const line of readline.createInterface({input:process.stdin})) {
  try {
    const {game,side,action,version,ids} = JSON.parse(line);
    console.log(JSON.stringify({game:play(game,side,action,version,ids)}));
  } catch(e) { console.log(JSON.stringify({error:e.message,stack:e.stack})); }
}
