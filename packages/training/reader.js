import { BookPlayback } from './book-playback.js';
import * as engine from './engine.js';

const el = id => document.getElementById(id);

// Keep PDF page boundaries. Reflow long EPUB chapters at natural breaks.
export function bookPages(sections) {
    return sections.flatMap(({title, text}) => {
        if (/^Page \d+$/.test(title)) return [{title, text}];
        const pages = [];
        while (text.length > 1800) {
            const chunk = text.slice(0, 1800);
            const end = ['\n\n', '. ', ' '].map(mark => chunk.lastIndexOf(mark) + 1)
                .find(index => index >= 900) || 1800;
            pages.push({title, text: text.slice(0, end).trim()});
            text = text.slice(end).trimStart();
        }
        if (text) pages.push({title, text});
        return pages;
    });
}

// Join adjacent words without painting across columns or illustrations.
export function highlightLines(boxes) {
    const lines = [];
    for (const [x, y, right, bottom] of boxes) {
        const last = lines.at(-1);
        const height = bottom - y;
        if (last && Math.abs(y - last[1]) < height * .2 && Math.abs(x - last[2]) < height * .6) {
            last[2] = right;
            last[3] = Math.max(last[3], bottom);
        } else lines.push([x, y, right, bottom]);
    }
    return lines;
}

export function setupReader(lockMode) {
    const file = el('book-file'), open = el('book-open'), voice = el('book-voice');
    const page = el('book-page'), text = el('book-text'), status = el('book-status');
    const prev = el('book-prev'), next = el('book-next');
    const read = el('book-read'), stop = el('book-stop');
    const playback = new BookPlayback();
    const save = el('book-save'), saved = el('book-saved');
    let saving = false;
    playback.addEventListener('durationchange', controls);
    playback.addEventListener('play', controls);
    playback.addEventListener('pause', controls);
    customElements.whenDefined('ds-player').then(() => { el('book-player').media = playback; });
    const speed = el('book-speed');
    for (const rate of [0.5, 0.75, 1, 1.1, 1.25, 1.5, 1.75, 2]) {
        speed.add(new Option(rate + '×', rate, rate === 1, rate === 1));
    }
    speed.onchange = () => { playback.playbackRate = Number(speed.value); };
    let enlarged = false;
    let bookId, pages = [], current = 0, name = '', uploading = false, session, blocked = '';

    function controls() {
        const generating = session && !session.finished;
        const locked = uploading || !!generating || saving;
        save.disabled = saving || !playback.clips.length;
        open.disabled = locked;
        voice.disabled = locked || !voice.value;
        page.disabled = locked;
        prev.disabled = locked || current === 0;
        next.disabled = locked || current >= pages.length - 1;
        read.hidden = !!generating;
        stop.hidden = !generating;
        read.disabled = locked || !!blocked || !voice.value || !pages[current]?.text;
    }

    function highlight(start, end) {
        const sheet = text.querySelector('svg');
        const part = pages[current];
        if (!part) return;
        if (sheet) {
            sheet.querySelectorAll('rect').forEach(mark => mark.remove());
            if (start === undefined) return;
            for (const [x, y, right, bottom] of highlightLines(part.boxes.slice(start, end))) {
                const mark = document.createElementNS(sheet.namespaceURI, 'rect');
                mark.setAttribute('x', x);
                mark.setAttribute('y', y);
                mark.setAttribute('width', right - x);
                mark.setAttribute('height', bottom - y);
                sheet.append(mark);
            }
        } else if (part.text) {
            text.textContent = part.text;
            if (start === undefined) return;
            const words = [...part.text.matchAll(/\S+/g)];
            if (!words[start] || !words[end - 1]) return;
            const range = document.createRange();
            range.setStart(text.firstChild, words[start].index);
            range.setEnd(text.firstChild, words[end - 1].index + words[end - 1][0].length);
            range.surroundContents(document.createElement('mark'));
        }
        const first = text.querySelector('rect, mark');
        if (first) {
            const box = first.getBoundingClientRect();
            const view = text.getBoundingClientRect();
            if (box.top < view.top || box.bottom > view.bottom || box.left < view.left || box.right > view.right) {
                text.scrollBy(box.left - view.left - 24, box.top - view.top - 24);
            }
        }
    }

    function display(index) {
        current = index;
        page.value = index + 1;
        const content = pages[index].text;
        const fallback = content || 'Page unavailable. Try opening the book again.';
        if (bookId) {
            const {width, height} = pages[index];
            const sheet = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            sheet.setAttribute('viewBox', [0, 0, width, height].join(' '));
            sheet.setAttribute('role', 'img');
            sheet.setAttribute('aria-label', content || 'Illustration on page ' + page.value);
            const image = document.createElementNS(sheet.namespaceURI, 'image');
            image.setAttribute('width', width);
            image.setAttribute('height', height);
            image.setAttribute('href', '/api/book/page?' + new URLSearchParams({id: bookId, page: index}));
            sheet.append(image);
            const zoom = document.createElement('button');
            zoom.className = 'book-zoom';
            zoom.setAttribute('aria-label', 'Enlarge page');
            zoom.setAttribute('aria-pressed', String(enlarged));
            zoom.onclick = () => {
                enlarged = !enlarged;
                zoom.setAttribute('aria-pressed', String(enlarged));
                if (!enlarged) text.scrollTo(0, 0);
            };
            image.onerror = () => { if (text.contains(image)) text.textContent = fallback; };
            zoom.append(sheet);
            text.replaceChildren(zoom);
        } else text.textContent = fallback;
        text.scrollTo(0, 0);
        status.textContent = blocked || (!content ? 'This page has no readable text.'
            : !voice.value ? 'Train a voice with a saved speaker first.'
            : session && !playback.paused ? 'Reading page ' + page.value : 'Read aloud starts at the top of this page.');
        controls();
    }

    async function load() {
        try {
            const {adapters} = await engine.inventory();
            const models = engine.voiceModels(adapters.filter(item => item.hasVoice));
            const selected = voice.value;
            voice.replaceChildren(...models.map(item => engine.voiceOption(item.path)));
            if (models.some(item => item.path === selected)) voice.value = selected;
            if (!models.length) voice.add(new Option('No saved voices', ''));
            if (!session && !uploading) status.textContent = blocked || (models.length ? '' : 'Train a voice with a saved speaker first.');
        } catch (error) { status.textContent = error.message; }
        controls();
    }

    open.onclick = () => file.click();
    file.onchange = async () => {
        const book = file.files[0];
        if (!book) return;
        file.value = '';
        uploading = true;
        controls();
        status.textContent = 'Opening book…';
        try {
            if (book.size > 100 * 1024 * 1024) throw new Error('Choose a book up to 100 MB.');
            const result = await engine.openBook(book);
            discard();
            enlarged = false;
            bookId = result.id;
            pages = bookId ? result.pages : bookPages(result.pages);
            name = book.name.replace(/\.(pdf|epub)$/i, '');
            el('book-name').value = result.title || name;
            el('book-name').title = book.name;
            open.textContent = 'Change book';
            el('book-preview').hidden = false;
            page.max = pages.length;
            el('book-count').textContent = 'of ' + pages.length;
            display(0);
        } catch (error) { status.textContent = error.message; }
        finally { uploading = false; controls(); }
    };

    function browse(index) {
        playback.pause();
        playback.active = null;
        display(index);
    }
    prev.onclick = () => browse(current - 1);
    next.onclick = () => browse(current + 1);
    page.onchange = () => browse(page.value && page.validity.valid ? page.valueAsNumber - 1 : current);
    page.onkeydown = event => { if (event.key === 'Enter') page.blur(); };

    function discard() {
        session?.controller.abort();
        if (session?.context && !playback.context) session.context.close();
        playback.clear();
        session = null;
        saved.replaceChildren();
        highlight();
    }

    function finish(active, notice) {
        if (session !== active) return;
        active.finished = true;
        if (!playback.clips.length) discard();
        lockMode(false);
        status.textContent = notice;
        controls();
    }

    async function stopGeneration() {
        const active = session;
        if (!active || active.finished) return;
        active.stopping = true;
        stop.disabled = true;
        status.textContent = 'Stopping generation…';
        if (!active.job) return;
        try { await engine.stopJob(active.job.id); }
        catch (error) {
            if (active !== session || active.finished) return;
            active.stopping = false;
            status.textContent = error.message;
            stop.disabled = false;
        }
    }

    stop.onclick = stopGeneration;
    window.addEventListener('pagehide', () => {
        if (session && !session.finished) stopGeneration();
    });

    save.onclick = async () => {
        const count = playback.clips.length;
        if (!count || saving) return;
        saving = true;
        saved.textContent = 'Saving audio…';
        controls();
        try {
            const {file} = await engine.saveReading(playback.jobId, count);
            const link = document.createElement('a');
            link.download = file.split('/').at(-1);
            link.href = '/audio?' + new URLSearchParams({file});
            link.textContent = 'Download WAV';
            saved.replaceChildren('Saved to output/' + file + ' · ', link);
        } catch (error) { saved.textContent = error.message; }
        finally { saving = false; controls(); }
    };

    read.onclick = async () => {
        discard();
        const first = current;
        const remaining = pages.slice(first);
        const controller = new AbortController();
        const active = session = {controller, signal: controller.signal};
        lockMode(true);
        stop.disabled = false;
        controls();
        text.scrollTop = 0;
        el('book-preview').scrollIntoView({block: 'nearest'});
        status.textContent = 'Preparing the first passage…';
        try {
            const context = active.context = new AudioContext();
            await context.resume();
            if (active.stopping) return finish(active, 'Stopped before narration started.');
            active.job = await engine.listen({
                book: name, adapter: voice.value, highlight: true,
                sections: remaining.map(part => part.text), titles: remaining.map(part => part.title)
            });
            if (active.stopping) stopGeneration();
            const result = await playback.run(active, ([index, , start, end]) => {
                if (current !== first + index) display(first + index);
                highlight(start, end);
            }, (paused, waiting) => {
                if (active.stopping && !active.finished) return;
                const prefix = active.stopped ? 'Generation stopped. ' : '';
                const notice = prefix + (paused ? playback.currentTime >= playback.duration
                    ? 'Press Play to replay.' : 'Paused on page ' + page.value
                    : waiting ? 'Preparing narration…'
                    : 'Reading page ' + page.value + (active.finished ? '' : ' · Generating more audio…'));
                if (status.textContent !== notice) status.textContent = notice;
            }, error => { status.textContent = error.message; });
            active.stopped = result.status === 'stopped';
            finish(active, !result.clips.length ? 'No complete passages to play.'
                : active.stopped ? 'Generation stopped. Audio is ready to play or save.' : 'Audio ready.');
        } catch (error) {
            finish(active, error.message);
        }
    };

    return {
        load,
        pause() { playback.pause(); },
        block(reason) { blocked = reason; status.textContent = reason; controls(); },
        reconnect(job) {
            const active = session = {job, controller: new AbortController()};
            lockMode(true);
            stop.disabled = false;
            controls();
            status.textContent = 'A previous reading is still running. Stop it to open a book.';
            engine.follow(job, () => {}).catch(() => {}).finally(() => finish(active, 'Previous reading finished.'));
        }
    };
}
