import { createTimeline } from './timeline.js';
import { createDub } from '/dub.js';
import * as engine from './engine.js';

const el = id => document.getElementById(id);

function decorate(host) {
    for (const label of host.querySelectorAll('label,h2')) label.classList.add('ds-label');
    for (const button of host.querySelectorAll('button')) button.classList.add('ds-button');
    for (const input of host.querySelectorAll('input,textarea,select')) input.classList.add('ds-display');
    for (const select of host.querySelectorAll('select')) select.classList.add('ds-display--notch');
}

export function setupDub(setBusy, showLog) {
    const stop = el('dub-stop');
    const logs = el('dub-logs');
    let lines = [];
    logs.onclick = () => showLog(lines);
    el('dub-browse').onclick = () => el('dub-file').click();
    stop.onclick = async () => {
        stop.disabled = true;
        try { await engine.stop(); }
        catch (error) { el('dub-status').textContent = error.message; stop.disabled = false; }
    };

    function onReset() {
        logs.hidden = el('dub-meter').hidden = true;
        el('dub-project-status').textContent = '';
    }

    function onBusy(busy) {
        setBusy(busy);
        el('dub-browse').disabled = el('dub-hint').disabled = el('dub-speaker-count').disabled = busy;
        el('dub-render').hidden = busy || el('dub-editor').hidden;
        if (busy) {
            logs.hidden = el('dub-meter').hidden = true;
        } else {
            stop.hidden = true;
        }
    }

    function follow(job) {
        el('dub-meter').hidden = false;
        stop.hidden = false;
        stop.disabled = false;
        return engine.follow(job, current => {
            const [value, total] = current.progress || [];
            const done = current.status === 'done';
            const running = current.status === 'running';
            const stage = current.action === 'dub-render' ? 'Rendering' : 'Analyzing';
            el('dub-stage').textContent = done ? 'Complete' : running ? stage : current.status;
            el('dub-progress').value = done ? 100 : total ? value / total * 100 : 0;
            if (!running) stop.disabled = true;
            lines = current.log;
            logs.hidden = !lines.length;
            if (el('job-details').open && !el('dub-panel').hidden) showLog(lines);
        });
    }
    return createDub({ createTimeline, follow, decorate, onBusy, onReset });
}
