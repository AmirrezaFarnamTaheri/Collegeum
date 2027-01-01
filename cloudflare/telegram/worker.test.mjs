import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import test from 'node:test';
import worker, { TelegramBot, sameSecret } from './worker.mjs';

if (!globalThis.crypto) globalThis.crypto = webcrypto;

class Storage {
  values = new Map();
  tail = Promise.resolve();
  alarmAt = null;
  async getAlarm() { return this.alarmAt; }
  async setAlarm(at) { this.alarmAt = at; }
  async get(key) { return structuredClone(this.values.get(key)); }
  async put(key, value) { this.values.set(key, structuredClone(value)); }
  async delete(key) {
    for (const k of Array.isArray(key) ? key : [key]) this.values.delete(k);
  }
  async list({prefix} = {}) {
    return new Map([...this.values].filter(([k]) => !prefix || k.startsWith(prefix)));
  }
  async transaction(fn) {
    const result = this.tail.catch(() => {}).then(async () => {
      const saved = structuredClone(this.values);
      try { return await fn(this); } catch (error) { this.values = saved; throw error; }
    });
    this.tail = result;
    return result;
  }
}
const env = {OWNER_IDS: '42', TELEGRAM_BOT_TOKEN: 'test', WEBHOOK_SECRET: 'webhook', SYNC_TOKEN: 'sync',
  PUBLIC_AI_ENABLED: 'true'};
const record = {url_hash: 'a'.repeat(64), title: 'Predoc in Economics', institution: 'Example University',
  apply_url: 'https://example.org/job', country: 'United Kingdom', first_seen_at: new Date().toISOString()};
const post = (path, payload) => new Request(`https://example.workers.dev${path}`, {
  method: 'POST', body: JSON.stringify(payload), headers: {'Content-Type': 'application/json'},
});
function bot() {
  const instance = new TelegramBot({storage: new Storage()}, env);
  instance.calls = [];
  instance.api = async (method, payload) => { instance.calls.push({method, payload}); return {message_id: 900}; };
  return instance;
}
const snapshot = {listings: [record], marks: {}, generated_at: new Date().toISOString()};

test('only active subscribers take slots and the next backup compacts deletions', async () => {
  const instance = bot();
  const seed = {...snapshot, subscriber_protocol:1, subscribers:{}};
  await instance.fetch(post('/sync',seed));
  const storage = instance.ctx.storage;
  const message = {chat:{id:2000,type:'private'},from:{id:2000},message_id:1};
  const tap = (id,data) => instance.fetch(post('/webhook',{update_id:id,
    callback_query:{id:String(id),from:message.from,message,data}}));
  await tap(11,'fav:delete:yes');
  assert.equal(await storage.get('subscriber:2000'),undefined);
  for (let id=1; id<=1000; id++) await storage.put('subscriber:'+id,null);
  await tap(12,'sub:t:predoc');
  assert.ok((await storage.get('subscriber:2000')).topics.predoc);
  const restarted = new TelegramBot({storage},env);
  const result = await (await restarted.fetch(post('/sync',seed))).json();
  assert.deepEqual(Object.keys(result.subscribers),['2000']);
  assert.equal((await storage.list({prefix:'subscriber:'})).size,1);
});

test('403 blocks survive sync retries until explicit resume of the same block', async () => {
  const instance = bot();
  const seed = {...snapshot, subscriber_protocol:1, subscribers:{}};
  const sync = async payload => (await instance.fetch(post('/sync',payload))).json();
  await sync(seed);
  const message = {chat:{id:999,type:'private'},from:{id:999},message_id:1};
  await instance.fetch(post('/webhook',{update_id:11,callback_query:{id:'11',from:message.from,
    message,data:'sub:t:predoc'}}));
  const payload = {...seed,subscribers:(await sync(seed)).subscribers,delivery_blocks:{999:'a'.repeat(32)}};
  assert.equal((await sync(payload)).subscribers[999].paused,true);
  assert.deepEqual((await sync(payload)).delivery_resumed,{});
  await instance.fetch(post('/webhook',{update_id:12,message:{...message,text:'/resume'}}));
  assert.deepEqual((await sync(payload)).delivery_resumed,payload.delivery_blocks);
  assert.equal((await sync({...payload,delivery_blocks:{999:'b'.repeat(32)}})).subscribers[999].paused,true);
});

test('retrying a prepared search restores pagination by sent message ID', async () => {
  const instance = bot();
  await instance.fetch(post('/sync',snapshot));
  instance.api = async () => {throw Object.assign(new Error('limited'),{retryable:true,retryAfter:1});};
  await instance.fetch(post('/webhook',{update_id:99,message:{chat:{id:42},text:'/search economics'}}));
  const storage = instance.ctx.storage;
  const saved = await storage.get('update:99');
  assert.equal(saved.stage,'prepared');
  await storage.put('update:99',{...saved,retry_at:0});
  instance.api = async () => ({message_id:21});
  await instance.alarm();
  assert.equal((await storage.get('search:42:21')).query,'economics');
  assert.equal((await storage.get('update:99')).stage,'done');
});

test('forget fences both queued and in-flight context writes', async () => {
  const instance = bot();
  instance.env = {...env,OPENROUTER_API_KEY:'offline-key'};
  await instance.fetch(post('/sync',snapshot));
  const send = (id,text) => instance.fetch(post('/webhook',{update_id:id,message:{chat:{id:42},text}}));
  let release, entered, calls=0;
  const gate = new Promise(resolve => {release=resolve;});
  const started = new Promise(resolve => {entered=resolve;});
  const original = globalThis.fetch;
  globalThis.fetch = async () => {
    calls++;
    entered();
    await gate;
    return Response.json({choices:[{message:{tool_calls:[{
      function:{name:'query_database',arguments:'{"action":"count"}'}
    }]}}]});
  };
  try {
    await send(10,'/ask Count roles');
    const slow = instance.alarm();
    await started;
    await send(11,'/ask Count open roles');
    await send(12,'/forget');
    release();
    await slow;
    await instance.alarm();
    assert.equal(await instance.ctx.storage.get('query:42'),undefined);
    assert.equal(calls,1);
    await send(13,'/ask Count roles');
    await instance.alarm();
    assert.ok(await instance.ctx.storage.get('query:42'));
  } finally {release();globalThis.fetch=original;}
});

test('subscriber preferences respond immediately and stale sync cannot undo unsubscribe', async () => {
  const instance = bot();
  const seed = {...snapshot, subscriber_protocol: 1, subscribers: {}};
  await instance.fetch(post('/sync', seed));
  const message = {chat: {id: 999, type: 'private'}, from: {id: 999}, text: '/start'};
  await instance.fetch(post('/webhook', {update_id: 9000, message}));
  assert.match(instance.calls.at(-1).payload.text, /Choose/);
  const tap = (id, data) => ({update_id: id, callback_query: {id: String(id),
    from: {id: 999}, message: {...message, message_id: 900}, data}});
  const choice = tap(9001, 'sub:t:predoc');
  await instance.fetch(post('/webhook', choice));
  await instance.fetch(post('/webhook', choice));
  let synced = await (await instance.fetch(post('/sync', seed))).json();
  assert.ok(synced.subscribers['999'].topics.predoc);
  const earlier = structuredClone(synced.subscribers);
  await instance.fetch(post('/webhook', tap(9002, 'sub:stop:yes')));
  synced = await (await instance.fetch(post('/sync', {...seed, subscribers: earlier}))).json();
  assert.equal(synced.subscribers['999'], null);
  assert.equal(instance.calls.filter(c => c.method === 'editMessageText').length, 2);
});

test('subscriber callbacks cannot change another private chat or owner marks', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', {...snapshot, subscriber_protocol: 1, subscribers: {}}));
  for (const [index, data] of ['sub:t:predoc', 'fb|v|' + 'a'.repeat(16)].entries()) {
    await instance.fetch(post('/webhook', {update_id: 9100 + index,
      callback_query: {id: String(index), from: {id: 999},
        message: {chat: {id: 42, type: 'private'}, message_id: 1}, data}}));
  }
  assert.equal(instance.calls.length, 0);
  assert.equal((await instance.dataset()).marks.size, 0);
});

test('invalid AI questions consume neither public nor user quota', async () => {
  const instance = bot();
  for (const [index, text] of ['/ask', '/ask ' + 'x'.repeat(1001), 'x'.repeat(1001),
    ' '.repeat(1001) + 'x'].entries()) {
    const response = await instance.fetch(post('/webhook', {update_id: 100 + index,
      message: {chat: {id: 999, type: 'private'}, from: {id: 999}, text}}));
    assert.equal(response.status, 200);
  }
  assert.equal(instance.calls.length, 4);
  assert.equal(await instance.ctx.storage.get('rate:999'), undefined);
  assert.equal(await instance.ctx.storage.get('rate:public'), undefined);
});

test('authentication fails before durable state is allocated', async () => {
  let touched = false;
  const bindings = {...env, BOT: {get() { touched = true; }, idFromName() { touched = true; }}};
  const response = await worker.fetch(post('/webhook', {}), bindings);
  assert.equal(response.status, 401);
  assert.equal(touched, false);
  assert.equal(await sameSecret('x', 'x'), true);
  assert.equal(await sameSecret('x', 'y'), false);
  assert.equal(await sameSecret('', ''), false);
});

test('sync rejects malformed snapshots without erasing previous listings', async () => {
  const instance = bot();
  assert.equal((await instance.fetch(post('/sync', snapshot))).status, 200);
  assert.equal((await instance.fetch(post('/sync', {...snapshot, listings: [{...record, apply_url: 'javascript:alert(1)'}]}))).status, 400);
  assert.equal((await instance.dataset()).rows.length, 1);
});

test('stranger cannot query, mark or trigger outbound Telegram traffic', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', snapshot));
  await instance.fetch(post('/webhook', {update_id: 1, message: {chat: {id: 999}, text: '/positions'}}));
  await instance.fetch(post('/webhook', {update_id: 2, callback_query: {id: 'cb', from: {id: 999},
    message: {chat: {id: 42}, message_id: 1}, data: `fb|v|${record.url_hash.slice(0,16)}`}}));
  assert.equal(instance.calls.length, 0);
});

test('webhook replies immediately once and replay does not toggle feedback', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', snapshot));
  const update = {update_id: 1, message: {chat: {id: 42}, text: '/positions'}};
  await instance.fetch(post('/webhook', update));
  await instance.fetch(post('/webhook', update));
  assert.equal(instance.calls.filter(c => c.method === 'sendMessage').length, 1);
  const mark = {update_id: 2, callback_query: {id: 'cb', from: {id: 42},
    message: {chat: {id: 42}, message_id: 900}, data: `fb|v|${record.url_hash.slice(0,16)}`}};
  await instance.fetch(post('/webhook', mark));
  await instance.fetch(post('/webhook', mark));
  assert.equal((await instance.dataset()).marks.get(record.url_hash), 'valid');
  const undo = {...mark, update_id: 3, callback_query: {...mark.callback_query, id: 'cb2'}};
  await instance.fetch(post('/webhook', undo));
  const result = await (await instance.fetch(post('/sync', {...snapshot,
    marks: {[record.url_hash]: {status: 'valid', at: '2026-01-01T00:00:00Z'}}}))).json();
  assert.equal(result.marks[record.url_hash].status, null);
});

test('unknown delivery is not submitted again when Telegram repeats its webhook', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', snapshot));
  let attempts = 0;
  instance.api = async () => { attempts++; throw new Error('unknown response'); };
  const update = {update_id: 4, message: {chat: {id: 42}, text: '/menu'}};
  await instance.fetch(post('/webhook', update));
  await instance.fetch(post('/webhook', update));
  assert.equal(attempts, 1);
  assert.equal((await instance.ctx.storage.get('update:4')).stage, 'uncertain');
});

test('search pagination retains the same query; listing text is escaped', async () => {
  const instance = bot();
  await instance.ctx.storage.put('subscriber:42', {topics: {predoc: new Date().toISOString()}, scopes: {}});
  const records = Array.from({length: 6}, (_, i) => ({...record, kind: 'predoc', url_hash: String(i).repeat(64), title: '<b>Economics & data</b>'}));
  await instance.fetch(post('/sync', {...snapshot, listings: records}));
  await instance.fetch(post('/webhook', {update_id: 5, message: {chat: {id: 42}, text: '/search economics'}}));
  assert.match(instance.calls[0].payload.text, /&lt;b&gt;Economics &amp; data&lt;\/b&gt;/);
  await instance.fetch(post('/webhook', {update_id: 6, callback_query: {id: 'next', from: {id: 42},
    message: {chat: {id: 42}, message_id: 900}, data: 'view|search|1'}}));
  const content = instance.calls.at(-1).payload;
  assert.match(content.text, /Page 2 of 2/);
  assert.match(content.text, /Search my academic matches: economics/);
});

test('stale sync cannot replace a newer snapshot', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', {...snapshot, generated_at:'2026-10-12T10:00:00Z'}));
  const result = await instance.fetch(post('/sync', {...snapshot, listings:[],
    generated_at:'2026-10-12T09:00:00Z'}));
  assert.equal(result.status,409);
  assert.equal((await instance.dataset()).rows.length,1);
});

test('slow public AI never blocks owner browsing, including the same owner chat', async () => {
  const instance = bot();
  instance.env = {...env,OPENROUTER_API_KEY:'offline-key'};
  await instance.fetch(post('/sync',snapshot));
  let release;
  const gate = new Promise(resolve => {release=resolve;});
  let entered;
  const started = new Promise(resolve => {entered=resolve;});
  const original = globalThis.fetch;
  globalThis.fetch = async () => {entered(); await gate; return Response.json({choices:[{message:{tool_calls:[{
    function:{name:'query_database',arguments:'{"action":"count"}'}
  }]}}]});};
  try {
    const accepted = await instance.fetch(post('/webhook',{update_id:10,
      message:{chat:{id:42},text:'/ask Count open roles'}}));
    assert.equal(accepted.status, 200);
    const slow = instance.alarm();
    await started;
    const menu = await instance.fetch(post('/webhook',{update_id:11,message:{chat:{id:42},text:'/menu'}}));
    assert.equal(menu.status,200);
    assert.match(instance.calls.find(c => c.method==='sendMessage').payload.text,/Collegeum/);
    release(); await slow;
  } finally {release();globalThis.fetch=original;}
});

test('concurrent public quota reservations never exceed the shared limit', async () => {
  const {reservePublic} = await import('./assistant.mjs');
  const instance=bot();instance.env.PUBLIC_HOURLY_CAP='4';
  const outcomes=await Promise.all(Array.from({length:12},(_,i)=>reservePublic(instance,i+100,false)));
  assert.equal(outcomes.filter(v=>v===null).length,4);
  assert.equal((await instance.ctx.storage.get('rate:public')).length,4);
});

test('explicit long Telegram throttling retries a prepared AI reply without repeating AI or quota', async () => {
  const instance=bot();instance.env={...env,OPENROUTER_API_KEY:'offline-key'};
  instance.api=TelegramBot.prototype.api.bind(instance);
  await instance.fetch(post('/sync',snapshot));
  let provider=0,telegram=0,throttled=true;
  const original=globalThis.fetch;
  globalThis.fetch=async url=>{
    if(String(url).includes('openrouter.ai')){
      provider++;
      return Response.json({choices:[{message:{tool_calls:[{function:{name:'query_database',arguments:'{"action":"count"}'}}]}}]});
    }
    telegram++;
    return throttled?Response.json({ok:false,parameters:{retry_after:60}},{status:429})
      :Response.json({ok:true,result:{message_id:901}});
  };
  const update={update_id:22,message:{chat:{id:123,type:'private'},from:{id:123},text:'/ask Count roles'}};
  try{
    assert.equal((await instance.fetch(post('/webhook',update))).status,200);
    assert.equal((await instance.ctx.storage.get('update:22')).stage,'queued');
    await instance.alarm();
    const prepared=await instance.ctx.storage.get('update:22');
    assert.equal(prepared.stage,'prepared');
    assert.equal((await instance.fetch(post('/webhook',update))).status,200);
    assert.equal(telegram,1);
    await instance.ctx.storage.put('update:22',{...prepared,retry_at:0});
    throttled=false;
    await instance.alarm();
    assert.equal((await instance.ctx.storage.get('update:22')).stage,'done');
    assert.equal(provider,1);assert.equal(telegram,2);
    assert.equal((await instance.ctx.storage.get('rate:public')).length,1);
  }finally{globalThis.fetch=original;}
});


test('plain-text ask with no question never reaches the provider or spends quota', async () => {
  const instance = bot();
  instance.env = {...env, OPENROUTER_API_KEY: 'offline-key'};
  let providerCalls = 0;
  const original = globalThis.fetch;
  globalThis.fetch = async () => {
    providerCalls++;
    return Response.json({choices: [{message: {tool_calls: [{
      function: {name: 'query_database', arguments: '{"action":"count"}'},
    }]}}]});
  };
  try {
    const response = await instance.fetch(post('/webhook', {update_id: 240,
      message: {chat: {id: 999, type: 'private'}, from: {id: 999}, text: 'ask'}}));
    assert.equal(response.status, 200);
    assert.equal(providerCalls, 0);
    assert.equal(await instance.ctx.storage.get('rate:public'), undefined);
    assert.match(instance.calls[0].payload.text, /Try \/ask/);
  } finally {globalThis.fetch = original;}
});

test('a replaced snapshot with the same timestamp invalidates the browsing cache', async () => {
  const instance = bot();
  const at = '2026-10-13T12:00:00Z';
  assert.equal((await instance.fetch(post('/sync', {...snapshot, generated_at: at}))).status, 200);
  assert.equal((await instance.dataset()).rows[0].title, record.title);
  const fresh = {...record, title: 'Newly updated vacancy'};
  assert.equal((await instance.fetch(post('/sync', {...snapshot, generated_at: at, listings: [fresh]}))).status, 200);
  assert.equal((await instance.dataset()).rows[0].title, fresh.title);
});

test('disabled public AI does not spend quota or call the provider', async () => {
  const instance = bot();
  instance.env = {...env, OPENROUTER_API_KEY: 'offline-key', PUBLIC_AI_ENABLED: 'false'};
  let providerCalls = 0;
  const original = globalThis.fetch;
  globalThis.fetch = async () => {providerCalls++; throw new Error('unwanted provider call');};
  try {
    const result = await instance.fetch(post('/webhook', {update_id: 241,
      message: {chat: {id: 999, type: 'private'}, from: {id: 999}, text: '/ask Open roles'}}));
    assert.equal(result.status, 200);
    assert.equal(providerCalls, 0);
    assert.equal(await instance.ctx.storage.get('rate:public'), undefined);
    assert.match(instance.calls[0].payload.text, /available to the configured owners/);
  } finally {globalThis.fetch = original;}
});

test('an in-flight replay cannot acknowledge uncommitted Telegram delivery', async () => {
  const instance = bot();
  let start;
  const entered = new Promise(resolve => {start = resolve;});
  let finish;
  const held = new Promise(resolve => {finish = resolve;});
  instance.api = async () => {
    start();
    await held;
    throw Object.assign(new Error('Telegram rate limited'), {retryable: true, retryAfter: 60});
  };
  const update = {update_id: 242, message: {chat: {id: 42}, text: '/menu'}};
  const first = instance.fetch(post('/webhook', update));
  await entered;
  try {
    const repeat = await instance.fetch(post('/webhook', update));
    assert.equal(repeat.status, 503, 'A replay must not acknowledge an uncompleted delivery');
  } finally {finish();}
  await first;
});


test('crashed processing checkpoint is reclaimed after its lease expires', async () => {
  const instance = bot();
  const key = 'update:250';
  await instance.ctx.storage.put(key, {stage: 'processing', at: Date.now() - 91000,
    quota_reserved: true});
  const result = await instance.fetch(post('/webhook', {update_id: 250,
    message: {chat: {id: 42}, text: '/menu'}}));
  assert.equal(result.status, 200);
  assert.equal(instance.calls.length, 1);
  assert.equal((await instance.ctx.storage.get(key)).stage, 'done');
});

test('ambiguous in-flight sends return 503 until a safe replay lease expires', async () => {
  const instance = bot();
  const key = 'update:251';
  const payload = {chat_id: 42, text: 'Prepared menu'};
  await instance.ctx.storage.put(key, {stage: 'sending', at: Date.now(), method: 'sendMessage', payload});
  const update = {update_id: 251, message: {chat: {id: 42}, text: '/menu'}};
  const busy = await instance.fetch(post('/webhook', update));
  assert.equal(busy.status, 503);
  assert.equal(instance.calls.length, 0);
  await instance.ctx.storage.put(key, {stage: 'sending', at: Date.now() - 91000,
    method: 'sendMessage', payload});
  const recovered = await instance.fetch(post('/webhook', update));
  assert.equal(recovered.status, 200);
  assert.deepEqual(instance.calls[0].payload, payload);
  assert.equal((await instance.ctx.storage.get(key)).stage, 'done');
});

test('ambiguous Telegram API errors are never falsely acknowledged as delivered', async () => {
  const instance = bot();
  instance.api = async () => {throw new Error('unconfirmed delivery');};
  const key = 'update:252';
  const update = {update_id: 252, message: {chat: {id: 42}, text: '/menu'}};
  const first = await instance.fetch(post('/webhook', update));
  assert.equal(first.status, 503);
  const checkpoint = await instance.ctx.storage.get(key);
  assert.equal(checkpoint.stage, 'uncertain');
  assert.equal(checkpoint.method, 'sendMessage');
  assert.equal(checkpoint.payload.chat_id, 42);
  await instance.ctx.storage.put(key, {...checkpoint, at: Date.now() - 91000});
  instance.api = async (method, payload) => {instance.calls.push({method, payload}); return {message_id: 1};};
  const recovered = await instance.fetch(post('/webhook', update));
  assert.equal(recovered.status, 200);
  assert.equal(instance.calls.length, 1);
});

test('global AI disable gate applies to owners without invoking the provider', async () => {
  const instance = bot();
  instance.env = {...env, AI_ENABLED: 'false', OPENROUTER_API_KEY: 'offline-key'};
  const original = globalThis.fetch;
  globalThis.fetch = async () => {throw new Error('provider must not be invoked');};
  try {
    const response = await instance.fetch(post('/webhook', {update_id: 253,
      message: {chat: {id: 42}, text: '/ask Count roles'}}));
    assert.equal(response.status, 200);
    assert.match(instance.calls[0].payload.text, /currently disabled/);
    assert.equal(await instance.ctx.storage.get('rate:public'), undefined);
  } finally {globalThis.fetch = original;}
});


test('a durable alarm completes delivery after webhooks stop retrying', async () => {
  const instance = bot();
  const update = {update_id: 260, message: {chat: {id: 42}, text: '/menu'}};
  instance.api = async () => {
    throw Object.assign(new Error('rate limited'), {retryable: true, retryAfter: 3});
  };
  assert.equal((await instance.fetch(post('/webhook', update))).status, 503);
  const key = 'update:260';
  const checkpoint = await instance.ctx.storage.get(key);
  assert.equal(checkpoint.stage, 'prepared');
  assert.deepEqual(checkpoint.update, update);
  assert.ok(await instance.ctx.storage.getAlarm());
  await instance.ctx.storage.put(key, {...checkpoint, retry_at: Date.now() - 1});
  instance.api = async (method, payload) => {
    instance.calls.push({method, payload});
    return {message_id: 900};
  };
  await instance.alarm();
  assert.equal(instance.calls.length, 1);
  assert.equal((await instance.ctx.storage.get(key)).stage, 'done');
});

test('the recovery alarm also resumes crashed processing without a Telegram replay', async () => {
  const instance = bot();
  const update = {update_id: 261, message: {chat: {id: 42}, text: '/menu'}};
  await instance.ctx.storage.put('update:261', {stage: 'processing',
    at: Date.now() - 91000, update});
  await instance.alarm();
  assert.equal(instance.calls.length, 1);
  assert.equal((await instance.ctx.storage.get('update:261')).stage, 'done');
});


test('slow AI is durably queued and acknowledged before any provider call', async () => {
  const instance = bot();
  instance.env = {...env, OPENROUTER_API_KEY: 'offline-key'};
  let provider = 0;
  const original = globalThis.fetch;
  globalThis.fetch = async () => {
    provider++;
    return Response.json({choices: [{message: {tool_calls: [{
      function: {name: 'query_database', arguments: '{"action":"count"}'},
    }]}}]});
  };
  try {
    const update = {update_id: 270, message: {chat: {id: 999, type: 'private'},
      from: {id: 999}, text: '/ask Count open roles'}};
    const accepted = await instance.fetch(post('/webhook', update));
    assert.equal(accepted.status, 200);
    assert.equal(provider, 0, 'Webhook acknowledgement must not await OpenRouter');
    const pending = await instance.ctx.storage.get('update:270');
    assert.equal(pending.stage, 'queued');
    assert.deepEqual(pending.update, update);
    assert.equal((await instance.ctx.storage.get('rate:public')).length, 1);
    await instance.alarm();
    assert.equal(provider, 1);
    assert.equal(instance.calls.length, 1);
    assert.equal((await instance.ctx.storage.get('update:270')).stage, 'done');
  } finally {globalThis.fetch = original;}
});

test('replayed queued update does not reserve quota twice or enqueue twice', async () => {
  const instance = bot();
  instance.env = {...env, OPENROUTER_API_KEY: 'offline-key'};
  const update = {update_id: 271, message: {chat: {id: 123, type: 'private'},
    from: {id: 123}, text: '/ask Count roles'}};
  assert.equal((await instance.fetch(post('/webhook', update))).status, 200);
  assert.equal((await instance.fetch(post('/webhook', update))).status, 200);
  assert.equal((await instance.ctx.storage.get('rate:public')).length, 1);
  assert.equal((await instance.ctx.storage.get('update:271')).stage, 'queued');
});


test('omitted public-AI feature flag fails closed before quota or OpenRouter', async () => {
  const instance = bot();
  instance.env = {...env, PUBLIC_AI_ENABLED: undefined, OPENROUTER_API_KEY: 'offline-key'};
  const original = globalThis.fetch;
  let providerCalls = 0;
  globalThis.fetch = async () => {providerCalls++; throw new Error('unwanted network call');};
  try {
    const result = await instance.fetch(post('/webhook', {update_id: 272,
      message: {chat: {id: 222, type: 'private'}, from: {id: 222},
        text: '/ask Count research vacancies'}}));
    assert.equal(result.status, 200);
    assert.equal(providerCalls, 0);
    assert.equal(await instance.ctx.storage.get('rate:public'), undefined);
    assert.match(instance.calls[0].payload.text, /configured owners/);
  } finally {globalThis.fetch = original;}
});

test('permanent Telegram rejection is terminal and not retried by webhook or alarm', async () => {
  const instance = bot();
  let attempts = 0;
  instance.api = async () => {
    attempts++;
    throw Object.assign(new Error('invalid markup'), {permanent: true, status: 400});
  };
  const update = {update_id: 8181, message: {
    chat: {id:42,type:'private'}, from:{id:42}, text:'/menu', message_id:14,
  }};
  const first = await instance.fetch(post('/webhook',update));
  assert.equal(first.status,200);
  const state = await instance.ctx.storage.get('update:8181');
  assert.equal(state.stage,'rejected');
  assert.equal(state.status,400);
  assert.equal(state.payload,undefined,'terminal checkpoint must not retain private message text');
  assert.equal((await instance.fetch(post('/webhook',update))).status,200);
  await instance.alarm();
  assert.equal(attempts,1);
});

test('explicit Telegram 400 errors are classified as permanent', async () => {
  const instance = bot();
  const fetchBefore = globalThis.fetch;
  globalThis.fetch = async () => Response.json(
    {ok:false,description:'Bad Request: cannot parse entities'},{status:400});
  try {
    await assert.rejects(
      () => TelegramBot.prototype.api.call(instance,'sendMessage',{chat_id:42,text:'<b>bad'}),
      error => error.permanent === true && error.status === 400,
    );
  } finally {
    globalThis.fetch=fetchBefore;
  }
});

test('token and method errors retain recoverable delivery checkpoints', async () => {
  const original = globalThis.fetch;
  try {
    for (const status of [401, 404]) {
      const instance = bot();
      instance.api = TelegramBot.prototype.api.bind(instance);
      let attempts = 0;
      globalThis.fetch = async () => {
        attempts++;
        return attempts === 1
          ? Response.json({ok:false,description:'Not ready'},{status})
          : Response.json({ok:true,result:{message_id:901}});
      };
      const update = {update_id:status,message:{chat:{id:42},text:'/menu'}};
      assert.equal((await instance.fetch(post('/webhook',update))).status,503);
      const key = `update:${status}`;
      const checkpoint = await instance.ctx.storage.get(key);
      assert.notEqual(checkpoint.stage,'rejected');
      await instance.ctx.storage.put(key,{...checkpoint,at:Date.now()-91000});
      assert.equal((await instance.fetch(post('/webhook',update))).status,200);
      assert.equal((await instance.ctx.storage.get(key)).stage,'done');
      assert.equal(attempts,2);
    }
  } finally {globalThis.fetch = original;}
});

test('owner home groups subscriptions, matches and a separate tracking section', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', snapshot));
  await instance.fetch(post('/webhook', {update_id: 8282,
    message: {chat: {id: 42, type: 'private'}, from: {id: 42}, text: '/menu'}}));
  const home = instance.calls.find(call => call.method === 'sendMessage').payload;
  assert.equal(home.reply_markup.inline_keyboard.length, 4);
  const actions = home.reply_markup.inline_keyboard.flat().map(button => button.callback_data);
  assert.ok(actions.includes('view|valid|0') && actions.includes('view|applied|0'));
  assert.ok(actions.includes('sub:p:latest'));
  assert.ok(actions.includes('sub:p:more'));
  assert.ok(!actions.includes('view|hidden|0'));
  assert.ok(actions.includes('sub:p:subscriptions'));

  await instance.fetch(post('/webhook', {update_id: 8283,
    callback_query: {id: 'show-more', from: {id: 42},
      message: {chat: {id: 42, type: 'private'}, message_id: 900},
      data: 'view|tracking|0'}}));
  const advanced = instance.calls.find(call => call.method === 'editMessageText')?.payload;
  assert.ok(advanced);
  assert.match(advanced.text, /Saved & applications/);
  const menuActions = advanced.reply_markup.inline_keyboard.flat().map(button => button.callback_data);
  assert.ok(menuActions.includes('view|valid|0'));
  assert.ok(menuActions.includes('view|applied|0'));
  assert.ok(menuActions.includes('view|menu|0'));
});

test('positions, jobs and list show the same unified My matches as /matches', async () => {
  const instance = bot();
  const now = new Date().toISOString();
  const member = {topics: {predoc: now, data_analyst: now}, scopes: {remote: now},
    paused: false, language: 'en', delivery_mode: 'instant', daily_limit: 6,
    quiet_hours: false, timezone: 'UTC'};
  await instance.fetch(post('/sync', {...snapshot, listings: [{...record, kind: 'predoc'}],
    subscriber_protocol: 1, subscribers: {}}));
  await instance.ctx.storage.put('career_listings', [{
    category: 'data_analyst', scope: 'remote', title: 'Remote research analyst',
    url: 'https://example.org/career', employer: 'Research Lab',
    first_seen_at: now, availability: 'unknown',
  }]);
  for (const id of [42, 999]) {
    await instance.ctx.storage.put(`subscriber:${id}`, member);
    await instance.ctx.storage.put(`match_window:${id}`, 60);
    await instance.ctx.storage.put(`page_size:${id}`, 6);
  }
  const messages = [];
  for (const [i, command] of ['/positions', '/jobs', '/list', '/matches'].entries()) {
    const result = await instance.fetch(post('/webhook', {update_id: 9500 + i,
      message: {chat: {id: 42, type: 'private'}, from: {id: 42}, text: command}}));
    assert.equal(result.status, 200);
    const sent = instance.calls.filter(call => call.method === 'sendMessage').at(-1)?.payload;
    assert.ok(sent, command);
    messages.push(sent);
    assert.match(sent.text, /My matches/i);
    assert.match(sent.text, /Predoc in Economics/);
    assert.match(sent.text, /Remote research analyst/);
    assert.match(sent.text, /last 60 days/);
    assert.match(sent.text, /not a verified open or funded vacancy/);
    assert.doesNotMatch(sent.text, /My academic matches/);
    assert.ok(sent.reply_markup.inline_keyboard.flat().some(b =>
      b.callback_data === 'sub:p:latest:60:0'));
    assert.ok(sent.reply_markup.inline_keyboard.flat().some(b => b.text === 'Page size: 6'));
  }
  for (const sent of messages.slice(1)) {
    assert.equal(sent.text, messages[0].text);
    assert.deepEqual(sent.reply_markup, messages[0].reply_markup);
  }
  // Non-owner private subscriptions also reuse My matches, never an owner-only tracker.
  const publicResult = await instance.fetch(post('/webhook', {update_id: 9504,
    message: {chat: {id: 999, type: 'private'}, from: {id: 999}, text: '/positions'}}));
  assert.equal(publicResult.status, 200);
  const publicView = instance.calls.filter(c => c.method === 'sendMessage').at(-1)?.payload;
  assert.match(publicView.text, /My matches/);
  assert.doesNotMatch(publicView.text, /My academic matches/);
  assert.deepEqual(await instance.ctx.storage.get('subscriber:42'), member);
  assert.equal(await instance.ctx.storage.get('match_window:42'), 60);
  assert.equal(await instance.ctx.storage.get('page_size:42'), 6);
  assert.equal(await instance.ctx.storage.get('mark:' + record.url_hash), undefined);
});


test('unified My matches preserves academic detail and tracking actions without career receipts', async () => {
  const instance = bot();
  const now = new Date().toISOString();
  const member = {topics: {predoc: now, data_analyst: now}, scopes: {remote: now},
    paused: false, language: 'en', delivery_mode: 'instant', daily_limit: 6,
    quiet_hours: false, timezone: 'UTC'};
  await instance.fetch(post('/sync', {...snapshot, listings: [{...record, kind: 'predoc'}],
    subscriber_protocol: 1, subscribers: {}}));
  await instance.ctx.storage.put('subscriber:42', member);
  await instance.ctx.storage.put('match_window:42', 60);
  await instance.ctx.storage.put('page_size:42', 12);
  await instance.ctx.storage.put('career_listings', [{
    category: 'data_analyst', scope: 'remote', title: 'Career is not tracked',
    url: 'https://example.org/career', employer: 'Data Research Group',
    first_seen_at: now, availability: 'unknown',
  }]);
  await instance.fetch(post('/webhook', {update_id: 9600,
    message: {chat: {id: 42, type: 'private'}, from: {id: 42}, text: '/positions'}}));
  const content = instance.calls.filter(c => c.method === 'sendMessage').at(-1)?.payload;
  const actions = content.reply_markup.inline_keyboard.flat();
  const academicDetail = actions.find(b =>
    b.callback_data === 'detail|' + record.url_hash.slice(0, 16) + '|60|0');
  assert.ok(academicDetail, 'academic matches retain per-listing details and tracking');
  assert.match(academicDetail.text, /Details|track/i);
  assert.equal(actions.filter(b => b.callback_data?.startsWith('detail|')).length, 1,
    'career matches must not imply supported save/application receipts');
  assert.match(content.text, /Career is not tracked/);
  assert.match(content.text, /not a verified open or funded vacancy/);
  await instance.fetch(post('/webhook', {update_id: 9601,
    callback_query: {id: 'detail', from: {id: 42}, message: {chat: {id: 42, type: 'private'},
      message_id: 900}, data: academicDetail.callback_data}}));
  const detail = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.match(detail.text, /Current availability is not independently verified/);
  const detailActions = detail.reply_markup.inline_keyboard.flat();
  const save = detailActions.find(b => b.callback_data ===
    'fb|v|' + record.url_hash.slice(0, 16) + '|60|0');
  assert.ok(save, 'Save remains available in unified detail');
  assert.ok(detailActions.some(b => b.callback_data ===
    'fb|x|' + record.url_hash.slice(0, 16) + '|60|0'));
  assert.ok(detailActions.some(b => b.callback_data ===
    'fb|a|' + record.url_hash.slice(0, 16) + '|60|0'));
  assert.ok(detailActions.some(b => b.callback_data === 'sub:p:latest:60:0'));
  const markUpdate = {update_id: 9602, callback_query: {id: 'save', from: {id: 42},
    message: {chat: {id: 42, type: 'private'}, message_id: 900},
    data: save.callback_data}};
  await instance.fetch(post('/webhook', markUpdate));
  await instance.fetch(post('/webhook', markUpdate));
  assert.equal((await instance.dataset()).marks.get(record.url_hash), 'valid',
    'replayed webhook cannot toggle a saved mark twice');
  const markedDetail = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(markedDetail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'sub:p:latest:60:0'));
  assert.deepEqual(await instance.ctx.storage.get('subscriber:42'), member);
  assert.equal(await instance.ctx.storage.get('match_window:42'), 60);
  assert.equal(await instance.ctx.storage.get('page_size:42'), 12);
});


test('academic details opened from New return to New without losing tracking actions', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', {...snapshot, listings: [{...record, kind: 'predoc'}]}));
  await instance.ctx.storage.put('subscriber:42', {topics: {predoc: new Date().toISOString()}, scopes: {}});
  const fresh = await instance.render('new', 0, '', 42);
  const action = fresh.reply_markup.inline_keyboard.flat().find(b =>
    b.callback_data === 'detail|' + record.url_hash.slice(0, 16) + '|new|0');
  assert.ok(action);
  await instance.fetch(post('/webhook', {update_id: 9610, callback_query: {
    id: 'detail-from-new', from: {id: 42}, message: {chat: {id: 42, type: 'private'},
      message_id: 900}, data: action.callback_data}}));
  const detail = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'view|new|0'));
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'fb|v|' + record.url_hash.slice(0, 16) + '|new|0'));
});



test('academic detail can visit previous and next postings across My matches pages', async () => {
  const instance = bot(), now = Date.now();
  const listings = Array.from({length: 6}, (_, i) => ({
    ...record, kind: 'predoc', url_hash: i.toString(16).padStart(16, '0') + '0'.repeat(48),
    title: 'Academic listing ' + i,
    first_seen_at: new Date(now - i * 3600000).toISOString(),
  }));
  await instance.fetch(post('/sync', {...snapshot, listings, subscriber_protocol: 1,
    subscribers: {}}));
  const member = {topics: {predoc: new Date(now).toISOString(), data_analyst: new Date(now).toISOString()},
    scopes: {remote: new Date(now).toISOString()}, language: 'en'};
  await instance.ctx.storage.put('subscriber:42', member);
  await instance.ctx.storage.put('match_window:42', 60);
  await instance.ctx.storage.put('page_size:42', 4);
  // A career match between academic 2 and 3 does not acquire fake tracking controls.
  await instance.ctx.storage.put('career_listings', [{
    category: 'data_analyst', scope: 'remote', title: 'Career between academic listings',
    employer: 'Research Lab', url: 'https://example.org/career',
    first_seen_at: new Date(now - 2.5 * 3600000).toISOString(),
    availability: 'unknown',
  }]);
  const tap = async (id, data) => {
    await instance.fetch(post('/webhook', {update_id: id, callback_query: {
      id: String(id), from: {id: 42},
      message: {chat: {id: 42, type: 'private'}, message_id: 900}, data}}));
    return instance.calls.filter(x => x.method === 'editMessageText').at(-1)?.payload;
  };
  const hash = i => i.toString(16).padStart(16, '0');
  let detail = await tap(9800, 'detail|' + hash(2) + '|60|0');
  assert.match(detail.text, /Academic listing 2/);
  let actions = detail.reply_markup.inline_keyboard.flat();
  assert.ok(actions.some(b => b.callback_data === 'detail|' + hash(1) + '|60|0' &&
    /Previous/.test(b.text)));
  assert.ok(actions.some(b => b.callback_data === 'detail|' + hash(3) + '|60|1' &&
    /Next/.test(b.text)), 'next must cross to the correct page and skip career entries');
  assert.ok(actions.some(b => b.callback_data === 'sub:p:latest:60:0'));
  detail = await tap(9801, 'detail|' + hash(3) + '|60|1');
  assert.match(detail.text, /Academic listing 3/);
  actions = detail.reply_markup.inline_keyboard.flat();
  assert.ok(actions.some(b => b.callback_data === 'detail|' + hash(2) + '|60|0'));
  assert.ok(actions.some(b => b.callback_data === 'detail|' + hash(4) + '|60|1'));
  assert.ok(actions.some(b => b.callback_data === 'sub:p:latest:60:1'));
  detail = await tap(9802, 'detail|' + hash(5) + '|60|1');
  actions = detail.reply_markup.inline_keyboard.flat();
  assert.ok(actions.some(b => b.callback_data === 'detail|' + hash(4) + '|60|1'));
  assert.ok(actions.every(b => !/Next/.test(b.text)), 'last posting has no bogus Next');
  detail = await tap(9803, 'detail|' + hash(0) + '|60|0');
  actions = detail.reply_markup.inline_keyboard.flat();
  assert.ok(actions.every(b => !/Previous/.test(b.text)), 'first posting has no bogus Previous');
  // Saving or hiding keeps the current detail and neighboring browse options.
  detail = await tap(9804, 'fb|x|' + hash(2) + '|60|0');
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'detail|' + hash(3) + '|60|0'),
    'after Hide, next points to the neighbor on its newly compacted results page');
  assert.equal((await instance.dataset()).marks.get(listings[2].url_hash), 'invalid');
  assert.deepEqual(await instance.ctx.storage.get('subscriber:42'), member);
  assert.equal(await instance.ctx.storage.get('match_window:42'), 60);
  assert.equal(await instance.ctx.storage.get('page_size:42'), 4);
});

test('academic New details retain Previous and Next without changing the original view', async () => {
  const instance = bot(), now = Date.now();
  const listings = Array.from({length: 5}, (_, i) => ({
    ...record, kind: 'predoc', url_hash: i.toString(16).padStart(16, '0') + '0'.repeat(48),
    title: 'New academic listing ' + i,
    first_seen_at: new Date(now - i * 3600000).toISOString(),
  }));
  await instance.fetch(post('/sync', {...snapshot, listings}));
  await instance.ctx.storage.put('subscriber:42', {topics: {predoc: new Date(now).toISOString()},
    scopes: {}, language: 'en'});
  await instance.ctx.storage.put('page_size:42', 4);
  const action = 'detail|' + (3).toString(16).padStart(16, '0') + '|new|0';
  await instance.fetch(post('/webhook', {update_id: 9810, callback_query: {
    id: 'new-detail', from: {id: 42},
    message: {chat: {id: 42, type: 'private'}, message_id: 900}, data: action}}));
  const detail = instance.calls.filter(x => x.method === 'editMessageText').at(-1)?.payload;
  const controls = detail.reply_markup.inline_keyboard.flat();
  const hash = i => i.toString(16).padStart(16, '0');
  assert.ok(controls.some(b => b.callback_data === 'detail|' + hash(2) + '|new|0'));
  assert.ok(controls.some(b => b.callback_data === 'detail|' + hash(4) + '|new|1'));
  assert.ok(controls.some(b => b.callback_data === 'view|new|0'));
  assert.ok(controls.some(b => b.callback_data === 'fb|v|' + hash(3) + '|new|0'));
});

test('twelve-item unified My matches keeps inline controls and Telegram message limits', async () => {
  const instance = bot();
  const now = new Date().toISOString();
  const member = {topics: {predoc: now}, scopes: {}, language: 'en'};
  const listings = Array.from({length: 12}, (_, i) => ({
    ...record, kind: 'predoc', url_hash: i.toString(16).padStart(64, '0'),
    title: 'Research Assistant ' + 'A'.repeat(125),
    institution: 'University ' + 'B'.repeat(100),
    country: 'United Kingdom', apply_url: `https://example.org/jobs/${i}/${'C'.repeat(35)}`,
  }));
  await instance.fetch(post('/sync', {...snapshot, listings, subscriber_protocol: 1,
    subscribers: {}}));
  await instance.ctx.storage.put('subscriber:42', member);
  await instance.ctx.storage.put('page_size:42', 12);
  await instance.fetch(post('/webhook', {update_id: 9650, message: {
    chat: {id: 42, type: 'private'}, from: {id: 42}, text: '/positions',
  }}));
  const view = instance.calls.filter(c => c.method === 'sendMessage').at(-1)?.payload;
  assert.match(view.text, /My matches/);
  assert.equal((view.text.match(/<a href=/g) || []).length, 12);
  assert.ok(view.text.length <= 4096, `unified page has ${view.text.length} characters`);
  const rows = view.reply_markup.inline_keyboard;
  assert.equal(rows.flat().filter(b => b.callback_data?.startsWith('detail|')).length, 12);
  assert.ok(rows.every(r => r.length <= 3));
  assert.ok(rows.flat().every(b => !b.callback_data || Buffer.byteLength(b.callback_data) <= 64));
  const controls = rows.find(row => row.some(b => b.callback_data === 'sub:p:display'));
  assert.deepEqual(controls.map(b => b.callback_data), [
    'sub:p:latest:14:0', 'sub:p:latest:14:0:d', 'sub:p:display']);
  assert.match(controls[0].text, /Newest/);
  assert.match(controls[1].text, /Deadline first/);
  assert.equal(controls[2].text, 'Page size: 12');
  const rangeRow = rows.find(row => row.some(b => b.callback_data === 'sub:p:range:14:0'));
  assert.ok(rangeRow);
  assert.equal(rangeRow.length, 1, 'My matches uses one full-width range button');
  assert.match(rangeRow[0].text, /Last 14 days/);
  assert.ok(rows.flat().every(b => b.callback_data !== 'sub:p:history'),
    'Save preferred range is no longer a shortcut on My matches');
  assert.ok(rows.flat().some(b => b.callback_data === 'sub:p:subscriptions'));
  assert.ok(rows.flat().some(b => b.callback_data === 'view|valid|0'));
});


test('Persian My matches localizes academic details and preserves callback identity', async () => {
  const instance = bot();
  await instance.fetch(post('/sync', {...snapshot, listings: [
    {...record, kind: 'predoc'}, {...record, kind: 'predoc',
      url_hash: 'b'.repeat(64), title: 'Second academic listing',
      first_seen_at: new Date(Date.parse(record.first_seen_at) - 3600000).toISOString()},
  ], subscriber_protocol: 1, subscribers: {}}));
  await instance.ctx.storage.put('subscriber:42', {
    topics: {predoc: new Date().toISOString()}, scopes: {}, language: 'fa',
  });
  await instance.ctx.storage.put('match_window:42', 60);
  await instance.fetch(post('/webhook', {update_id: 9651, message: {
    chat: {id: 42, type: 'private'}, from: {id: 42}, text: '/positions',
  }}));
  const view = instance.calls.filter(c => c.method === 'sendMessage').at(-1)?.payload;
  const button = view.reply_markup.inline_keyboard.flat().find(b =>
    b.callback_data === 'detail|' + record.url_hash.slice(0, 16) + '|60|0');
  assert.ok(button);
  assert.match(button.text, /جزئیات/);
  assert.match(view.text, /تأییدشده نیست/);
  await instance.fetch(post('/webhook', {update_id: 9652,
    callback_query: {id: 'fa-detail', from: {id: 42},
      message: {chat: {id: 42, type: 'private'}, message_id: 900}, data: button.callback_data}}));
  const detail = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'detail|' + 'b'.repeat(16) + '|60|0' && /بعدی/.test(b.text)),
    'navigation label is localized without changing callback identities');
});


test('deadline-first academic detail keeps the sort and preview history on return', async () => {
  const instance = bot();
  const today = new Date(), later = new Date(today.getTime() + 30 * 86400000).toISOString();
  const soon = new Date(today.getTime() + 2 * 86400000).toISOString();
  const records = [{...record, kind: 'predoc', deadline: later}, {...record,
    url_hash: 'b'.repeat(64), kind: 'predoc', title: 'Closer deadline', deadline: soon}];
  await instance.fetch(post('/sync', {...snapshot, listings: records,
    subscriber_protocol: 1, subscribers: {}}));
  await instance.ctx.storage.put('subscriber:42', {topics: {predoc: today.toISOString()},
    scopes: {}, language: 'en'});
  await instance.ctx.storage.put('match_window:42', 60);
  await instance.fetch(post('/webhook', {update_id: 9720, callback_query: {
    id: 'order-first', from: {id: 42},
    message: {chat: {id: 42, type: 'private'}, message_id: 900},
    data: 'sub:p:latest:60:0:d'}}));
  const list = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(list.text.indexOf('Closer deadline') < list.text.indexOf('Predoc in Economics'));
  assert.match(list.text, /Deadline first/);
  const control = list.reply_markup.inline_keyboard.flat().find(b =>
    b.callback_data === 'detail|' + 'b'.repeat(16) + '|60|0d');
  assert.ok(control);
  await instance.fetch(post('/webhook', {update_id: 9721, callback_query: {
    id: 'order-detail', from: {id: 42},
    message: {chat: {id: 42, type: 'private'}, message_id: 900},
    data: control.callback_data}}));
  const detail = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'sub:p:latest:60:0:d'));
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(b =>
    b.callback_data === 'fb|v|' + 'b'.repeat(16) + '|60|0d'));
  assert.equal(await instance.ctx.storage.get('match_window:42'), 60);
});


test('academic New view still filters saved roles and respects the saved page size', async () => {
  const instance = bot();
  const records = Array.from({length: 8}, (_, i) => ({...record,
    kind: i === 7 ? 'phd' : 'predoc', title: `Role ${i}`, url_hash: String(i).repeat(64)}));
  await instance.fetch(post('/sync', {...snapshot, listings: records}));
  assert.match((await instance.render('new', 0, '', 42)).text, /No matches/);
  await instance.ctx.storage.put('subscriber:42', {topics: {predoc: new Date().toISOString()}, scopes: {}});
  await instance.ctx.storage.put('page_size:42', 6);
  const first = await instance.render('new', 0, '', 42);
  assert.match(first.text, /New academic matches · 7/);
  assert.doesNotMatch(first.text, /Role 7/);
  assert.equal((first.text.match(/Open advert/g) || []).length, 6);
  assert.match((await instance.render('new', 1, '', 42)).text, /Page 2 of 2/);
});

test('owner home preserves the match-history preference shared with subscriber settings', async () => {
  const instance = bot();
  const preferences = {topics: {predoc: new Date().toISOString()}, scopes: {},
    paused: false, language: 'en', delivery_mode: 'instant',
    daily_limit: 6, quiet_hours: false, timezone: 'UTC'};
  await instance.ctx.storage.put('subscriber:42', preferences);
  await instance.ctx.storage.put('match_window:42', 90);
  const content = await instance.render('menu', 0, '', 42);
  assert.match(content.text, /90 days/);
  assert.ok(content.reply_markup.inline_keyboard.flat().some(
    button => button.callback_data === 'view|valid|0'));
});

test('academic Closing and unified My matches retain a deadline through its date', async () => {
  const instance = bot();
  const member = {topics: {predoc: new Date().toISOString()}, scopes: {},
    paused: false, language: 'en', delivery_mode: 'instant',
    daily_limit: 6, quiet_hours: false, timezone: 'UTC'};
  await instance.ctx.storage.put('subscriber:42', member);
  const today = new Date().toISOString().slice(0, 10);
  const listing = {...record, kind: 'predoc', deadline: today};
  await instance.fetch(post('/sync', {...snapshot, listings: [listing],
    generated_at: new Date().toISOString()}));
  const ownerView = await instance.render('new', 0, '', 42);
  assert.match(ownerView.text, /Predoc in Economics/);
  assert.match(ownerView.text, new RegExp(today));
  await instance.ctx.storage.put('subscribers_initialized', true);
  await instance.fetch(post('/webhook', {update_id: 9298,
    message: {chat: {id: 42, type: 'private'}, from: {id: 42}, text: '/positions'}}));
  const unified = instance.calls.filter(c => c.method === 'sendMessage').at(-1)?.payload;
  assert.ok(unified);
  assert.match(unified.text, /My matches/);
  assert.match(unified.text, /Predoc in Economics/);
  assert.match(unified.text, new RegExp(today));
});

test('owner tracking has direct navigation to the unified My matches and Settings', async () => {
  const instance = bot();
  const tracking = await instance.render('tracking', 0, '', 42);
  const callbacks = tracking.reply_markup.inline_keyboard.flat().map(b => b.callback_data);
  assert.ok(callbacks.includes('sub:p:latest'));
  assert.ok(callbacks.includes('sub:p:more'));
  assert.ok(callbacks.includes('view|valid|0'));
  assert.ok(callbacks.includes('view|applied|0'));
  const more = await instance.render('more', 0, '', 42);
  assert.ok(more.reply_markup.inline_keyboard.flat().some(
    button => button.callback_data === 'sub:p:delivery'));
});

test('academic New twelve-row pages remain under Telegram message limit', async () => {
  const instance = bot();
  const rows = Array.from({length: 12}, (_, i) => ({
    ...record, url_hash: i.toString(16).padStart(64, '0'), kind: 'predoc',
    title: 'Assistant ' + 'A'.repeat(110),
    institution: 'University ' + 'B'.repeat(90), city: 'C'.repeat(60),
    country: 'D'.repeat(50), deadline_note: 'E'.repeat(70),
  }));
  await instance.fetch(post('/sync', {...snapshot, listings: rows,
    generated_at: new Date().toISOString()}));
  await instance.ctx.storage.put('subscriber:42', {
    topics: {predoc: new Date().toISOString()}, scopes: {},
  });
  await instance.ctx.storage.put('page_size:42', 12);
  const view = await instance.render('new', 0, '', 42);
  assert.equal((view.text.match(/Open advert/g) || []).length, 12);
  assert.ok(view.text.length <= 4096, `owner page has ${view.text.length} characters`);
});


test('academic and detail views do not imply independently confirmed open vacancies', async () => {
  const instance = bot();
  const listing = {...record, kind: 'predoc', deadline: null};
  await instance.fetch(post('/sync', {...snapshot, listings: [listing]}));
  await instance.ctx.storage.put('subscriber:42', {
    topics: {predoc: new Date().toISOString()}, scopes: {},
  });
  const view = await instance.render('new', 0, '', 42);
  assert.match(view.text, /not independently verified/i);
  assert.doesNotMatch(view.text, /all open positions/i);
  await instance.fetch(post('/webhook', {update_id: 9400,
    callback_query: {id: 'snapshot-detail', from: {id: 42},
      message: {chat: {id: 42, type: 'private'}, message_id: 900},
      data: 'detail|' + 'a'.repeat(16)}}));
  const detail = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(detail);
  assert.match(detail.text, /not independently verified/i);
  assert.ok(detail.reply_markup.inline_keyboard.flat().some(
    b => b.text === '← My matches' && b.callback_data === 'sub:p:latest'));
});

test('legacy owner positions pagination callback opens unified My matches without data writes', async () => {
  const instance = bot();
  const now = new Date().toISOString();
  const member = {topics: {predoc: now}, scopes: {}, language: 'en'};
  const listings = Array.from({length: 52}, (_, i) => ({...record, kind: 'predoc',
    url_hash: i.toString(16).padStart(64, '0'), title: `Research role ${i}`}));
  await instance.fetch(post('/sync', {...snapshot, listings, subscriber_protocol: 1,
    subscribers: {}}));
  await instance.ctx.storage.put('subscriber:42', member);
  await instance.ctx.storage.put('match_window:42', 60);
  await instance.ctx.storage.put('page_size:42', 4);
  const result = await instance.fetch(post('/webhook', {update_id: 9505,
    callback_query: {id: 'old-page', from: {id: 42},
      message: {chat: {id: 42, type: 'private'}, message_id: 900},
      data: 'view|positions|11'}}));
  assert.equal(result.status, 200);
  const view = instance.calls.filter(c => c.method === 'editMessageText').at(-1)?.payload;
  assert.ok(view);
  assert.match(view.text, /My matches/);
  assert.match(view.text, /Page 12 of 13/);
  assert.match(view.text, /last 60 days/);
  assert.match(view.text, /not a verified open or funded vacancy/);
  assert.ok(instance.calls.some(c => c.method === 'answerCallbackQuery'));
  assert.deepEqual(await instance.ctx.storage.get('subscriber:42'), member);
  assert.equal(await instance.ctx.storage.get('match_window:42'), 60);
  assert.equal(await instance.ctx.storage.get('page_size:42'), 4);
  assert.equal((await instance.dataset()).marks.size, 0);
});


test('any private user can bookmark before snapshot, independently and idempotently', async () => {
  const instance = bot();
  for (const [id, user, text] of [
    [12001, 997, '/start f_' + 'b'.repeat(16)],
    [12002, 998, '/start f_' + 'b'.repeat(16)],
    [12003, 997, '/start f_' + 'b'.repeat(16)],
  ]) {
    await instance.fetch(post('/webhook', {update_id: id,
      message: {chat: {id: user, type: 'private'}, from: {id: user}, text}}));
  }
  assert.equal((await instance.ctx.storage.list({prefix:'favorite:997:'})).size, 1);
  assert.equal((await instance.ctx.storage.list({prefix:'favorite:998:'})).size, 1);
  await instance.fetch(post('/webhook', {update_id: 12004,
    message: {chat: {id: 998, type:'private'}, from:{id:998}, text:'/favorites'}}));
  assert.match(instance.calls.at(-1).payload.text, /Saved|favorite/i);
  await instance.fetch(post('/webhook', {update_id: 12005, callback_query: {
    id:'r', from:{id:997}, message:{chat:{id:997,type:'private'},message_id:5},
    data:'fav:remove:'+'b'.repeat(16)}}));
  assert.equal((await instance.ctx.storage.list({prefix:'favorite:997:'})).size, 0);
  assert.equal((await instance.ctx.storage.list({prefix:'favorite:998:'})).size, 1);
  assert.equal(await instance.ctx.storage.get('subscriber:997'), undefined);
});

test('reject forged favorites callbacks in someone elses chat and hydrate from authenticated sync', async () => {
  const instance = bot();
  const key = 'a'.repeat(16);
  await instance.fetch(post('/webhook', {update_id:12101,
    message:{chat:{id:997,type:'private'},from:{id:997},text:'/start f_'+key}}));
  await instance.fetch(post('/webhook', {update_id:12102,callback_query:{
    id:'forged',from:{id:998},message:{chat:{id:997,type:'private'},message_id:7},
    data:'fav:remove:'+key}}));
  assert.equal((await instance.ctx.storage.list({prefix:'favorite:997:'})).size, 1);
  await instance.fetch(post('/sync',snapshot));
  await instance.fetch(post('/webhook', {update_id:12103,
    message:{chat:{id:997,type:'private'},from:{id:997},text:'/favorites'}}));
  const output = instance.calls.at(-1).payload;
  assert.match(output.text, /Predoc in Economics/);
  assert.match(output.text, /example.org\/job/);
});


test('authenticated sync exports scoped user favorites but public status does not', async () => {
  const instance = bot();
  const prefix = 'a'.repeat(16);
  await instance.fetch(post('/webhook', {update_id: 13001,
    message: {chat: {id: 997, type: 'private'}, from: {id: 997},
      text: '/start f_' + prefix}}));
  const response = await instance.fetch(post('/sync', snapshot));
  assert.equal(response.status, 200);
  const synced = await response.json();
  assert.equal(typeof synced.favorites?.['997']?.[prefix], 'string');
  assert.equal(synced.favorites?.['998'], undefined);
  const publicStatus = await instance.fetch(new Request('https://example.workers.dev/status'));
  assert.equal(publicStatus.status, 200);
  assert.equal('favorites' in await publicStatus.json(), false);
});

test('public channel Save callbacks bookmark the tapping user, not the channel', async () => {
  const instance = bot();
  const prefix = 'c'.repeat(16);
  const tap = (update, user) => ({update_id: update, callback_query: {
    id: String(update), from: {id: user},
    message: {chat: {id: -100123456, type: 'channel'}, message_id: 19},
    data: 'fav:save:' + prefix,
  }});
  for (const [id, user] of [[14301, 997], [14302, 998], [14303, 997]]) {
    const result = await instance.fetch(post('/webhook', tap(id, user)));
    assert.equal(result.status, 200);
  }
  assert.equal((await instance.ctx.storage.list({prefix: 'favorite:997:'})).size, 1);
  assert.equal((await instance.ctx.storage.list({prefix: 'favorite:998:'})).size, 1);
  assert.equal((await instance.ctx.storage.list({prefix: 'favorite:-100123456:'})).size, 0);
  assert.equal(instance.calls.filter(call => call.method === 'answerCallbackQuery').length, 3);
  assert.equal(instance.calls.filter(call => call.method === 'sendMessage').length, 0);
});

test('unrelated public channel callbacks cannot modify favorites', async () => {
  const instance = bot();
  for (const [id, data] of [[14311, 'fav:remove:' + 'd'.repeat(16)],
                           [14312, 'fav:save:malformed'],
                           [14313, 'fb|v|' + 'd'.repeat(16)]]) {
    const result = await instance.fetch(post('/webhook', {update_id: id,
      callback_query: {id: String(id), from: {id: 997},
        message: {chat: {id: -100123456, type: 'channel'}, message_id: 19}, data}}));
    assert.equal(result.status, 200);
  }
  assert.equal((await instance.ctx.storage.list({prefix: 'favorite:'})).size, 0);
  assert.equal(instance.calls.length, 0);
});

test('owner searches refresh privately, respect limits, and erase with account', async () => {
  const instance = bot();
  await instance.ctx.storage.put('subscriber:42', {topics:{predoc:new Date().toISOString()},scopes:{}});
  await instance.fetch(post('/sync',{...snapshot,listings:[{...record,kind:'predoc'}]}));
  let n = 0;
  const message = {from:{id:42},chat:{id:42,type:'private'},message_id:90};
  const command = async text => {
    const before = instance.calls.length;
    await instance.fetch(post('/webhook',{update_id:++n,message:{...message,text}}));
    assert.equal(instance.calls.length, before + 1);
    return instance.calls.at(-1)?.payload.text;
  };
  await command('/savesearch econ economics');
  assert.match(await command('/searches'),/runsearch econ/);
  assert.match(await command('/runsearch econ'),/Predoc in Economics/);
  await command('/dropsearch econ');
  assert.match(await command('/runsearch econ'),/Unknown search/);
  for (let i=0;i<10;i++) await command('/savesearch x'+i+' economics');
  assert.match(await command('/savesearch more economics'),/limit 10/);
  await instance.fetch(post('/webhook',{update_id:++n,callback_query:{id:'d',from:message.from,
    message,data:'fav:delete:yes'}}));
  await instance.sendPrepared('update:old',{searchQuery:'economics',payload:{chat_id:42},
    method:'sendMessage',stage:'prepared'});
  assert.equal((await instance.ctx.storage.get('update:old')).stage,'done');
  assert.equal(await instance.ctx.storage.get('saved_searches:42'),undefined);
  assert.equal(await instance.ctx.storage.get('search:42:900'),undefined);
});

test('an in-flight search cannot repopulate pagination after deletion', async () => {
  const instance = bot();
  instance.api = async () => {
    await instance.ctx.storage.put('search_epoch:42', 1);
    return {message_id: 900};
  };
  await instance.sendPrepared('update:pending', {searchQuery:'economics', searchEpoch:0,
    payload:{chat_id:42}, method:'sendMessage', stage:'prepared'});
  assert.equal(await instance.ctx.storage.get('search:42:900'), undefined);
  assert.equal((await instance.ctx.storage.get('update:pending')).stage, 'done');
});
