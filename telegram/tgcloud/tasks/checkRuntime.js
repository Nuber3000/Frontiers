import {api} from 'sdk';
export default async function() { const bot=await api.getMe(); return {bot:bot.username, wasm:typeof WebAssembly, crypto:typeof crypto, clone:typeof structuredClone, bigint:typeof BigInt}; }
