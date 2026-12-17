import test from 'node:test';
import assert from 'node:assert/strict';
import { bookPages, highlightLines } from '../packages/training/reader.js';

test('PDF page numbers survive empty pages and long text', () => {
    const pages = [{title: 'Page 1', text: ''}, {title: 'Page 2', text: 'More words. '.repeat(300)}];
    assert.deepEqual(bookPages(pages), pages);
});

test('EPUB pages preserve words and start new chapters on a new page', () => {
    const paragraph = 'A quiet morning on the river. '.repeat(40).trim();
    const chapter = {title: '1 · Morning', text: paragraph + '\n\n' + 'More words. '.repeat(400).trim()};
    const last = {title: '2 · Evening', text: 'The end.'};
    const pages = bookPages([chapter, last]);
    assert.equal(pages[0].text, paragraph);
    assert.deepEqual(pages.at(-1), last);
    assert.deepEqual(pages.slice(0, -1).flatMap(page => page.text.split(/\s+/)), chapter.text.split(/\s+/));
});

test('highlights join nearby words while respecting lines and columns', () => {
    const boxes = [[1, 2, 15, 12], [18, 2, 28, 12], [70, 2, 90, 12], [1, 15, 20, 25]];
    assert.deepEqual(highlightLines(boxes), [[1, 2, 28, 12], boxes[2], boxes[3]]);
    assert.equal(boxes[0][2], 15);
});

import { BookPlayback } from '../packages/training/book-playback.js';

test('seeking across clips while paused updates the highlight and clamps to available audio', () => {
    const player = new BookPlayback();
    player.clips = [{data: [0], start: 0, end: 7}, {data: [1], start: 7, end: 15}];
    const pages = [];
    player.showClip = ([page]) => pages.push(page);
    player.report = () => {};
    player.currentTime = 2;
    player.currentTime += 10;
    assert.equal(player.currentTime, 12);
    player.playbackRate = 2;
    assert.equal(player.currentTime, 12);
    assert.equal(player.paused, true);
    player.currentTime += 10;
    assert.equal(player.currentTime, 15);
    player.currentTime -= 10;
    player.currentTime -= 10;
    assert.equal(player.currentTime, 0);
    assert.deepEqual(pages, [0, 1, 0]);
});

test('pause holds the original narration time when the audio clock advances', () => {
    const player = new BookPlayback();
    player.context = {currentTime: 4};
    player.clips = [{data: [0], start: 0, end: 14}];
    player.showClip = player.report = () => {};
    player.playbackRate = 1.5;
    player.schedule = () => {
        player.sources.add({stop() {}});
        player.scheduled = 14;
    };
    player.play();
    player.context.currentTime += 2;
    player.pause();
    player.context.currentTime += 3;
    assert.equal(player.currentTime, 3);
    player.play();
    player.context.currentTime += 2;
    assert.equal(player.currentTime, 6);
    player.pause();
});


test('stopping generation retains the final published clips for replay', async () => {
    const player = new BookPlayback();
    const context = {currentTime: 0, createGain: () => ({connect() {}, gain: {}}), close() {}};
    const job = {id: 'reading', status: 'stopped', clips: [[0, 3], [1, 4]]};
    const session = {context, job, signal: new AbortController().signal};
    await player.run(session, () => {}, () => {}, assert.fail);
    assert.equal(player.duration, 7);
    assert.equal(player.paused, true);
    player.schedule = () => {
        player.sources.add({stop() {}});
        player.scheduled = player.duration;
    };
    player.currentTime = 7;
    player.play();
    assert.equal(player.currentTime, 0);
    player.currentTime = 4;
    assert.equal(player.active.data[0], 1);
    player.clear();
    assert.equal(player.clips.length, 0);
});
