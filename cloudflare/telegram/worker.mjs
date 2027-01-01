/** Owner-only webhook bot. The Durable Object serializes updates and syncs. */
import {ask, reservePublic} from './assistant.mjs';
import {subscriberCommand, subscriberUpdate, validPreferences,
  openAcademicListing, visibleAcademicMatch, browseMatchingListings, pageSize, panel,
  homeShortcuts, unseenNote} from './subscribers.mjs';
const HASH = /^[a-f0-9]{64}$/;
const FAVORITE_PREFIX = /^[a-f0-9]{16}$/;
const FAVORITE_LIMIT = 200;
const STATUS = new Set(["valid", "invalid", "applied"]);
const GENERAL_CAREER_TOPICS = new Set([
  'data_scientist', 'data_analyst', 'econ_consulting', 'research_analyst',
]);
const VIEWS = new Set(["valid", "applied", "hidden", "new", "closing", "search"]);
const COMMANDS = new Set([...VIEWS, 'positions', 'menu', 'more', 'home', 'help', 'start', 'forget', 'saved',
  'interested', 'jobs', 'list', 'tracking', 'favorites', 'bookmarks', 'savesearch', 'searches', 'dropsearch', 'runsearch']);
const aiQuestion = message => {
  const input = String(message.text || '').trim();
  const word = input.split(/\s+/)[0].replace(/^\//, '').split('@')[0].toLowerCase();
  if (word === 'ask') return input.split(/\s+/).slice(1).join(' ');
  return !input.startsWith('/') && !COMMANDS.has(word) && !subscriberCommand(word)
    ? String(message.text || '') : null;
};
const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
const json = (body, status = 200) => Response.json(body, {status, headers: {"Cache-Control": "no-store"}});
const nav = (text, kind, page = 0) => ({text, callback_data: `view|${kind}|${page}`});
const ownerIds = env => new Set((env.OWNER_IDS || "").split(",").map(s => s.trim()).filter(s => /^[1-9]\d*$/.test(s)));
const safeUrl = value => {
  try { const u = new URL(value); return ["https:", "http:"].includes(u.protocol) && !u.username && !u.password ? u.href : ""; }
  catch { return ""; }
};
const menu = () => ({inline_keyboard: [
  [nav('✅ Saved', 'valid'), nav('📝 Applied', 'applied')],
  [{text: '🔎 My matches', callback_data: 'sub:p:latest'},
    nav('⏳ Closing soon', 'closing')],
  [nav('🔍 Search', 'search'), nav('⋯ More', 'more')],
  [{text: '⚙️ Settings', callback_data: 'sub:p:more'}, nav('⌂ Home', 'menu')],
]});
const moreMenu = () => ({inline_keyboard: [
  [nav("🆕 New this week", "new"), nav("🙈 Hidden", "hidden")],
  [nav("❔ Help", "help"), nav("← Home", "menu")],
  [{text: '🔔 Alert delivery', callback_data: 'sub:p:delivery'}],
]});
// One selection path for academic listing screens and detail Previous/Next.
// Tracking mirrors remain available in Saved/Applied/Hidden even if closed.
const PAST_VIEWS = new Set(["applied", "hidden"]);
const TRACKED = [["valid", "✅ Saved"], ["applied", "📝 Applied"], ["hidden", "🙈 Hidden"]];
const MARK_TOASTS = {valid: '✅ Saved', invalid: '❌ Hidden', applied: '📝 Marked applied'};
const hiddenNote = count => count ? `\n<i>${count} past deadline or closed hidden</i>` : '';
const pastToggle = (hide, data) => ({text: `${hide ? '☑' : '☐'} Hide past deadline`, callback_data: data});
const ownerAcademicRows = (kind, rows, marks, member, now, query = "", hidePast = false) => {
  const available = rows.filter(r => !["invalid", "applied"].includes(marks.get(r.url_hash)) &&
    visibleAcademicMatch(r, member, now));
  let selected = ["valid", "applied", "hidden"].includes(kind)
    ? rows.filter(r => marks.get(r.url_hash) === (kind === "hidden" ? "invalid" : kind) &&
      (kind !== "valid" || openAcademicListing(r, now)) &&
      (!hidePast || !PAST_VIEWS.has(kind) || openAcademicListing(r, now)))
    : available;
  if (kind === "closing")
    selected = selected.filter(r => r.deadline && Date.parse(r.deadline) <= now + 7 * 86400000);
  if (kind === "new")
    selected = selected.filter(r => Date.parse(r.first_seen_at) >= now - 7 * 86400000 &&
      Date.parse(r.first_seen_at) <= now);
  if (kind === "search")
    selected = selected.filter(r => query.toLowerCase().split(/\s+/).every(term =>
      [r.title, r.institution, r.country, r.city, r.summary, r.principal_investigator]
        .join(" ").toLowerCase().includes(term)));
  return [...selected].sort((a, b) => kind === "new"
    ? Date.parse(b.first_seen_at) - Date.parse(a.first_seen_at)
    : (Date.parse(a.deadline) || Infinity) - (Date.parse(b.deadline) || Infinity) ||
      a.title.localeCompare(b.title));
};

export async function sameSecret(actual, expected) {
  if (!actual || !expected) return false;
  const encoder = new TextEncoder();
  const [a, b] = await Promise.all([actual, expected].map(s => crypto.subtle.digest("SHA-256", encoder.encode(s))));
  const left = new Uint8Array(a), right = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < left.length; i++) diff |= left[i] ^ right[i];
  return diff === 0;
}

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path === "/health" && request.method === "GET") return json({service: "collegeum-telegram"});
    if (!(request.method === 'GET' && path === '/status') &&
        (request.method !== "POST" || !["/webhook", "/sync"].includes(path))) return json({error: "not found"}, 404);
    if (!env.TELEGRAM_BOT_TOKEN || !env.WEBHOOK_SECRET || !env.SYNC_TOKEN || !ownerIds(env).size)
      return json({error: "service not configured"}, 503);
    const authenticated = path === "/webhook"
      ? await sameSecret(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), env.WEBHOOK_SECRET)
      : await sameSecret(request.headers.get("Authorization"), `Bearer ${env.SYNC_TOKEN}`);
    if (!authenticated) return json({error: "unauthorized"}, 401);
    // Secrets are validated before allocating or querying durable state.
    const stub = env.BOT.get(env.BOT.idFromName("owner-bot"));
    return stub.fetch(request);
  },
};

export class TelegramBot {
  constructor(ctx, env) { this.ctx = ctx; this.env = env; this.chatTails = new Map(); this.activeUpdates=new Set(); }

  async scheduleRecovery(at) {
    const storage = this.ctx.storage;
    if (typeof storage.getAlarm !== 'function' || typeof storage.setAlarm !== 'function') return;
    const existing = await storage.getAlarm();
    if (existing === null || existing > at) await storage.setAlarm(at);
  }

  async alarm() {
    // Telegram abandons non-2xx webhooks after a finite number of retries.
    // Alarms keep unfinished replies recoverable even without another request.
    const readyAt = state => Math.max(
      ['prepared', 'queued'].includes(state.stage) ? 0 : (state.at || 0) + 90000,
      state.retry_at || 0,
    );
    const pending = [...(await this.ctx.storage.list({prefix: 'update:'}))]
      .filter(([,state]) => !['done', 'rejected'].includes(state?.stage) && state?.update);
    let attempted = 0;
    for (const [key, state] of pending) {
      if (attempted >= 4) break;
      if (readyAt(state) > Date.now() || this.activeUpdates.has(key)) continue;
      const update = state.update;
      const callback = update.callback_query;
      const message = callback?.message || update.message;
      if (!message) continue;
      attempted++;
      const owner = ownerIds(this.env).has(String(message.chat?.id));
      try { await this.processUpdate(update,callback,message,owner); }
      catch { console.warn('Failed to recover durable Telegram update',update.update_id); }
    }
    const waiting = [...(await this.ctx.storage.list({prefix: 'update:'}))]
      .filter(([,state]) => !['done', 'rejected'].includes(state?.stage) && state?.update);
    if (waiting.length) {
      const next = Math.min(...waiting.map(([,state]) => readyAt(state)));
      await this.scheduleRecovery(Math.max(Date.now() + 1000, next));
    }
  }

  fetch(request) {
    return this.handle(request);
  }

  async handle(request) {
    const path = new URL(request.url).pathname;
    if (path === '/status' && request.method === 'GET') {
      const updates = [...(await this.ctx.storage.list({prefix: 'update:'})).values()];
      return json({subscriber_protocol: 1,
        subscribers_initialized: Boolean(await this.ctx.storage.get('subscribers_initialized')),
        snapshot_at: await this.ctx.storage.get('snapshot_at') || null,
        inventory_counts: await this.ctx.storage.get('snapshot_counts') ||
          {academic: 0, career: 0, general_career: 0, life_sciences_phd: 0},
        pending_updates: updates.filter(s => !['done', 'rejected'].includes(s.stage)).length});
    }
    let payload;
    try {
      if (Number(request.headers.get("Content-Length") || 0) > 2_000_000) return json({error: "too large"}, 413);
      const text = await request.text();
      if (new TextEncoder().encode(text).length > 2_000_000) return json({error: "too large"}, 413);
      payload = JSON.parse(text);
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) throw new Error();
    } catch { return json({error: "invalid JSON"}, 400); }
    if (path === "/sync") return this.sync(payload);
    if (path !== "/webhook") return json({error: "not found"}, 404);
    const update = payload;
    if (!Number.isSafeInteger(update.update_id) || update.update_id < 0) return json({error: "invalid update"}, 400);
    const callback = update.callback_query;
    const message = callback?.message || update.message;
    const owners = ownerIds(this.env);
    const owner = owners.has(String(message?.chat?.id));
    const publicChat = message?.chat?.type === 'private' &&
      Number.isSafeInteger(message?.chat?.id) && message.chat.id > 0 &&
      (callback?.from?.id ?? message.from?.id) === message.chat.id;
    const channelSave = callback?.message?.chat?.type === 'channel' &&
      Number.isSafeInteger(callback.from?.id) && callback.from.id > 0 &&
      /^fav:save:[a-f0-9]{16}$/.test(String(callback.data || ''));
    if (!message || (!owner && !publicChat && !channelSave) ||
        (callback && !owners.has(String(callback.from?.id)) &&
          !(publicChat && /^(?:sub:|fav:)/.test(String(callback.data || ''))) &&
          !channelSave)) return json({ok: true, ignored: true});
    const question = callback ? null : aiQuestion(message);
    if (question !== null && question.trim() && question.length <= 1000 &&
        this.env.AI_ENABLED !== 'false' && (owner || this.env.PUBLIC_AI_ENABLED === 'true'))
      return this.queueAI(update,message,owner);
    return this.processUpdate(update,callback,message,owner);
  }

  async processUpdate(update, callback, message, owner) {
    const key = `update:${update.update_id}`;
    if(this.activeUpdates.has(key))return json({error:'Update is still processing; retry later'},503);
    this.activeUpdates.add(key);
    try{return await this.runUpdate(key,update,callback,message,owner);}
    finally{this.activeUpdates.delete(key);}
  }

  async queueAI(update,message,owner) {
    // Acknowledge the webhook only after an inbox record is durable and
    // public quota is reserved. The provider and Telegram calls run by alarm.
    const key = `update:${update.update_id}`;
    const created = await this.ctx.storage.transaction(async tx => {
      if (await tx.get(key)) return false;
      await tx.put(key, {stage: 'queued', at: Date.now(), update});
      return true;
    });
    if (created) await reservePublic(this,message.chat.id,owner,key);
    await this.scheduleRecovery(Date.now() + 5);
    return json({ok: true, queued: true, replay: !created});
  }

  async runUpdate(key,update,callback,message,owner) {
    const claimed = await this.ctx.storage.transaction(async tx => {
      const previous=await tx.get(key);
      if (previous) {
        if (previous.stage === 'prepared') return previous;
        if (['done', 'rejected'].includes(previous.stage)) return false;
        if (previous.stage === 'queued') {
          await tx.put(key, {...previous, stage: 'processing', at: Date.now()});
          return true;
        }
        if (Date.now() - previous.at < 90000) return null;
        if (['sending', 'uncertain'].includes(previous.stage) && previous.method &&
            previous.payload) {
          // At-least-once recovery: an interrupted Telegram call may duplicate a
          // message. Never acknowledge ambiguous delivery without retrying it.
          return {...previous, stage: 'prepared'};
        }
        // A crashed processor may have already persisted quota, AI results or
        // feedback. Preserve these checkpoints when reclaiming its update.
        const resumed = {...previous, stage: 'processing', at: Date.now()};
        await tx.put(key, resumed);
        return true;
      }
      const searchEpoch = message?.chat?.id
        ? await tx.get(`search_epoch:${message.chat.id}`) || 0 : 0;
      await tx.put(key, {stage:'processing',at:Date.now(),update,searchEpoch});
      return true;
    });
    if (claimed) await this.scheduleRecovery(Date.now() + 90000);
    if (claimed === null) return json({error:'Update is still processing; retry later'},503);
    if (!claimed) return json({ok: true, replay: true});
    try {
      if(typeof claimed==='object'&&claimed.stage==='prepared')await this.sendPrepared(key,claimed);
      else if (callback && String(callback.data || '').startsWith('sub:'))
        await subscriberUpdate(this,message,callback,key);
      else if (callback) await this.callback(callback,key);
      else {
        const question = aiQuestion(message);
        if (question !== null) {
          // Reserve on arrival, not after waiting behind another slow AI question.
          // Invalid input gets its guidance reply without charging either quota.
          const enabled = this.env.AI_ENABLED !== 'false';
          const publicEnabled = this.env.PUBLIC_AI_ENABLED === 'true';
          const limited = !enabled || (!owner && !publicEnabled) ||
            !question.trim() || question.length > 1000 ? null
            : await reservePublic(this,message.chat.id,owner,key);
          const chat = String(message.chat.id);
          const previous = this.chatTails.get(chat) || Promise.resolve();
          const result = previous.catch(() => {}).then(() => this.command(message,owner,{limited,admitted:true},key));
          this.chatTails.set(chat,result);
          try { await result; }
          finally { if (this.chatTails.get(chat) === result) this.chatTails.delete(chat); }
        } else await this.command(message,owner,{},key);
      }
      await this.ctx.storage.put(key, {stage: "done", at: Date.now()});
    } catch(error) {
      if(error.permanent){
        // Definitive API rejections are not retryable. Drop the private
        // payload while retaining a terminal receipt for webhook replays.
        const saved = await this.ctx.storage.get(key) || {};
        await this.ctx.storage.put(key,{stage:'rejected',at:Date.now(),
          status:error.status,method:saved.method || 'unknown'});
        console.warn('Telegram operation permanently rejected',update.update_id,error.status);
        return json({ok:true,rejected:true});
      }
      if(error.retryable){
        return json({error:'Telegram temporarily rejected the reply; retry later'},503);
      }
      // Preserve prepared payload and checkpoints across crashes. Do not emit
      // a successful webhook acknowledgement when delivery was not verified.
      const saved = await this.ctx.storage.get(key);
      await this.ctx.storage.put(key, {...saved, stage: "uncertain", at: Date.now()});
      console.warn("Telegram reply needs verification; update", update.update_id);
      return json({error:'Telegram delivery unconfirmed; retry later'},503);
    }
    const clean=await this.ctx.storage.transaction(async tx=>{
      const last=await tx.get('cleanup_at')||0;
      if(Date.now()-last<3600000)return false;
      await tx.put('cleanup_at',Date.now());return true;
    });
    // Telegram retains unread updates for 24h. Retain replay protection for 48h,
    // rather than evicting a valid claim merely because traffic exceeded 1,000.
    if(clean){
      const recent=await this.ctx.storage.list({prefix:'update:'});
      const expired=[...recent].filter(([,v])=>['done','rejected'].includes(v.stage)&&Date.now()-v.at>48*3600000);
      if(expired.length)await this.ctx.storage.delete(expired.map(([k])=>k));
      const searches=await this.ctx.storage.list({prefix:'search:'});
      const old=[...searches].filter(([,v])=>typeof v==='string'||Date.now()-v.at>48*3600000);
      if(old.length)await this.ctx.storage.delete(old.map(([k])=>k));
    }
    return json({ok: true});
  }

  async deliver(key,method,payload,searchQuery=''){
    const checkpoint = await this.ctx.storage.get(key) || {};
    const prepared={...checkpoint,stage:'prepared',at:Date.now(),method,payload,
      ...(searchQuery ? {searchQuery} : {})};
    await this.ctx.storage.put(key,prepared);
    return this.sendPrepared(key,prepared);
  }

  async sendPrepared(key,prepared){
    if (prepared.searchQuery && (prepared.searchEpoch || 0) !==
        (await this.ctx.storage.get(`search_epoch:${prepared.payload.chat_id}`) || 0)) {
      await this.ctx.storage.put(key,{stage:'done',at:Date.now()});
      return;
    }
    if(prepared.retry_at>Date.now())throw Object.assign(new Error('retry later'),{retryable:true});
    await this.ctx.storage.put(key,{...prepared,stage:'sending'});
    try{
      const result = await this.api(prepared.method,prepared.payload);
      if (prepared.searchQuery && Number.isSafeInteger(result?.message_id)) {
        await this.ctx.storage.transaction(async tx => {
          const at = Date.now();
          const epoch = await tx.get(`search_epoch:${prepared.payload.chat_id}`) || 0;
          if ((prepared.searchEpoch || 0) === epoch) {
            await tx.put(`search:${prepared.payload.chat_id}:${result.message_id}`,
              {query:prepared.searchQuery,at});
          }
          await tx.put(key,{stage:'done',at});
        });
      }
      return result;
    }
    catch(error){
      if(error.retryable){
        await this.ctx.storage.put(key,{...prepared,retry_at:Date.now()+Math.max(1000,error.retryAfter*1000)});
      }
      throw error;
    }
  }

  async sync(payload) {
    const listings = payload.listings;
    if (!Array.isArray(listings) || listings.length > 2000 || !payload.generated_at ||
        !Number.isFinite(Date.parse(payload.generated_at))) return json({error: "invalid snapshot"}, 400);
    const keys = new Set();
    for (const r of listings) {
      if (!r || !HASH.test(r.url_hash) || keys.has(r.url_hash) || typeof r.title !== "string" ||
          typeof r.institution !== "string" || !safeUrl(r.apply_url) ||
          JSON.stringify(r).length > 16_000) return json({error: "invalid listing"}, 400);
      keys.add(r.url_hash);
    }
    const initialMarks = payload.marks || {};
    if (!initialMarks || Array.isArray(initialMarks) || typeof initialMarks !== "object" ||
        Object.keys(initialMarks).length > 2000) return json({error: "invalid marks"}, 400);
    for (const [hash, mark] of Object.entries(initialMarks)) {
      if (!HASH.test(hash) || !mark || !STATUS.has(mark.status) || !Number.isFinite(Date.parse(mark.at)))
        return json({error: "invalid mark"}, 400);
    }
    const subscribers = payload.subscribers || {};
    const initialFavorites = payload.favorites || {};
    if (!initialFavorites || Array.isArray(initialFavorites) || typeof initialFavorites !== 'object' ||
        Object.keys(initialFavorites).length > 10000 ||
        Object.entries(initialFavorites).some(([user, items]) =>
          !/^[1-9]\d{0,15}$/.test(user) || !items || typeof items !== 'object' ||
          Array.isArray(items) || Object.keys(items).length > FAVORITE_LIMIT ||
          Object.entries(items).some(([prefix, savedAt]) =>
            !FAVORITE_PREFIX.test(prefix) || typeof savedAt !== 'string' ||
            !Number.isFinite(Date.parse(savedAt)))))
      return json({error:'invalid private favorites'},400);
    const careers = payload.career_listings || [];
    const sourceStatus = payload.source_status || {};
    if (!sourceStatus || typeof sourceStatus !== 'object' || Array.isArray(sourceStatus) ||
        Object.entries(sourceStatus).some(([lang, text]) => !['en', 'fa'].includes(lang) ||
          typeof text !== 'string' || text.length > 4000)) return json({error: 'invalid source status'}, 400);
    if (!Array.isArray(careers) || careers.length > 2000 || careers.some(r =>
      !r || typeof r.title !== 'string' || typeof r.employer !== 'string' || !safeUrl(r.url) ||
      typeof r.category !== 'string' || typeof r.scope !== 'string' ||
      !Number.isFinite(Date.parse(r.first_seen_at)) || JSON.stringify(r).length > 16000))
      return json({error: 'invalid career snapshot'}, 400);
    if (payload.subscriber_protocol !== undefined && payload.subscriber_protocol !== 1)
      return json({error: 'unsupported subscriber protocol'}, 400);
    if (!subscribers || typeof subscribers !== 'object' || Array.isArray(subscribers) ||
        Object.keys(subscribers).length > 1000 || Object.entries(subscribers).some(([id, member]) =>
          !/^[1-9]\d{0,15}$/.test(id) || !Number.isSafeInteger(Number(id)) || !validPreferences(member)))
      return json({error: 'invalid subscriber preferences'}, 400);
    const blocks = payload.delivery_blocks ?? {};
    if (typeof blocks !== 'object' || Array.isArray(blocks) ||
        Object.entries(blocks).some(([id, token]) => !Object.hasOwn(subscribers,id) ||
          !subscribers[id] || typeof token !== 'string' || !/^[a-f0-9]{32}$/.test(token)))
      return json({error:'invalid delivery block'},400);
    const replaced = await this.ctx.storage.transaction(async tx => {
      const previous = await tx.get('snapshot_at');
      if (previous && Date.parse(previous) > Date.parse(payload.generated_at)) return false;
      const current = await tx.list({prefix: "listing:"});
      for (const [key] of current) if (!keys.has(key.slice(8))) await tx.delete(key);
      for (const row of listings) await tx.put(`listing:${row.url_hash}`, row);
      // Local marks seed the worker once. Thereafter the webhook owns feedback,
      // including explicit null tombstones for undo; stale CI state cannot resurrect it.
      if (!await tx.get("initialized")) {
        for (const [hash, mark] of Object.entries(initialMarks)) await tx.put(`mark:${hash}`, mark);
        await tx.put("initialized", true);
      }
      // Seed private bookmarks only on first authorization; after that the
      // webhook owns all writes, including deletions. An old pipeline snapshot
      // must never resurrect a removed bookmark.
      if (!await tx.get('favorites_initialized')) {
        for (const [user, saved] of Object.entries(initialFavorites))
          for (const [prefix, saved_at] of Object.entries(saved))
            await tx.put(`favorite:${user}:${prefix}`, {saved_at});
        await tx.put('favorites_initialized',true);
      }
      await tx.put("snapshot_at", payload.generated_at);
      await tx.put('career_listings', careers);
      await tx.put('snapshot_counts', {
        academic: listings.length,
        career: careers.length, // Backward-compatible total of specialist + general jobs.
        general_career: careers.filter(r => GENERAL_CAREER_TOPICS.has(r.category)).length,
        life_sciences_phd: careers.filter(r => r.category === 'life_sciences_phd').length,
      });
      await tx.put('source_status', sourceStatus);
      if (payload.subscriber_protocol === 1 && !await tx.get('subscribers_initialized')) {
        for (const [id, member] of Object.entries(subscribers)) await tx.put(`subscriber:${id}`, member);
        await tx.put('subscribers_initialized', true);
      }
      const profiles = {}, resumed = {};
      for (const [key, member] of await tx.list({prefix:'subscriber:'})) {
        const id = key.slice('subscriber:'.length);
        // The next encrypted backup without this ID acknowledges the deletion.
        // Until then the importer must receive an explicit null, never an omission.
        if (member === null && payload.subscriber_protocol === 1 &&
            payload.subscribers && !Object.hasOwn(subscribers,id)) {
          await tx.delete(key);
          continue;
        }
        const blockKey = `delivery_block:${id}`;
        if (member && blocks[id]) {
          if (await tx.get(blockKey) !== blocks[id]) {
            // Apply each 403 once. Only the user's later Resume can unpause it.
            member.paused = true;
            await tx.put(key,member);
            await tx.put(blockKey,blocks[id]);
          } else if (!member.paused) resumed[id] = blocks[id];
        }
        profiles[id] = member;
      }
      if (payload.delivery_blocks) {
        for (const key of (await tx.list({prefix:'delivery_block:'})).keys())
          if (!blocks[key.slice('delivery_block:'.length)]) await tx.delete(key);
      }
      return {profiles,resumed};
    });
    if (!replaced) return json({error:'snapshot is older than the stored inventory'},409);
    this.cachedDataset = null;
    await this.ctx.storage.transaction(async tx => {
      const expiredRates = [...(await tx.list({prefix:'rate:'}))]
        .filter(([key, stamps]) => key !== 'rate:public' && Array.isArray(stamps) &&
          stamps.every(t => Date.now()-t > 60000));
      if (expiredRates.length) await tx.delete(expiredRates.map(([k]) => k));
    });
    const marks = Object.fromEntries([...(await this.ctx.storage.list({prefix: "mark:"}))]
      .map(([key, value]) => [key.slice(5), value]));
    const favorites = {};
    for (const [key, value] of await this.ctx.storage.list({prefix:'favorite:'})) {
      const [, user, prefix] = key.split(':');
      if (!FAVORITE_PREFIX.test(prefix) || !/^[1-9]\d*$/.test(user)) continue;
      (favorites[user] ||= {})[prefix] = value.saved_at;
    }
    return json({marks, favorites, snapshot_at: payload.generated_at,
      subscriber_protocol: 1, subscribers: replaced.profiles, delivery_resumed: replaced.resumed});
  }

  async api(method, payload) {
    const acknowledgement = method === 'answerCallbackQuery';
    for(let attempt=0;attempt<(acknowledgement ? 1 : 3);attempt++){
    const response = await fetch(`https://api.telegram.org/bot${this.env.TELEGRAM_BOT_TOKEN}/${method}`, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
      signal: AbortSignal.timeout(acknowledgement ? 2000 : 15_000),
    });
    const result = await response.json();
    if(response.status===429){
      if (acknowledgement) throw new Error('Callback acknowledgement unavailable');
      const raw=Number(result?.parameters?.retry_after);
      const retryAfter=Number.isFinite(raw)&&raw>=0?raw:5;
      if(attempt<2&&retryAfter<=5){await new Promise(resolve=>setTimeout(resolve,retryAfter*1000+500));continue;}
      throw Object.assign(new Error('Telegram rate limited'),{retryable:true,retryAfter});
    }
    if (!response.ok || !result?.ok) {
      if (method === "editMessageText" && response.status === 400 &&
          String(result.description).includes("message is not modified")) return;
      if ([400, 403, 422].includes(response.status)) {
        throw Object.assign(new Error('Telegram permanently rejected the operation'),
          {permanent:true,status:response.status});
      }
      throw new Error("Telegram operation failed");
    }
    return result.result;
    }
    throw new Error('Telegram operation failed');
  }

  async dataset(owner=true) {
    const version=await this.ctx.storage.get('snapshot_at');
    if(!this.cachedDataset||this.cachedDataset.version!==version){
      this.cachedDataset=await this.ctx.storage.transaction(async tx=>({
        version:await tx.get('snapshot_at'),rows:[...(await tx.list({prefix:'listing:'})).values()],
      }));
    }
    const rows=this.cachedDataset.rows;
    const marks = new Map(owner?[...(await this.ctx.storage.list({prefix: "mark:"}))]
      .map(([k, v]) => [k.slice(5), v.status]):[]);
    return {rows, marks};
  }

  async render(kind, page = 0, query = "", chatId = null) {
    const {rows, marks} = await this.dataset();
    const member = chatId === null ? null : await this.ctx.storage.get(`subscriber:${chatId}`);
    const size = pageSize(chatId === null ? null : await this.ctx.storage.get(`page_size:${chatId}`));
    const now = Date.now();
    const open = r => openAcademicListing(r, now);
    const available = rows.filter(r => !["invalid", "applied"].includes(marks.get(r.url_hash)) &&
      visibleAcademicMatch(r, member, now));
    if (kind === 'menu') {
      const defaultWindow = chatId === null ? null :
        await this.ctx.storage.get(`match_window:${chatId}`);
      const content = panel(member, 'home', size, defaultWindow);
      content.reply_markup.inline_keyboard.push(...homeShortcuts(true, member?.language === 'fa'));
      return content;
    }
    if (kind === "tracking") return {text: '📌 <b>Saved & applications</b>\n<i>Your academic application tracker</i>\n\n' +
      `🎓 ${available.length} matching · ✅ ${rows.filter(r => open(r) && marks.get(r.url_hash) === "valid").length} saved · ` +
      `📝 ${rows.filter(r => marks.get(r.url_hash) === "applied").length} applied\n\n` +
      'Use Saved, Applied or Hidden to review marked listings.\n' +
      'Career listings appear in My matches, but do not have tracking receipts yet.\n' +
      'Search: <code>/search economics London</code>.\n\n' +
      `Listings updated: ${esc((await this.ctx.storage.get("snapshot_at")) || "Waiting for first sync")}`, reply_markup: menu()};
    if (kind === "more") return {text: '⚙️ <b>More options</b>\n\n' +
      'View recent or hidden positions, or open help.', reply_markup: moreMenu()};
    if (kind === "help" || (kind === "search" && !query)) return {text:
      '🎓 <b>Collegeum bot</b>\n\n/menu · /positions · /saved · /applied · /hidden\n' +
      '/new: added this week · /closing: deadlines within 7 days\n' +
      '🔎 <code>/search economics London</code>: all words must match.\n\n' +
      'Save a query with <code>/savesearch name economics London</code>. Use /searches to manage it.\n' +
      '✅ Save · ❌ Hide · 📝 Applied. Tap again to undo.\n' +
      'Applied, Hidden and /favorites have a Hide past deadline switch.\n' +
      '/positions shows My matches across selected academic and career roles.\n' +
      'Replies use the latest uploaded snapshot. Check the original advert before applying.', reply_markup: menu()};
    const hidePast = PAST_VIEWS.has(kind) && chatId !== null &&
      Boolean(await this.ctx.storage.get(`hide_past:${chatId}`));
    const selected = ownerAcademicRows(kind, rows, marks, member, now, query, hidePast);
    const hiddenCount = hidePast
      ? ownerAcademicRows(kind, rows, marks, member, now, query).length - selected.length : 0;
    const count = Math.max(1, Math.ceil(selected.length / size));
    page = Math.min(Math.max(0, page), count - 1);
    const chunk = selected.slice(page * size, page * size + size);
    const labels = {valid: "Saved", applied: "Applications", hidden: "Hidden", new: "New academic matches", closing: "Academic matches closing soon", search: `Search my academic matches: ${query}`};
    // Compact twelve-item pages to avoid exceeding Telegram's text limit.
    const limits = size === 12
      ? {title: 68, institution: 48, location: 50, deadline: 42}
      : {title: 110, institution: 90, location: 90, deadline: 70};
    const blocks = chunk.map((r, i) => `<b>${page * size + i + 1}. ${esc(r.title.slice(0, limits.title))}</b>\n` +
      `🏛 ${esc(r.institution.slice(0, limits.institution))} · ${esc([r.city, r.country].filter(Boolean).join(", ").slice(0, limits.location) || "Location unstated")}\n` +
      `⏳ ${esc(r.deadline ? r.deadline.slice(0, 10) : r.deadline_note?.slice(0, limits.deadline) || "Deadline unstated")} · <a href="${esc(safeUrl(r.apply_url))}">Open advert</a>` +
      unseenNote(r, now, false));
    const buttons = chunk.map((r, i) => [
      {text: `↗ ${page * size + i + 1} Details`, callback_data: `detail|${r.url_hash.slice(0, 16)}|${kind}|${page}`},
      ...this.feedback(r, marks.get(r.url_hash), page * size + i + 1, `${kind}|${page}`, 'qf'),
    ]);
    const navigation = [];
    if (page) navigation.push(nav("← Previous", kind, page - 1));
    navigation.push(nav("⌂ Home", "menu"));
    if (page + 1 < count) navigation.push(nav("Next →", kind, page + 1));
    buttons.push(navigation);
    if (PAST_VIEWS.has(kind)) buttons.push([pastToggle(hidePast, `past|${hidePast ? 0 : 1}|${kind}`)]);
    if (TRACKED.some(([view]) => view === kind))
      buttons.push(TRACKED.map(([view, label]) => nav(`${view === kind ? '• ' : ''}${label}`, view)));
    else buttons.push([{text: 'Edit subscriptions', callback_data: 'sub:p:subscriptions'}]);
    return {text: `<b>${esc(labels[kind])} · ${selected.length}</b>\n\n` +
      (blocks.join("\n\n") || (kind === 'valid' ? 'No saved positions yet. Open a position and tap Save.' :
        kind === 'search' ? 'No matches. Try fewer words or a different location.' :
          'No matches in this view. Review your subscriptions or check again later.')) +
      (count > 1 ? `\n\nPage ${page + 1} of ${count}` : '') + hiddenNote(hiddenCount) +
      '\n\n<i>Snapshot only: current availability is not independently verified.</i>',
      reply_markup: {inline_keyboard: buttons}};
  }

  // "qf" taps come from a list and redraw it; "fb" taps redraw the detail card.
  feedback(row, status, number = "", origin = "", verb = "fb") {
    return [["v", "valid", "✅"], ["x", "invalid", "❌"], ["a", "applied", "📝"]].map(([code, st, icon]) =>
      ({text: `${st === status ? "• " : ""}${icon} ${number || ({valid: "Save", invalid: "Hide", applied: "Applied"})[st]}`,
        callback_data: `${verb}|${code}|${row.url_hash.slice(0, 16)}${origin ? `|${origin}` : ""}`}));
  }

  async postingNavigation(row, origin, message) {
    if (origin.length !== 2) return [];
    const [source, pageToken] = origin;
    const pageMatch = /^(\d{1,3})(d?)$/.exec(pageToken);
    if (!pageMatch || Number(pageMatch[1]) >= 500) return [];
    const member = await this.ctx.storage.get(`subscriber:${message.chat.id}`);
    const size = pageSize(await this.ctx.storage.get(`page_size:${message.chat.id}`));
    const {rows, marks} = await this.dataset();
    const originalMarks = new Map(marks), withCurrentMarks = new Map(marks);
    const now = Date.now();
    let currentRows, rowsWithCurrent;
    if (["7", "14", "30", "60", "90"].includes(source)) {
      const days = Number(source), sort = pageMatch[2] ? 'deadline' : 'recent';
      const careers = await this.ctx.storage.get('career_listings') || [];
      currentRows = browseMatchingListings(rows, careers, originalMarks, member, days, sort, now).matches;
      // A Hide/Applied tap removes a match; keep its detail positioned between
      // surviving neighbors without resurrecting any private saved mark.
      withCurrentMarks.delete(row.url_hash);
      rowsWithCurrent = browseMatchingListings(rows, careers, withCurrentMarks, member, days, sort, now).matches;
    } else if (VIEWS.has(source) && !pageMatch[2]) {
      const stored = source === 'search'
        ? await this.ctx.storage.get(`search:${message.chat.id}:${message.message_id}`) : null;
      const query = typeof stored === 'string' ? stored : stored?.query || '';
      if (source === 'search' && !query) return [];
      withCurrentMarks.set(row.url_hash, {
        valid: 'valid', applied: 'applied', hidden: 'invalid',
      }[source] || null);
      const hidePast = Boolean(await this.ctx.storage.get(`hide_past:${message.chat.id}`));
      currentRows = ownerAcademicRows(source, rows, originalMarks, member, now, query, hidePast);
      rowsWithCurrent = ownerAcademicRows(source, rows, withCurrentMarks, member, now, query, hidePast);
    } else return [];
    const isAcademic = r => !r.category && HASH.test(String(r.url_hash || ''));
    const index = rowsWithCurrent.findIndex(r => r.url_hash === row.url_hash && isAcademic(r));
    if (index < 0) return [];
    const neighbors = [];
    const labels = member?.language === 'fa'
      ? [[-1, '← قبلی'], [1, 'بعدی →']]
      : [[-1, '← Previous'], [1, 'Next →']];
    for (const [step, label] of labels) {
      for (let i = index + step; i >= 0 && i < rowsWithCurrent.length; i += step) {
        const neighbor = rowsWithCurrent[i];
        if (!isAcademic(neighbor)) continue;
        const liveIndex = currentRows.findIndex(r => r.url_hash === neighbor.url_hash);
        const page = Math.floor((liveIndex >= 0 ? liveIndex : i) / size);
        neighbors.push({text: label,
          callback_data: `detail|${neighbor.url_hash.slice(0, 16)}|${source}|${page}${pageMatch[2]}`});
        break;
      }
    }
    return neighbors;
  }

  favoriteKey(user, prefix) {
    if (!Number.isSafeInteger(user) || user <= 0 || !FAVORITE_PREFIX.test(prefix))
      throw new Error('invalid favorite identity');
    return `favorite:${user}:${prefix}`;
  }

  async saveFavorite(user, prefix) {
    const name = this.favoriteKey(user, prefix);
    return this.ctx.storage.transaction(async tx => {
      if (await tx.get(name)) return 'already';
      if ((await tx.list({prefix: `favorite:${user}:`})).size >= FAVORITE_LIMIT)
        return 'full';
      await tx.put(name, {saved_at: new Date().toISOString()});
      return 'saved';
    });
  }

  async removeFavorite(user, prefix) {
    await this.ctx.storage.delete(this.favoriteKey(user, prefix));
  }

  async favoriteRows(user, page = 0) {
    const values = [...(await this.ctx.storage.list({prefix:`favorite:${user}:`}))];
    values.sort((a,b) => (b[1]?.saved_at || '').localeCompare(a[1]?.saved_at || ''));
    const hidePast = Boolean(await this.ctx.storage.get(`hide_past:${user}`));
    const listingFor = async key => {
      const candidates = [...(await this.ctx.storage.list({prefix:`listing:${key.split(':').at(-1)}`})).values()];
      return candidates.length === 1 ? candidates[0] : null;
    };
    let visible = values;
    if (hidePast) {
      const now = Date.now();
      visible = [];
      for (const entry of values) {
        const listing = await listingFor(entry[0]);
        // A bookmark missing from the snapshot has no known deadline: keep it.
        if (!listing || openAcademicListing(listing, now)) visible.push(entry);
      }
    }
    const count = Math.max(1, Math.ceil(visible.length / 5));
    const actual = Math.min(page, count - 1);
    const entries = [];
    const buttons = [];
    for (const [key] of visible.slice(actual * 5, actual * 5 + 5)) {
      const prefix = key.split(':').at(-1);
      const listing = await listingFor(key);
      const n = actual * 5 + entries.length + 1;
      entries.push(listing
        ? `<b>${n}. ${esc(listing.title.slice(0, 150))}</b>\n🏛 ${esc(listing.institution.slice(0, 100))}\n${listing.closed_at || listing.expired_at ? '⚠️ Known closed/expired.' : 'ℹ️ Current availability is not independently verified.'}`
        : `<b>${n}. Saved position ${prefix}</b>\nℹ️ Details not in the latest bot snapshot.`);
      if (listing && safeUrl(listing.apply_url))
        entries[entries.length - 1] += `\n<a href="${esc(safeUrl(listing.apply_url))}">Open official advert ↗</a>`;
      const actions = [];
      if (listing && safeUrl(listing.apply_url))
        actions.push({text:`↗ ${n} Open advert`,url:safeUrl(listing.apply_url)});
      actions.push({text:`✕ ${n} Remove`,callback_data:`fav:remove:${prefix}:${actual}`});
      buttons.push(actions);
    }
    const navs = [];
    if (actual) navs.push({text:'← Previous',callback_data:`fav:page:${actual-1}`});
    if (actual + 1 < count) navs.push({text:'Next →',callback_data:`fav:page:${actual+1}`});
    if (navs.length) buttons.push(navs);
    buttons.push([{text:'⌂ Home',callback_data:'sub:p:home'}]);
    if (values.length) buttons.push([pastToggle(hidePast, `fav:past:${hidePast ? 0 : 1}`)]);
    const empty = values.length ? 'All your favorites are past their deadline or closed.'
      : 'No saved positions yet. Use 🔖 Save in bot on a channel post.';
    return {text:`🔖 <b>My favorites · ${visible.length}</b>\n\n${entries.join('\n\n') || empty}${hiddenNote(values.length - visible.length)}`,
      parse_mode:'HTML', reply_markup:{inline_keyboard:buttons}};
  }

  async favoriteCommand(message, updateKey, prefix = null) {
    const id = message.chat.id;
    let reply;
    if (prefix) {
      const status = await this.saveFavorite(id, prefix);
      reply = await this.favoriteRows(id);
      reply.text = status === 'full' ? 'Favorite limit reached (200). Remove one first.\n\n' + reply.text
        : status === 'already' ? 'Already saved.\n\n' + reply.text
        : '✅ Saved in your private favorites.\n\n' + reply.text;
    } else reply = await this.favoriteRows(id);
    await this.deliver(updateKey,'sendMessage',{chat_id:id,...reply,link_preview_options:{is_disabled:true}});
  }

  async favoriteCallback(callback, updateKey) {
    const message = callback.message;
    const parts = String(callback.data || '').split(':');
    if (parts[1] === 'save' && parts.length === 3) {
      // Channel messages belong to a public chat. Save only to the identity
      // Telegram supplies in callback.from, never to the channel's identity.
      const user = callback.from?.id;
      if (message.chat?.type !== 'channel' ||
          !Number.isSafeInteger(user) || user <= 0 ||
          !FAVORITE_PREFIX.test(parts[2])) return;
      let status = 'already';
      await this.ctx.storage.transaction(async tx => {
        const claim = await tx.get(updateKey) || {};
        if (claim.favorite_mutation_applied) return;
        const key = this.favoriteKey(user, parts[2]);
        if (!await tx.get(key)) {
          const saved = await tx.list({prefix: `favorite:${user}:`});
          if (saved.size >= FAVORITE_LIMIT) status = 'full';
          else {
            await tx.put(key, {saved_at: new Date().toISOString()});
            status = 'saved';
          }
        }
        await tx.put(updateKey, {...claim, favorite_mutation_applied:true});
      });
      await this.deliver(updateKey,'answerCallbackQuery',{
        callback_query_id: callback.id,
        text: status === 'saved' ? '🔖 Saved to your favorites.' :
          status === 'full' ? 'Favorites limit reached (200).' : 'Already saved.',
      });
      return;
    }
    const id = message.chat.id;
    if (parts[0] !== 'fav' || ![3, 4].includes(parts.length)) return;
    if (parts[1] === 'past') {
      // The tap carries the wanted value, so a retried update cannot flip it back.
      if (parts.length !== 3 || !/^[01]$/.test(parts[2])) return;
      await this.ctx.storage.put(`hide_past:${id}`, parts[2] === '1');
    } else if (parts[1] === 'remove') {
      if (!FAVORITE_PREFIX.test(parts[2]) ||
          (parts.length === 4 && !/^\d{1,3}$/.test(parts[3]))) return;
      await this.ctx.storage.transaction(async tx => {
        const claim = await tx.get(updateKey) || {};
        if (claim.favorite_mutation_applied) return;
        await tx.delete(this.favoriteKey(id, parts[2]));
        // Recovering a failed reply must not delete a newly re-saved favorite.
        await tx.put(updateKey, {...claim, favorite_mutation_applied:true});
      });
    } else if (parts[1] === 'delete' && parts[2] === 'yes' && parts.length === 3) {
      await this.ctx.storage.transaction(async tx => {
        const claim = await tx.get(updateKey) || {};
        if (claim.favorite_mutation_applied) return;
        const all = await tx.list({prefix:`favorite:${id}:`});
        for (const key of all.keys()) await tx.delete(key);
        if (await tx.get(`subscriber:${id}`)) await tx.put(`subscriber:${id}`,null);
        await tx.delete(`delivery_block:${id}`);
        await tx.delete(`page_size:${id}`);
        await tx.delete(`hide_past:${id}`);
        await tx.delete(`match_window:${id}`);
        const epochKey = `search_epoch:${id}`;
        await tx.put(epochKey, (await tx.get(epochKey) || 0) + 1);
        await tx.delete(`saved_searches:${id}`);
        for (const key of (await tx.list({prefix:`search:${id}:`})).keys()) await tx.delete(key);
        await tx.put(updateKey, {...claim, favorite_mutation_applied:true});
      });
    } else if (parts[1] !== 'page' || parts.length !== 3 ||
               !/^\d{1,3}$/.test(parts[2])) return;
    const page = parts[1] === 'page' ? Number(parts[2]) :
      parts.length === 4 ? Number(parts[3]) : 0;
    const content = await this.favoriteRows(id, page);
    try {await this.api('answerCallbackQuery',{callback_query_id:callback.id});} catch {}
    await this.deliver(updateKey,'editMessageText',{chat_id:id,message_id:message.message_id,
      ...content,link_preview_options:{is_disabled:true}});
  }

  async savedSearch(kind, words, id, updateKey) {
    const key = `saved_searches:${id}`;
    const name = (words[0] || '').toLowerCase();
    const query = words.slice(1).join(' ');
    const usage = 'Use /savesearch name keywords, /runsearch name or /dropsearch name. ' +
      'Names use 1–24 letters, numbers or hyphens. Queries have a 160 character limit.';
    const result = await this.ctx.storage.transaction(async tx => {
      const claim = await tx.get(updateKey) || {};
      if ((claim.searchEpoch || 0) !== (await tx.get(`search_epoch:${id}`) || 0))
        return {text:'Search expired.'};
      if (claim.searchResult) return claim.searchResult;
      const saved = new Map(await tx.get(key) || []);
      let result = {text:usage};
      if (kind === 'searches') {
        result = {text:[...saved.keys()].map(n => `/runsearch ${n} · /dropsearch ${n}`)
          .concat(usage).join('\n')};
      } else if (/^[a-z0-9-]{1,24}$/.test(name)) {
        if (kind === 'savesearch' && query && query.length <= 160) {
          if (!saved.has(name) && saved.size >= 10) result = {text:'Remove a search first (limit 10).'};
          else {
            saved.set(name, query);
            await tx.put(key,[...saved]);
            result = {text:`Saved. Use /runsearch ${name} to refresh results.`};
          }
        } else if (kind === 'dropsearch' && !query) {
          saved.delete(name);
          if (saved.size) await tx.put(key,[...saved]); else await tx.delete(key);
          result = {text:'Search removed.'};
        } else if (kind === 'runsearch' && !query) {
          result = saved.has(name) ? {query:saved.get(name)} : {text:'Unknown search. Use /searches.'};
        }
      }
      await tx.put(updateKey,{...claim,searchResult:result});
      return result;
    });
    if (result.query) {
      const content = await this.render('search',0,result.query,id);
      await this.deliver(updateKey,'sendMessage',{chat_id:id,...content,parse_mode:'HTML',
        link_preview_options:{is_disabled:true}},result.query);
    } else await this.deliver(updateKey,'sendMessage',{chat_id:id,text:result.text});
  }

  async command(message, owner = true, admission = {}, updateKey) {
    const [word, ...words] = String(message.text || "/menu").trim().split(/\s+/);
    const aliases = {start: "menu", home: "menu", saved: "valid", interested: "valid"};
    let kind = word.replace(/^\//, "").split("@")[0].toLowerCase();
    const favoriteStart = kind === 'start' && words.length === 1 &&
      /^f_[a-f0-9]{16}$/.test(words[0]) ? words[0].slice(2) : null;
    if (kind === 'delete') {
      await this.deliver(updateKey,'sendMessage',{chat_id:message.chat.id,
        text:'Delete all your private favorites, saved searches and active subscription data?',
        reply_markup:{inline_keyboard:[[{
          text:'Confirm delete my data',callback_data:'fav:delete:yes'
        }]]}});
      return;
    }
    if (favoriteStart || ['favorites','bookmarks'].includes(kind) || (!owner && kind === 'saved')) {
      await this.favoriteCommand(message,updateKey,favoriteStart);
      return;
    }
    if ((subscriberCommand(kind) && (kind !== 'start' || !owner)) ||
        (!owner && ['help', 'more', 'menu', 'home'].includes(kind))) {
      await subscriberUpdate(this,message,null,updateKey);
      return;
    }
    kind = aliases[kind] || kind;
    const naturalQuestion = !word.startsWith('/') && kind !== 'ask' && !VIEWS.has(kind) && !['menu','help','more','tracking'].includes(kind);
    if (kind === 'forget') {
      await this.ctx.storage.transaction(async tx => {
        const claim = await tx.get(updateKey) || {};
        if (claim.forgotten) return;
        // Fence the durable inbox too. A queued alarm or a slow provider may
        // finish after this update, even after the Worker has restarted.
        for (const [key, pending] of await tx.list({prefix:'update:'})) {
          const request = pending.update?.message;
          if (request?.chat?.id === message.chat.id && aiQuestion(request) !== null)
            await tx.put(key, {...pending, contextCancelled:true});
        }
        await tx.delete(`query:${message.chat.id}`);
        await tx.put(updateKey,{...claim,forgotten:true});
      });
      await this.deliver(updateKey,'sendMessage', {chat_id:message.chat.id, text:'Your AI follow-up context is cleared. Rate limits still apply.'});
      return;
    }
    if (kind === 'ask' || naturalQuestion) {
      const question = naturalQuestion ? String(message.text || '') : words.join(' ');
      const text = this.env.AI_ENABLED === 'false'
        ? 'Database chat is currently disabled.'
        : !owner && this.env.PUBLIC_AI_ENABLED !== 'true'
          ? 'Database chat is currently available to the configured owners.'
          : admission.limited || await ask(this,question,message.chat.id,owner,
            admission.admitted && Boolean(question.trim()) && question.length <= 1000,updateKey);
      await this.deliver(updateKey,'sendMessage', {chat_id:message.chat.id,text,parse_mode:'HTML',
        ...(owner ? {reply_markup:menu()} : {}),link_preview_options:{is_disabled:true}});
      return;
    }
    if (!owner) {
      await this.deliver(updateKey,'sendMessage',{chat_id:message.chat.id,text:'Ask about stored research vacancies with /ask. Public users can ask 3 questions per minute, within a shared hourly cap. Personal tracking is private to the owners.'});
      return;
    }
    if (['savesearch','searches','runsearch','dropsearch'].includes(kind)) {
      if (message.chat.type !== 'private' || message.from?.id !== message.chat.id) return;
      return this.savedSearch(kind,words,message.chat.id,updateKey);
    }
    if (!VIEWS.has(kind) && !["menu", "help", "more", "tracking"].includes(kind)) kind = "help";
    const query = kind === "search" ? words.join(" ").slice(0, 160) : "";
    const content = await this.render(kind, 0, query, message.chat.id);
    await this.deliver(updateKey,"sendMessage", {chat_id: message.chat.id, ...content, parse_mode: "HTML",
      link_preview_options: {is_disabled: true}},query);
  }

  async callback(callback,updateKey) {
    if (String(callback.data || '').startsWith('fav:'))
      return this.favoriteCallback(callback,updateKey);
    const parts = String(callback.data || "").split("|");
    const message = callback.message;
    // Older Telegram messages may still contain academic-only view|positions|N
    // buttons. Preserve their page number and show the unified My matches view.

    if (parts[0] === "view" && parts[1] === "positions" && parts.length === 3 &&
        /^\d{1,6}$/.test(parts[2])) {
      const page = Math.min(Number(parts[2]), 499);
      return subscriberUpdate(this, message, {...callback, data: `sub:p:latest:${page}`}, updateKey);
    }
    const quick = parts[0] === "qf" && parts.length === 5 && VIEWS.has(parts[3]) &&
      /^\d{1,3}$/.test(parts[4]);
    const answer = async text => {
      try { await this.api("answerCallbackQuery", {callback_query_id: callback.id, ...(text ? {text} : {})}); }
      catch { /* stale toast */ }
    };
    // A list tap is answered after the mark is stored, so the toast is true.
    if (!quick) await answer();
    let content;
    if (parts[0] === "view" && parts.length === 3 && /^\d{1,6}$/.test(parts[2])) {
      const kind = parts[1];
      if (!VIEWS.has(kind) && !["menu", "help", "more", "tracking"].includes(kind)) return;
      const storedSearch=kind==='search'?await this.ctx.storage.get(`search:${message.chat.id}:${message.message_id}`):null;
      const query=typeof storedSearch==='string'?storedSearch:storedSearch?.query||'';
      content = await this.render(kind, Number(parts[2]), query, message.chat.id);
    } else if (parts[0] === "past" && parts.length === 3 && /^[01]$/.test(parts[1]) &&
               PAST_VIEWS.has(parts[2])) {
      await this.ctx.storage.put(`hide_past:${message.chat.id}`, parts[1] === "1");
      content = await this.render(parts[2], 0, "", message.chat.id);
    } else if (quick || (parts[0] === "fb" && [3, 5].includes(parts.length)) ||
               (parts[0] === "detail" && [2, 4].includes(parts.length))) {
      const marking = quick || parts[0] === "fb";
      const prefix = marking ? parts[2] : parts[1];
      if (!/^[a-f0-9]{16}$/.test(prefix)) return;
      // Navigation context lives in callback data, not in subscriber preferences.
      const origin = parts.slice(marking ? 3 : 2);
      let back = {text: "← My matches", callback_data: "sub:p:latest"};
      if (origin.length === 2) {
        const [source, index] = origin;
        const page = /^(\d{1,3})(d?)$/.exec(index);
        if (!page || Number(page[1]) >= 500) return;
        const pageIndex = Number(page[1]), sortSuffix = page[2] ? ":d" : "";
        if (["7", "14", "30", "60", "90"].includes(source))
          back = {text: "← My matches", callback_data: `sub:p:latest:${source}:${pageIndex}${sortSuffix}`};
        else if (VIEWS.has(source) && !sortSuffix)
          back = {text: "← Previous view", callback_data: `view|${source}|${pageIndex}`};
        else return;
      }
      const context = origin.length ? `${origin[0]}|${origin[1]}` : "";
      const matches = [...(await this.ctx.storage.list({prefix: `listing:${prefix}`})).values()];
      if (matches.length !== 1) {
        if (quick) await answer('This listing is no longer available. Open the list again.');
        return;
      }
      const row = matches[0];
      if (marking) {
        const status = ({v: "valid", x: "invalid", a: "applied"})[parts[1]];
        if (!status) return;
        await this.ctx.storage.transaction(async tx => {
          const claim=await tx.get(updateKey);
          if(claim?.feedback_applied)return;
          const previous = await tx.get(`mark:${row.url_hash}`);
          await tx.put(`mark:${row.url_hash}`, {status: previous?.status === status ? null : status,
            at: new Date().toISOString(), title: row.title, institution: row.institution, url: row.apply_url});
          await tx.put(updateKey,{...claim,feedback_applied:true});
        });
      }
      if (quick) {
        const stored = (await this.ctx.storage.get(`mark:${row.url_hash}`))?.status;
        await answer(MARK_TOASTS[stored] || 'Mark removed');
        const search = parts[3] === 'search'
          ? await this.ctx.storage.get(`search:${message.chat.id}:${message.message_id}`) : null;
        const query = typeof search === 'string' ? search : search?.query || '';
        content = await this.render(parts[3], Number(parts[4]), query, message.chat.id);
        await this.deliver(updateKey,"editMessageText", {chat_id: message.chat.id, message_id: message.message_id,
          ...content, parse_mode: "HTML", link_preview_options: {is_disabled: true}});
        return;
      }
      const mark = await this.ctx.storage.get(`mark:${row.url_hash}`);
      const neighboring = await this.postingNavigation(row, origin, message);
      content = {text: `<b>${esc(row.title.slice(0, 200))}</b>\n🏛 ${esc(row.institution.slice(0, 180))}\n` +
        `${esc([row.city, row.country].filter(Boolean).join(", ").slice(0, 180))}\n\n` +
        `⏳ ${esc(row.deadline?.slice(0, 10) || row.deadline_note?.slice(0, 200) || "Deadline unstated")}` +
        `${unseenNote(row, Date.now(), false)}\n` +
        `${esc(row.summary?.slice(0, 900) || "See the original advert for requirements.")}\n\n` +
        `Visa: ${esc(row.visa_note?.slice(0, 300) || "Unstated; check advert")}\n` +
        (row.closed_at || row.expired_at ? "⚠️ This advert is now closed.\n" :
           "ℹ️ Current availability is not independently verified.\n") +
        `<a href="${esc(safeUrl(row.apply_url))}">Open official advert ↗</a>`,
        reply_markup: {inline_keyboard: [[{text: "Open advert ↗", url: safeUrl(row.apply_url)}],
          this.feedback(row, mark?.status, "", context),
          ...(neighboring.length ? [neighboring] : []),
          [back, nav("⌂ Home", "menu")]]}};
    } else return;
    await this.deliver(updateKey,"editMessageText", {chat_id: message.chat.id, message_id: message.message_id,
      ...content, parse_mode: "HTML", link_preview_options: {is_disabled: true}});
  }
}
