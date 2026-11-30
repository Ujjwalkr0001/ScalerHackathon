const { test } = require('node:test');
const assert = require('node:assert/strict');
global.window = {};
let resolveDecode;
class FakeContext {
  constructor() { this.currentTime = 5; this.sources = []; }
  async resume() { this.resumed = true; }
  async decodeAudioData() { return new Promise(resolve => { resolveDecode = resolve; }); }
  createBufferSource() {
    const source = { connect() {}, disconnect() {}, stop() {}, start(...args) { this.startArgs = args; } };
    this.sources.push(source); return source;
  }
}
global.AudioContext = FakeContext;
require('../web/voice.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
test('waits for full decode and starts every reply from sample zero', async () => {
  const player = new window.AudioReplyPlayer();
  const playback = player.play(new ArrayBuffer(10));
  await settle();
  assert.equal(player.context.sources.length, 0);
  const buffer = { duration: 2.4 }; resolveDecode(buffer); await settle();
  const source = player.context.sources[0];
  assert.equal(source.buffer, buffer);
  assert.deepEqual(source.startArgs, [5.06, 0]);
  source.onended(); assert.equal(await playback, true);
});
test('a cancelled reply cannot start late or interrupt the next reply', async () => {
  const player = new window.AudioReplyPlayer();
  const old = player.play(new ArrayBuffer(10)); await settle();
  const oldDecode = resolveDecode;
  player.stop();
  oldDecode({ duration: 2 }); assert.equal(await old, false);
  assert.equal(player.context.sources.length, 0);
  const next = player.play(new ArrayBuffer(10)); await settle();
  resolveDecode({ duration: 1 }); await settle();
  assert.equal(player.context.sources.length, 1);
  player.stop(); assert.equal(await next, false);
});
