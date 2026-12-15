const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');

const stretch = runInNewContext(readFileSync(join(__dirname, '../voiceu/listen.js'), 'utf8')
  + '\nstretchNarration');
const context = {
  createBuffer(channels, length, sampleRate) {
    const samples = new Float32Array(length);
    return {sampleRate, length, getChannelData: () => samples};
  }
};

test('playback speed changes duration and preserves a 200 Hz tone', () => {
  const rate = 48000;
  const input = context.createBuffer(1, rate, rate);
  const tone = input.getChannelData(0);
  for (let i = 0; i < tone.length; i++) tone[i] = Math.sin(2 * Math.PI * 200 * i / rate);
  assert.equal(stretch(context, input, 1), input);
  for (let step = 5; step <= 20; step++) {
    const speed = step / 10;
    const result = stretch(context, input, speed).getChannelData(0);
    assert.equal(result.length, Math.round(rate / speed));
    let cycles = 0;
    for (let i = 1; i < result.length; i++) {
      if (result[i - 1] <= 0 && result[i] > 0) cycles++;
    }
    const hz = cycles * rate / result.length;
    assert.ok(Math.abs(hz - 200) < 3, speed + '× produced ' + hz + ' Hz');
  }
});

test('short and silent clips stay finite', () => {
  for (const size of [1, 480, 641, 8000]) {
    const input = context.createBuffer(1, size, 16000);
    for (const speed of [0.5, 0.9, 1.1, 2]) {
      assert.ok(stretch(context, input, speed).getChannelData(0).every(v => v === 0));
    }
  }
});
