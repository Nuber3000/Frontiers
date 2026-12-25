import {rules, revision} from './rules.js';
import {Random} from './random.js';
export {revision};

export class RuleError extends Error {}
class Flow { constructor(kind,value) { this.kind=kind;this.value=value; } }
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const truth=x=>x!==null&&x!==undefined&&x!==false&&x!==0&&x!==""&&(!(Array.isArray(x)||typeof x==="object")||x instanceof Random||(x instanceof Set?x.size:Object.keys(x).length)>0);
const equal=(a,b)=>a===b||(a!=null&&b!=null&&typeof a==="object"&&typeof b==="object"&&JSON.stringify(a)===JSON.stringify(b));
const clone=x=>x instanceof Random?x.copy():x instanceof Set?new Set([...x].map(clone)):Array.isArray(x)?x.map(clone):x&&typeof x==="object"?Object.fromEntries(Object.entries(x).map(([k,v])=>[k,clone(v)])):x;
const iterable=x=>x instanceof Set?[...x]:Array.isArray(x)?x:Object.keys(x);
const len=x=>x instanceof Set?x.size:typeof x==="string"||Array.isArray(x)?x.length:Object.keys(x).length;
const remove=(a,x)=>{const i=a.findIndex(v=>equal(v,x));if(i<0)throw Error("Missing item");a.splice(i,1);};
const defaults=(o,d)=>({...d,...o});
const placed=(card,row)=>({card,row,ensoulment_souls:0});
const weather=(owner,key,card=null)=>({owner,key,card});

class Engine {
  constructor(ids) {
    this.ids=ids.slice(); this.steps=0;
    const rows=["melee","ranged","siege"];
    const minmax=(args,kw,max)=>{const a=args.length===1?iterable(args[0]):args;if(!a.length)throw Error("Empty range");return a.reduce((x,y)=>(max?this.call(kw.key||((z)=>z),[y])>this.call(kw.key||((z)=>z),[x]):this.call(kw.key||((z)=>z),[y])<this.call(kw.key||((z)=>z),[x]))?y:x);};
    this.globals={
      CATALOG:rules.cards,LEADERS:rules.leaders,ROWS:rows,SOUL_LIMIT:3,
      WEATHER_ROWS:{frost:["melee"],fog:["ranged"],rain:["siege"],storm:["ranged","siege"]},
      Row:Object.assign(x=>{if(!rows.includes(x))throw Error("Invalid row");return x;},{MELEE:"melee",RANGED:"ranged",SIEGE:"siege"}),
      CardInstance:(id,key)=>({id,key}),PlacedCard:placed,WeatherEffect:weather,
      RuleError:message=>new RuleError(message),StaleState:message=>new RuleError(message),
      ValueError:Error,TypeError:Error,
      uuid:{uuid4:()=>{const id=this.ids.shift();if(!id)throw Error("Card IDs exhausted");return {hex:id};}},
      replace:{$native:(args,kw)=>({...args[0],...kw})},deepcopy:clone,
      card_definition_view:d=>clone(rules.views[d.key]),
      faction_allows_card:(f,d)=>!(rules.factions[f].forbidden_abilities||[]).some(a=>d.abilities.includes(a)),
      len, int:x=>Number(x),bool:truth,str:String,
      list:x=>x==null?[]:iterable(x).slice(),tuple:x=>iterable(x).slice(),set:x=>new Set(x==null?[]:iterable(x)),
      sum:x=>iterable(x).reduce((a,b)=>a+Number(b),0),any:x=>iterable(x).some(truth),all:x=>iterable(x).every(truth),
      min:{$native:(args,kw)=>minmax(args,kw,false)},max:{$native:(args,kw)=>minmax(args,kw,true)},
      range:n=>Array.from({length:n},(_,i)=>i),enumerate:x=>iterable(x).map((v,i)=>[i,v]),
      zip:(...a)=>Array.from({length:Math.min(...a.map(len))},(_,i)=>a.map(x=>x[i])),
      next:(x,d)=>iterable(x).length?iterable(x)[0]:d,
      isinstance:(x,t)=>t===this.globals.list?Array.isArray(x):false,
      type:x=>typeof x==="number"&&Number.isInteger(x)?this.globals.int:typeof x==="boolean"?this.globals.bool:null,
    };
  }
  scope(parent={}) { return Object.create(parent); }
  attr(o,k) {
    if(o==null)throw Error("Attribute of None");
    if(k==="value"&&typeof o==="string")return o;
    if(o instanceof Random) {
      if(["choice","shuffle","sample"].includes(k))return o[k].bind(o);
    }
    if(o.$game && own(rules.methods,k))return {$method:rules.methods[k],self:o};
    if(own(o,k))return o[k];
    if(k==="get")return (key,d=null)=>own(o,key)?o[key]:d;
    if(k==="values")return ()=>Object.values(o);
    if(k==="copy")return ()=>({...o});
    if(k==="startswith")return prefix=>o.startsWith(prefix);
    if(k==="format")return (...args)=>o.replace(/\{(\d+)\}/g,(_,i)=>String(args[i]));
    if(k==="clear")return ()=>{if(o instanceof Set)o.clear();else o.splice(0);};
    if(k==="add")return x=>o.add(x);
    if(k==="append")return x=>o.push(x);
    if(k==="extend")return x=>o.push(...iterable(x));
    if(k==="remove")return x=>remove(o,x);
    if(k==="index")return x=>{const i=o.findIndex(v=>equal(v,x));if(i<0)throw Error("No index");return i;};
    if(k==="pop")return (i=-1)=>o.splice(i<0?o.length+i:i,1)[0];
    throw Error("Unknown attribute "+k);
  }
  call(fn,args,kw={}) {
    if(fn?.$native)return fn.$native(args,kw);
    if(fn?.$method) {
      const n=fn.$method, e=this.scope(fn.env||this.globals), spec=n.args;
      const params=spec.args.map(a=>a.arg);
      const values=params[0]==="self"?[fn.self,...args]:args.slice();
      for(let i=0;i<params.length;i++){
        const key=params[i], offset=i-(params.length-spec.defaults.length);
        e[key]=own(kw,key)?kw[key]:i<values.length?values[i]:offset>=0?this.expr(spec.defaults[offset],e):null;
      }
      if(spec.vararg)e[spec.vararg.arg]=values.slice(params.length);
      for(let i=0;i<spec.kwonlyargs.length;i++){const key=spec.kwonlyargs[i].arg;e[key]=own(kw,key)?kw[key]:this.expr(spec.kw_defaults[i],e);}
      if(n.t==="Lambda")return this.expr(n.body,e);
      try {this.block(n.body,e);} catch(f){if(f instanceof Flow&&f.kind==="return")return f.value;throw f;}
      return null;
    }
    if(typeof fn!=="function")throw Error("Not callable");
    return fn(...args);
  }
  slice(n,e,a) {
    const get=(x,d)=>x==null?d:this.expr(x,e);
    const start=get(n.lower,0),end=get(n.upper,a.length);
    return [start<0?Math.max(0,a.length+start):start,end<0?Math.max(0,a.length+end):end];
  }
  assign(n,value,e) {
    if(n.t==="Name"){e[n.id]=value;return;}
    if(n.t==="Tuple"||n.t==="List"){n.elts.forEach((v,i)=>this.assign(v,value[i],e));return;}
    if(n.t==="Attribute"){this.expr(n.value,e)[n.attr]=value;return;}
    if(n.t==="Subscript"){
      const a=this.expr(n.value,e);
      if(n.slice.t==="Slice"){const [s,t]=this.slice(n.slice,e,a);a.splice(s,Math.max(0,t-s),...value);}
      else {let i=this.expr(n.slice,e);if(Array.isArray(a)&&i<0)i+=a.length;a[i]=value;}
      return;
    }
    throw Error("Unsupported assignment "+n.t);
  }
  comprehension(n,e) {
    const results=[];
    const visit=(index,env)=>{
      if(index===n.generators.length){results.push(this.expr(n.elt,env));return;}
      const g=n.generators[index];
      for(const value of iterable(this.expr(g.iter,env))){const inner=this.scope(env);this.assign(g.target,value,inner);if(g.ifs.every(x=>truth(this.expr(x,inner))))visit(index+1,inner);}
    };
    visit(0,e); return n.t==="SetComp"?new Set(results):results;
  }
  bin(op,a,b) {
    switch(op){case"Add":return Array.isArray(a)?a.concat(b):a+b;case"Sub":return a-b;case"Mult":return a*b;case"FloorDiv":return Math.floor(a/b);case"Mod":return a%b;}
    throw Error("Unsupported operator "+op);
  }
  compare(op,a,b){
    const contains=(a,b)=>b instanceof Set?[...b].some(v=>equal(a,v)):Array.isArray(b)?b.some(v=>equal(a,v)):typeof b==="string"?b.includes(a):own(b,a);
    switch(op){case"Eq":return equal(a,b);case"NotEq":return !equal(a,b);case"Is":return a===b;case"IsNot":return a!==b;case"In":return contains(a,b);case"NotIn":return !contains(a,b);case"Lt":return a<b;case"LtE":return a<=b;case"Gt":return a>b;case"GtE":return a>=b;}
    throw Error("Unsupported comparison "+op);
  }
  expr(n,e) {
    if(n==null)return null;
    if(++this.steps>3_000_000)throw Error("Rule budget exceeded");
    const run=x=>this.expr(x,e);
    switch(n.t){
      case"Constant":return n.value;
      case"Name":if(n.id in e)return e[n.id];throw Error("Unknown rule name "+n.id);
      case"Attribute":return this.attr(run(n.value),n.attr);
      case"List":case"Tuple":return n.elts.flatMap(x=>x.t==="Starred"?iterable(run(x.value)):[run(x)]);
      case"Set":return new Set(n.elts.map(run));
      case"Dict":{const d={};n.keys.forEach((k,i)=>{if(k==null)Object.assign(d,run(n.values[i]));else d[run(k)]=run(n.values[i]);});return d;}
      case"BinOp":return this.bin(n.op.t,run(n.left),run(n.right));
      case"UnaryOp":return n.op.t==="Not"?!truth(run(n.operand)):-run(n.operand);
      case"Compare":{let left=run(n.left);for(let i=0;i<n.ops.length;i++){const right=run(n.comparators[i]);if(!this.compare(n.ops[i].t,left,right))return false;left=right;}return true;}
      case"BoolOp":{let value;for(const x of n.values){value=run(x);if(n.op.t==="And"?!truth(value):truth(value))return value;}return value;}
      case"IfExp":return run(truth(run(n.test))?n.body:n.orelse);
      case"Subscript":{const a=run(n.value);if(n.slice.t==="Slice"){const [s,t]=this.slice(n.slice,e,a);return a.slice(s,t);}let i=run(n.slice);if(Array.isArray(a)&&i<0)i+=a.length;if(!own(a,i))throw Error("Missing key "+i);return a[i];}
      case"ListComp":case"SetComp":case"GeneratorExp":return this.comprehension(n,e);
      case"Lambda":return {$method:n,env:e};
      case"Call":{const args=n.args.flatMap(x=>x.t==="Starred"?iterable(run(x.value)):[run(x)]),kw={};for(const k of n.keywords)kw[k.arg]=run(k.value);return this.call(run(n.func),args,kw);}
      case"JoinedStr":return n.values.map(run).join("");
      case"FormattedValue":return String(run(n.value));
    }
    throw Error("Unsupported expression "+n.t);
  }
  block(nodes,e) {
    for(const n of nodes){
      if(++this.steps>3_000_000)throw Error("Rule budget exceeded");
      const run=x=>this.expr(x,e);
      switch(n.t){
        case"Expr":run(n.value);break;
        case"Assign":{const v=run(n.value);n.targets.forEach(t=>this.assign(t,v,e));break;}
        case"AugAssign":this.assign(n.target,this.bin(n.op.t,run(n.target),run(n.value)),e);break;
        case"Return":throw new Flow("return",run(n.value));
        case"Continue":throw new Flow("continue");
        case"Raise":throw run(n.exc);
        case"If":this.block(truth(run(n.test))?n.body:n.orelse,e);break;
        case"For":for(const v of iterable(run(n.iter))){this.assign(n.target,v,e);try{this.block(n.body,e);}catch(f){if(!(f instanceof Flow&&f.kind==="continue"))throw f;}}break;
        case"While":while(truth(run(n.test))){try{this.block(n.body,e);}catch(f){if(!(f instanceof Flow&&f.kind==="continue"))throw f;}}break;
        case"Try":{
          try{try{this.block(n.body,e);}catch(f){if(f instanceof Flow||!n.handlers.length)throw f;this.block(n.handlers[0].body,e);}}
          finally{this.block(n.finalbody,e);}
          break;
        }
        default:throw Error("Unsupported statement "+n.t);
      }
    }
  }
}

export function play(snapshot,side,action,version,ids) {
  if(![0,1].includes(side)||!Number.isSafeInteger(version)||!snapshot||!Array.isArray(ids))throw Error("Invalid game request");
  const e=new Engine(ids), game=clone(snapshot);
  game.$game=true; game.rng=new Random(game.rng);
  for(const p of game.players)p.leader_horn=new Set(p.leader_horn);
  const result=e.call(e.attr(game,"act"),[side,action,version]);
  result.rng=result.rng.state();
  for(const p of result.players)p.leader_horn=[...p.leader_horn];
  delete result.$game;
  return result;
}
