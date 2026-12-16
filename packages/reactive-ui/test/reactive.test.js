import test from 'node:test';
import assert from 'node:assert/strict';
import { signal } from '../signal.js';
import { bind } from '../bind.js';

test('delivers the current value immediately and skips unchanged values', () => {
    const count = signal(0);
    const seen = [];
    count.subscribe(value => seen.push(value));
    count.set(1);
    count.set(1);
    assert.equal(count.get(), 1);
    assert.deepEqual(seen, [0, 1]);
});

test('each subscription owns its cleanup even with the same callback', () => {
    const count = signal(0);
    const seen = [];
    const record = value => seen.push(value);
    const stop = count.subscribe(record);
    count.subscribe(record);
    stop();
    stop();
    count.set(1);
    assert.deepEqual(seen, [0, 0, 1]);
});

test('a nested update cannot overwrite a newer value with an older one', () => {
    const count = signal(0);
    count.subscribe(value => {
        if (value === 1) count.set(2);
    });
    const seen = [];
    count.subscribe(value => seen.push(value));
    count.set(1);
    assert.deepEqual(seen, [0, 2]);
});

test('a failed initial subscription leaves no listener behind', () => {
    const count = signal(0);
    assert.throws(() => count.subscribe(() => { throw Error('failed'); }), /failed/);
    count.set(1);
});

test('bindings initialize, update and detach independently', () => {
    const count = signal(1);
    const meter = {};
    const label = {};
    const detach = bind(meter, 'value', count);
    bind(label, 'textContent', count, n => String(n));
    assert.equal(meter.value, 1);
    count.set(2);
    assert.equal(meter.value, 2);
    detach();
    count.set(3);
    assert.equal(meter.value, 2);
    assert.equal(label.textContent, '3');
});
