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
const OPEN = 'a'.repeat(16), PAST = 'b'.repeat(16), GONE = 'c'.repeat(16);
const row = (prefix, title, deadline) => ({url_hash: prefix.padEnd(64, '0'), title,
  institution: 'Example University', apply_url: 'https://example.org/' + title, deadline});
const makeBot = async () => {
  const bot = new TelegramBot({storage: new Storage()}, {
    OWNER_IDS: '42', TELEGRAM_BOT_TOKEN: 'test', WEBHOOK_SECRET: 'test', SYNC_TOKEN: 'test'});
  bot.calls = [];
  bot.api = async (method, payload) => { bot.calls.push({method, payload}); return {message_id: 900}; };
  for (const r of [row(OPEN, 'Openrole', '2999-01-01'), row(PAST, 'Pastrole', '2000-01-01')])
    await bot.ctx.storage.put('listing:' + r.url_hash, r);
  return bot;
};
let updateId = 0;
const tap = async (bot, id, data) => {
  const message = {chat: {id, type: 'private'}, message_id: 77};
  const update = {update_id: ++updateId, callback_query: {id: String(updateId), from: {id}, message, data}};
  const result = await bot.processUpdate(update, update.callback_query, message, id === 42);
  assert.equal(result.status, 200);
  return bot.calls.filter(c => c.payload.text).at(-1).payload;
};
const actions = reply => reply.reply_markup.inline_keyboard.flat().map(b => b.callback_data);

test('favorites can hide and show past-deadline positions without deleting them', async () => {
  const bot = await makeBot();
  for (const prefix of [OPEN, PAST, GONE])
    await bot.ctx.storage.put(`favorite:997:${prefix}`, {saved_at: '2026-01-01T00:00:00Z'});
  const before = await tap(bot, 997, 'fav:page:0');
  assert.match(before.text, /Pastrole/);
  assert.ok(actions(before).includes('fav:past:1'));

  const hidden = await tap(bot, 997, 'fav:past:1');
  assert.doesNotMatch(hidden.text, /Pastrole/);
  assert.match(hidden.text, /Openrole/);
  assert.match(hidden.text, new RegExp(GONE), 'unknown deadline stays visible');
  assert.match(hidden.text, /1 past deadline or closed hidden/);
  assert.equal((await bot.ctx.storage.list({prefix: 'favorite:997:'})).size, 3);

  const shown = await tap(bot, 997, 'fav:past:0');
  assert.match(shown.text, /Pastrole/);
});

test('owner applied and hidden views follow the same setting', async () => {
  const bot = await makeBot();
  for (const [status, view] of [['applied', 'applied'], ['invalid', 'hidden']]) {
    for (const prefix of [OPEN, PAST])
      await bot.ctx.storage.put('mark:' + prefix.padEnd(64, '0'), {status});
    const before = await tap(bot, 42, `view|${view}|0`);
    assert.match(before.text, /Pastrole/);
    assert.ok(actions(before).includes(`past|1|${view}`));
    const hidden = await tap(bot, 42, `past|1|${view}`);
    assert.doesNotMatch(hidden.text, /Pastrole/);
    assert.match(hidden.text, /Openrole/);
    assert.match(hidden.text, /1 past deadline or closed hidden/);
    await tap(bot, 42, `past|0|${view}`);
  }
});

test('deleting my data clears the setting', async () => {
  const bot = await makeBot();
  await bot.ctx.storage.put('hide_past:997', true);
  await tap(bot, 997, 'fav:delete:yes');
  assert.equal(await bot.ctx.storage.get('hide_past:997'), undefined);
});
