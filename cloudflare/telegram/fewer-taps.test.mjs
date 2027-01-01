import assert from 'node:assert/strict';
import test from 'node:test';
import {TelegramBot} from './worker.mjs';

class Storage {
  values = new Map();
  async get(key) { return structuredClone(this.values.get(key)); }
  async put(key, value) { this.values.set(key, structuredClone(value)); }
  async delete(keys) { for (const key of Array.isArray(keys) ? keys : [keys]) this.values.delete(key); }
  async list({prefix} = {}) {
    return new Map([...this.values].filter(([key]) => !prefix || key.startsWith(prefix)));
  }
  async transaction(fn) { return fn(this); }
}
const HASH = 'a'.repeat(16);
const makeBot = async () => {
  const bot = new TelegramBot({storage: new Storage()}, {
    OWNER_IDS: '42', TELEGRAM_BOT_TOKEN: 'test', WEBHOOK_SECRET: 'test', SYNC_TOKEN: 'test'});
  bot.calls = [];
  bot.api = async (method, payload) => { bot.calls.push({method, payload}); return {message_id: 900}; };
  await bot.ctx.storage.put('subscribers_initialized', true);
  await bot.ctx.storage.put('listing:' + HASH.padEnd(64, '0'), {url_hash: HASH.padEnd(64, '0'),
    title: 'Openrole', institution: 'Example University', apply_url: 'https://example.org/a',
    kind: 'predoc', deadline: '2999-01-01', first_seen_at: new Date().toISOString()});
  await bot.ctx.storage.put('subscriber:42', {topics: {predoc: new Date().toISOString()}, scopes: {},
    paused: false, language: 'en'});
  return bot;
};
let updateId = 0;
const tap = async (bot, id, data) => {
  const message = {chat: {id, type: 'private'}, message_id: 77};
  const update = {update_id: ++updateId, callback_query: {id: String(updateId), from: {id}, message, data}};
  bot.calls = [];
  assert.equal((await bot.processUpdate(update, update.callback_query, message, id === 42)).status, 200);
  return {screen: bot.calls.find(c => c.method === 'editMessageText')?.payload,
    toast: bot.calls.find(c => c.method === 'answerCallbackQuery')?.payload.text};
};
const actions = reply => reply.reply_markup.inline_keyboard.flat().map(b => b.callback_data);

test('home opens saved lists and favorites in one tap', async () => {
  const bot = await makeBot();
  const owner = actions((await tap(bot, 42, 'sub:p:home')).screen);
  for (const data of ['view|valid|0', 'view|applied|0', 'fav:page:0']) assert.ok(owner.includes(data), data);
  const visitor = actions((await tap(bot, 997, 'sub:p:home')).screen);
  assert.ok(visitor.includes('fav:page:0'));
  assert.ok(!visitor.some(data => data.startsWith('view|')));
  assert.ok(actions((await tap(bot, 997, 'fav:page:0')).screen).includes('sub:p:home'));
});

test('marking from a list stays on the list and confirms the change', async () => {
  const bot = await makeBot();
  const list = (await tap(bot, 42, 'view|new|0')).screen;
  assert.ok(actions(list).includes(`qf|v|${HASH}|new|0`));
  const saved = await tap(bot, 42, `qf|v|${HASH}|new|0`);
  assert.match(saved.screen.text, /New academic matches/);
  assert.equal(saved.toast, '✅ Saved');
  const hidden = await tap(bot, 42, `qf|x|${HASH}|new|0`);
  assert.equal(hidden.toast, '❌ Hidden');
  assert.doesNotMatch(hidden.screen.text, /Openrole/);
});

test('saved, applied and hidden lists switch between each other', async () => {
  const bot = await makeBot();
  const saved = actions((await tap(bot, 42, 'view|valid|0')).screen);
  for (const data of ['view|applied|0', 'view|hidden|0']) assert.ok(saved.includes(data), data);
  assert.ok(!saved.includes('sub:p:display'));
});
