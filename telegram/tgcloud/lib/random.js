// Consume CPython random.Random state so a failover keeps the same deck order.
export class Random {
  constructor(state) { this.version=state[0]; this.mt=state[1].slice(0,624); this.index=state[1][624]; this.gauss=state[2]; }
  state() { return [this.version,[...this.mt,this.index],this.gauss]; }
  copy() { return new Random(this.state()); }
  uint() {
    if(this.index>=624) {
      for(let i=0;i<624;i++) {
        const y=((this.mt[i]&0x80000000)|(this.mt[(i+1)%624]&0x7fffffff))>>>0;
        this.mt[i]=(this.mt[(i+397)%624]^(y>>>1)^((y&1)?0x9908b0df:0))>>>0;
      }
      this.index=0;
    }
    let y=this.mt[this.index++];
    y^=y>>>11; y^=(y<<7)&0x9d2c5680; y^=(y<<15)&0xefc60000; y^=y>>>18;
    return y>>>0;
  }
  below(n) {
    if(!Number.isSafeInteger(n)||n<1) throw Error("Invalid random range");
    const bits=Math.floor(Math.log2(n))+1;
    let x; do { x=this.uint()>>>(32-bits); } while(x>=n);
    return x;
  }
  choice(items) { return items[this.below(items.length)]; }
  shuffle(items) { for(let i=items.length-1;i>0;i--) { const j=this.below(i+1); [items[i],items[j]]=[items[j],items[i]]; } }
  sample(items,k) {
    const n=items.length, result=[];
    let setsize=21;
    if(k>5) setsize+=4**Math.ceil(Math.log(k*3)/Math.log(4));
    if(n<=setsize) {
      const pool=items.slice();
      for(let i=0;i<k;i++) { const j=this.below(n-i); result.push(pool[j]); pool[j]=pool[n-i-1]; }
    } else {
      const selected=new Set();
      for(let i=0;i<k;i++) { let j; do { j=this.below(n); } while(selected.has(j)); selected.add(j); result.push(items[j]); }
    }
    return result;
  }
}
