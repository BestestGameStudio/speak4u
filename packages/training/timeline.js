import { createBooth, createTakePlayback } from './booth.js';

const el = id => document.getElementById(id);
const ms = seconds => Math.round(seconds * 1000) / 1000;
const clamp = (n, low, high) => Math.max(low, Math.min(high, n));

function timecode(seconds) {
    const ticks = Math.round(seconds * 1000);
    return Math.floor(ticks / 60000) + ':' + ((ticks % 60000) / 1000).toFixed(3).padStart(6, '0');
}

export function createTimeline({ preview, playWindow, cancelSamplePlayback, projectId, originalOnly, edit, redraw }) {
    const view = el('timeline'), ruler = el('ruler'), lanes = el('lanes');
    const start = el('line-start'), end = el('line-end'), text = el('line-text');
    const speaker = el('line-speaker'), hint = el('timeline-hint');
    const lock = el('lock-timing');
    const lockedHelp = hint.textContent;
    const help = () => lock.ariaPressed === 'true' ? lockedHelp
        : 'Drag lines between speakers or along the track. Drag either edge to trim.';
    function lockTiming(value) {
        lock.ariaPressed = String(value);
        view.classList.toggle('timing-locked', value);
        start.readOnly = end.readOnly = el('timing-tools').disabled = value;
        hint.textContent = help();
    }
    lock.onclick = () => lockTiming(lock.ariaPressed !== 'true');
    lockTiming(true);
    const clips = new Map();
    let lines = [], selected, duration, zoom = 1, scale = 1, drag, tickStep;
    const head = el('playhead'), clock = el('timecode');
    const editorDisabled = () => el('dub-add-line').matches(':disabled');

    function seek(time) {
        cancelSamplePlayback();
        preview.pause();
        preview.currentTime = clamp(time, 0, duration);
        sync();
    }

    function sync() {
        const time = preview.currentTime;
        clock.textContent = timecode(time);
        const x = time * scale;
        head.style.transform = 'translateX(' + x + 'px)';
        if (!preview.paused && (x < view.scrollLeft || x > view.scrollLeft + view.clientWidth - ruler.offsetLeft)) {
            view.scrollLeft = x - view.clientWidth / 5;
        }
    }
    for (const event of ['seeking', 'pause', 'loadedmetadata']) preview.addEventListener(event, sync);
    let frame;
    function followPlayback() {
        sync();
        if (!preview.paused) frame = requestAnimationFrame(followPlayback);
    }
    preview.addEventListener('play', () => {
        cancelAnimationFrame(frame);
        followPlayback();
    });

    function layout() {
        if (!view.clientWidth || !duration) return;
        const visible = view.clientWidth - ruler.offsetLeft;
        const width = Math.max(visible, Math.min(visible * zoom, 8000000));
        scale = width / duration;
        el('tracks').style.width = width + ruler.offsetLeft + 'px';
        const unit = 88 / scale;
        const base = 10 ** Math.floor(Math.log10(unit));
        const step = [1, 2, 5, 10].find(n => n * base >= unit) * base;
        el('tracks').style.setProperty('--tick', step * scale + 'px');
        // Draw only the ruler labels near the visible window.
        tickStep = step;
        drawTicks();
        sync();
    }
    function drawTicks() {
        const step = tickStep;
        const first = Math.floor(view.scrollLeft / scale / step);
        const last = Math.ceil((view.scrollLeft + view.clientWidth) / scale / step);
        const ticks = [];
        for (let i = first; i <= last && i * step < duration; i++) {
            const tick = document.createElement('span');
            tick.style.left = i * step * scale + 'px';
            tick.textContent = timecode(i * step).replace(/\.000$/, '');
            ticks.push(tick);
        }
        ruler.replaceChildren(...ticks);
    }
    view.onscroll = () => { if (tickStep) drawTicks(); };
    new ResizeObserver(layout).observe(view);
    function setZoom(value) {
        zoom = clamp(value, 1, Math.max(1, duration * 2));
        layout();
        view.scrollLeft = preview.currentTime * scale - view.clientWidth / 2;
    }
    el('zoom-in').onclick = () => setZoom(zoom * 2);
    el('zoom-out').onclick = () => setZoom(zoom / 2);
    el('zoom-fit').onclick = () => setZoom(1);

    const isRecorded = line => !!line.take && line.useTake !== false;
    const playback = createTakePlayback(preview, originalOnly, el('preview-warning'));
    function refreshPlayback() {
        playback.setLines(projectId(), lines.filter(isRecorded));
    }
    function voiceChanged() {
        refreshPlayback();
        select(selected);
        position(selected);
        edit();
    }
    function recordingProblem(line) {
        const length = line.end - line.start;
        if (!(length > 0 && line.start >= 0 && line.end <= duration)) {
            return 'Fix this line’s start and end before recording.';
        }
        if (length > 300) return 'Split lines longer than five minutes before recording.';
    }
    const booth = createBooth(preview, projectId, voiceChanged, select, recordingProblem);
    el('line-record').onclick = () => {
        const problem = recordingProblem(selected);
        if (problem) {
            hint.textContent = problem;
            return;
        }
        cancelSamplePlayback();
        booth(lines, selected);
    };
    el('line-generated').onclick = () => {
        if (!isRecorded(selected)) return;
        selected.useTake = false;
        voiceChanged();
    };

    function position(line) {
        const clip = clips.get(line);
        const from = clamp(line.start || 0, 0, duration);
        const to = clamp(line.end || 0, from, duration);
        clip.style.left = 100 * from / duration + '%';
        clip.style.width = 100 * (to - from) / duration + '%';
        clip.classList.toggle('recorded', isRecorded(line));
        clip.classList.toggle('invalid', !(line.end > line.start && line.start >= 0 && line.end <= duration));
        clip.title = line.speaker + ' · ' + timecode(from) + ' – ' + timecode(to) + ' · ' + line.text;
    }

    function showTimes() {
        start.value = selected.start.toFixed(3);
        end.value = selected.end.toFixed(3);
    }
    function select(line) {
        clips.get(selected)?.setAttribute('aria-pressed', 'false');
        selected = line;
        hint.textContent = help();
        el('line-editor').hidden = !line;
        if (!line) return;
        clips.get(line).setAttribute('aria-pressed', 'true');
        el('line-record').ariaPressed = String(isRecorded(line));
        el('line-generated').ariaPressed = String(!isRecorded(line));
        el('line-record').textContent = line.take ? 'My recording' : 'Record myself';
        speaker.value = line.speaker;
        text.value = line.text;
        showTimes();
    }

    function draw(segments, speakers, length, preferred) {
        const fresh = lines !== segments;
        lines = segments;
        refreshPlayback();
        duration = Number.isFinite(length) && length > 0 ? length : preview.duration;
        if (!Number.isFinite(duration) || duration <= 0) {
            duration = lines.reduce((max, line) => Math.max(max, line.end || 0), 1);
        }
        if (fresh) {
            zoom = Math.max(1, duration / 24);
            view.scrollLeft = 0;
        }
        clips.clear();
        lanes.replaceChildren();
        speaker.replaceChildren(...speakers.map(name => new Option(name, name)));
        const rows = new Map();
        for (const name of new Set([...speakers, ...lines.map(line => line.speaker)])) {
            const row = document.createElement('div');
            row.className = 'lane';
            row.dataset.speaker = name;
            row.style.setProperty('--hue', (202 + rows.size * 137) % 360);
            const label = document.createElement('span');
            label.className = 'ds-label';
            label.textContent = label.title = name;
            const track = document.createElement('div');
            row.append(label, track);
            rows.set(name, track);
            lanes.append(row);
        }
        lines.forEach((line, i) => {
            const clip = document.createElement('button');
            clip.type = 'button';
            clip.className = 'clip';
            clip.dataset.index = i;
            clip.innerHTML = '<i data-edge="start"></i><span></span><i data-edge="end"></i>';
            clip.children[1].textContent = line.text || 'New line';
            clip.setAttribute('aria-pressed', 'false');
            clip.onclick = event => {
                if (event.detail !== 0) return;
                select(line);
                seek(line.start || 0);
            };
            rows.get(line.speaker).append(clip);
            clips.set(line, clip);
            position(line);
        });
        select(preferred || (clips.has(selected) ? selected : lines[0]));
        layout();
        if (preferred) view.scrollLeft = preferred.start * scale - view.clientWidth / 3;
    }

    const cursor = e => (e.clientX - ruler.getBoundingClientRect().left) / scale;
    view.onpointerdown = e => {
        if (editorDisabled() || e.button !== 0 || !e.isPrimary) return;
        const clip = e.target.closest('.clip');
        if (!clip && !ruler.contains(e.target)) return;
        e.preventDefault();
        view.setPointerCapture(e.pointerId);
        drag = {id: e.pointerId, origin: cursor(e)};
        if (!clip) return seek(drag.origin);
        const i = Number(clip.dataset.index);
        select(lines[i]);
        Object.assign(drag, {
            line: selected, track: clip.parentElement, edge: e.target.dataset.edge, timingLocked: lock.ariaPressed === 'true',
            from: selected.start, to: selected.end,
            left: lines[i - 1]?.end || 0, right: lines[i + 1]?.start ?? duration
        });
        seek(selected.start || 0);
    };
    view.onpointermove = e => {
        if (drag?.id !== e.pointerId || editorDisabled()) return;
        if (!drag.line) return seek(cursor(e));
        const {line, from, to, left, right, edge} = drag;
        const delta = cursor(e) - drag.origin;
        if (!edge) {
            const lane = document.elementFromPoint(e.clientX, e.clientY)?.closest('.lane');
            if (lane && lane.dataset.speaker !== speaker.value) {
                speaker.value = lane.dataset.speaker;
                lane.lastElementChild.append(clips.get(line));
            }
        }
        if (drag.timingLocked || (!drag.moved && Math.abs(delta * scale) < 3)) return;
        if (!(to > from && left <= from && right >= to)) return;
        const min = Math.min(.05, to - from);
        if (edge === 'start') line.start = clamp(ms(from + delta), left, to - min);
        else if (edge === 'end') line.end = clamp(ms(to + delta), from + min, right);
        else {
            line.start = clamp(ms(from + delta), left, right - (to - from));
            line.end = Math.min(right, ms(line.start + to - from));
        }
        drag.moved = true;
        position(line);
        showTimes();
        seek(edge === 'end' ? line.end : line.start);
    };
    view.onpointerup = e => {
        if (drag?.id !== e.pointerId || !drag.line || editorDisabled()) return;
        const {line, moved} = drag;
        drag = null;
        if (moved) line.manualTiming = true;
        if (line.speaker !== speaker.value) {
            line.speaker = speaker.value;
            redraw();
        } else if (moved) { refreshPlayback(); edit(); }
    };
    view.onlostpointercapture = e => {
        if (drag?.id !== e.pointerId) return;
        if (drag.line) {
            drag.line.start = drag.from;
            drag.line.end = drag.to;
            drag.track.append(clips.get(drag.line));
            position(drag.line);
            select(drag.line);
        }
        drag = null;
    };

    view.onkeydown = event => {
        if (editorDisabled() || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
        event.preventDefault();
        const direction = event.key === 'ArrowLeft' ? -1 : 1;
        seek(ms(preview.currentTime + direction * (event.shiftKey ? 1 : .05)));
        const x = preview.currentTime * scale;
        if (x < view.scrollLeft || x > view.scrollLeft + view.clientWidth - ruler.offsetLeft) {
            view.scrollLeft = x - view.clientWidth / 3;
        }
    };

    function setTime(edge, time) {
        if (!Number.isFinite(time)) return showTimes();
        selected[edge] = time;
        selected.manualTiming = true;
        redraw(selected);
    }
    start.onchange = () => setTime('start', start.valueAsNumber);
    end.onchange = () => setTime('end', end.valueAsNumber);
    el('line-in').onclick = () => setTime('start', ms(preview.currentTime));
    el('line-out').onclick = () => setTime('end', ms(preview.currentTime));
    speaker.onchange = () => { selected.speaker = speaker.value; redraw(selected); };
    text.oninput = () => {
        selected.text = text.value;
        clips.get(selected).children[1].textContent = selected.text || 'New line';
        position(selected);
        edit();
    };
    el('line-play').onclick = () => playWindow(selected);
    el('line-remove').onclick = () => {
        const i = lines.indexOf(selected);
        lines.splice(i, 1);
        redraw(lines[i] || lines[i - 1]);
    };
    el('line-split').onclick = () => {
        const time = ms(preview.currentTime);
        if (!(selected.start < time && time < selected.end)) {
            hint.textContent = 'Move the playhead inside the selected line to split it.';
            return;
        }
        const words = selected.text.trim().split(/\s+/);
        const fraction = (time - selected.start) / (selected.end - selected.start);
        const cut = clamp(Math.round(words.length * fraction), 1, words.length - 1);
        const next = {...selected, start: time, text: words.slice(cut).join(' '), manualTiming: true};
        delete next.take;
        delete next.useTake;
        Object.assign(selected, {end: time, text: words.slice(0, cut).join(' '), manualTiming: true});
        lines.splice(lines.indexOf(selected) + 1, 0, next);
        redraw(next);
        text.focus();
    };
    return { draw, reset: () => playback.setLines(null, []) };
}
