import {play} from '../lib/engine.js';
import {fixture} from '../lib/smokeFixture.js';
const stable=x=>x&&typeof x==='object'?(Array.isArray(x)?x.map(stable):Object.fromEntries(Object.keys(x).sort().map(k=>[k,stable(x[k])]))):x;
export default function() {
  let game=fixture.game, count=0;
  const start=Date.now();
  for(const step of fixture.steps) {
    game=play(game,step.side,step.action,game.version,step.ids);
    if(JSON.stringify(stable(game))!==JSON.stringify(stable(step.expected)))throw Error('Rules mismatch at step '+count);
    count++;
  }
  return {passed:count,milliseconds:Date.now()-start};
}
