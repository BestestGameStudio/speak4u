import { setupReader } from './reader.js';
import { setupGeneration } from './generation.js';
import { signal } from '/reactive-ui/signal.js';
import { bind } from '/reactive-ui/bind.js';
import * as engine from './engine.js';
import { capture } from './microphone.js';

const el = id => document.getElementById(id);
const mode = el('mode');
let dub, loadingVoices, dubbing = false;

const lockMode = value => { mode.disabled = value; };
const generation = setupGeneration(lockMode);
const reader = setupReader(lockMode);

function blockPlayback(reason) {
    generation.block(reason);
    reader.block(reason);
}

function showMode() {
    const isDub = mode.value === 'dub';
    const isGeneration = mode.value === 'generation';
    const isListen = mode.value === 'listen';
    el('training').hidden = mode.value !== 'training';
    el('listen').hidden = !isListen;
    if (isListen) reader.load();
    else reader.pause();
    el('generation').hidden = !isGeneration;
    if (isGeneration) loadingVoices = generation.load();
    el('dub-panel').hidden = !isDub;
    const titles = {training: 'Train a voice', generation: 'Generate speech', listen: 'Listen', dub: 'Dub a video'};
    document.title = titles[mode.value] + ' · Speak4U';
    document.querySelectorAll('main > [hidden] :is(audio, video)').forEach(media => media.pause());
    if (isDub && !dub) {
        dub = import('./dub.js').then(({ setupDub }) => setupDub(value => {
            if (dubbing === value) return;
            dubbing = value;
            blockPlayback(value ? 'Wait for dubbing to finish.' : '');
            update();
        }, showLog)).catch(error => {
            dub = null;
            el('dub-status').textContent = error.message;
        });
    }
}
mode.onchange = showMode;

const sourceButtons = el('source').querySelectorAll('button');
let source = 'folder';
const folder = el('folder'), voice = el('voice');
const model = el('model'), steps = el('steps'), player = el('player');
const options = el('options');
let settings;
const message = signal('');
const stage = signal('Checking');
bind(el('message'), 'textContent', message);
bind(el('stage'), 'textContent', stage);

const batches = { files: [], mic: [] };
let inventory, recording, busy = false, cancelled = false, previewUrl, activeJob;
const selected = () => inventory.folders[folder.value];
const batch = () => batches[source];
const slug = name => name.trim().replace(/[^a-zA-Z0-9_-]+/g, '-').replace(/^[^a-zA-Z0-9]+|-+$/g, '').slice(0,80);
const runName = () => slug(voice.value);
const alreadyUsed = name => inventory.runs.some(run => run.toLowerCase() === name.toLowerCase());

function suggest() {
    const base = (slug(source === 'folder' ? folder.value : batch()[0]?.name.replace(/\.[^.]+$/, '') || '') || 'Voice').slice(0,70);
    let next = base;
    for (let i = 2; alreadyUsed(next); i++) next = base + '-' + i;
    voice.value = next;
}

function update() {
    const saved = source === 'folder';
    const data = saved && selected();
    const reuse = data?.clips && !el('refresh').checked;
    el('saved').hidden = !saved;
    el('files').hidden = source !== 'files';
    el('record').hidden = el('monitor').hidden = source !== 'mic';
    el('takes').hidden = saved;
    el('recordings').value = data?.files ?? '—';
    el('clips').value = data?.clips ?? '—';
    el('rebuild').hidden = !data?.manifest;
    el('settings').textContent = settings.model === inventory.default && settings.steps === Number(steps.defaultValue)
        ? 'Default' : inventory.models[settings.model] + ' · ' + settings.steps + ' steps';
    el('destination').textContent = runName() ? 'Saves to runs/' + runName() : 'Enter a name with letters or numbers.';
    const problem = dubbing ? 'Wait for dubbing to finish before training.'
        : saved && !data ? 'Choose a folder or switch to Audio files.'
        : saved && data.manifest && !data.clips && !el('refresh').checked ? 'Clips are incomplete. Check the transcripts or choose to replace them.'
        : saved && !reuse && !data.files ? 'This folder is empty. Choose another source.'
        : !saved && !batch().length ? (source === 'mic' ? 'Record a take to begin.' : 'Choose one or more audio files.')
        : !runName() ? 'Enter a voice name.'
        : alreadyUsed(runName()) ? 'This name is already in use. Choose another.'
        : '';
    el('start').disabled = !!recording || !!problem;
    if (!busy && !recording) {
        message.set(problem || (reuse && data.changed ? 'Recordings changed. Using saved clips unless you replace them.'
            : saved && el('refresh').checked ? 'Training will replace saved clips and transcript edits.'
            : ''));
        stage.set(problem ? 'Waiting' : 'Ready');
        el('progress').value = 0;
    }
}

const wave = el('wave');
const position = el('position');
const takes = new WeakMap();
let waveform = [];

function drawWave() {
    const width = wave.clientWidth;
    if (!width) return;
    const height = wave.clientHeight;
    const ratio = window.devicePixelRatio || 1;
    if (wave.width !== Math.round(width * ratio) || wave.height !== Math.round(height * ratio)) {
        wave.width = Math.round(width * ratio);
        wave.height = Math.round(height * ratio);
    }
    const ctx = wave.getContext('2d');
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = '#72c6ff55';
    ctx.fillRect(0, height / 2, width, 1);
    const bars = Math.max(1, Math.floor(width / 3));
    const samples = Math.max(waveform.length, recording ? bars : 1);
    ctx.fillStyle = getComputedStyle(wave).color;
    for (let i = 0; i < bars; i++) {
        let peak = 0;
        const first = Math.floor(i * samples / bars);
        if (first >= waveform.length) break;
        const end = Math.min(waveform.length, Math.ceil((i + 1) * samples / bars));
        for (let j = first; j < end; j++) peak = Math.max(peak, waveform[j]);
        const amplitude = Math.max(1, Math.sqrt(peak) * height * .47);
        ctx.fillRect(i * 3, height / 2 - amplitude, 2, amplitude * 2);
    }
}

function showTime(seconds, duration) {
    const clock = value => '0:' + String(Math.floor(value)).padStart(2, '0');
    position.max = duration;
    position.value = seconds;
    el('elapsed').textContent = clock(seconds);
    el('limit').textContent = clock(duration);
    position.setAttribute('aria-valuetext', clock(seconds) + ' of ' + clock(duration));
}

new ResizeObserver(drawWave).observe(wave);
player.addEventListener('timeupdate', () => {
    if (source === 'mic' && !recording && Number.isFinite(player.duration)) {
        showTime(player.currentTime, player.duration);
    }
});

function preview() {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    player.removeAttribute('src');
    const file = recording ? null : batch()?.[el('take').selectedIndex];
    if (source === 'mic') {
        const take = takes.get(file);
        waveform = take?.peaks ?? [];
        showTime(0, take?.duration ?? 30);
        position.setAttribute('aria-label', take ? 'Playback position' : 'Recording time');
        drawWave();
    }
    if (file) player.src = previewUrl = URL.createObjectURL(file);
    player.load();
}

function showSource() {
    for (const button of sourceButtons) button.setAttribute('aria-pressed', button.value === source);
    el('refresh').checked = false;
    const clips = recording ? [] : batch() ?? [];
    const take = el('take');
    take.disabled = !clips.length;
    take.classList.toggle('ds-display--notch', !take.disabled);
    take.replaceChildren(...clips.map((file, i) => new Option(source === 'mic' ? 'Take ' + (i + 1) : file.name, i)));
    if (take.disabled) {
        const prompt = source === 'mic' ? (recording ? 'Recording…' : 'Ready to record') : 'Insert disc';
        take.add(new Option(prompt, ''));
    }
    take.selectedIndex = take.length - 1;
    preview();
    if (!busy && !voice.dataset.edited) suggest();
    update();
}

async function load() {
    inventory = await engine.catalogue();
    const current = folder.value;
    folder.replaceChildren(...Object.keys(inventory.folders).map(name => new Option(name, name)));
    if (Object.hasOwn(inventory.folders, current)) folder.value = current;
    if (!model.length) {
        for (const [value,name] of Object.entries(inventory.models)) model.add(new Option(name, value));
        settings = { model: inventory.default, steps: Number(steps.defaultValue) };
        if (!folder.length) source = 'files';
    }
    showSource();
}

for (const button of sourceButtons) {
    button.onclick = () => {
        if (source === button.value) return;
        source = button.value;
        showSource();
    };
}
folder.onchange = showSource;
voice.oninput = () => { voice.dataset.edited = 'true'; update(); };
el('refresh').onchange = update;
el('advanced').onclick = () => {
    model.value = settings.model;
    steps.value = settings.steps;
    options.showModal();
};
el('defaults').onclick = () => {
    model.value = inventory.default;
    steps.value = steps.defaultValue;
};
el('cancel').onclick = () => options.close();
el('preferences').onsubmit = () => {
    settings = { model: model.value, steps: steps.valueAsNumber };
    update();
};
el('take').onchange = preview;
el('browse').onclick = () => el('picker').click();
el('picker').onchange = event => {
    batches.files.push(...event.target.files);
    event.target.value = '';
    showSource();
};

el('record').onclick = async () => {
    if (recording) return recording();
    player.pause();
    const button = el('record');
    let duration = 0;
    const peaks = [];
    el('timer').hidden = true;
    for (const control of sourceButtons) control.disabled = true;
    button.disabled = el('start').disabled = true;
    mode.disabled = true;
    recording = () => {};
    showSource();
    el('take').options[0].text = 'Connecting…';
    try {
        const file = await capture(stop => {
            recording = stop;
            button.disabled = false;
            button.title = button.ariaLabel = 'Stop';
            button.setAttribute('aria-pressed', 'true');
            el('take').options[0].text = 'Recording…';
            message.set('Recording microphone audio…');
            stage.set('Recording');
            position.setAttribute('aria-label', 'Recording time');
            waveform = peaks;
            showTime(0, 30);
            drawWave();
        }, (peak, seconds) => {
            duration = seconds;
            peaks.push(peak);
            drawWave();
            showTime(seconds, 30);
        });
        takes.set(file, {peaks, duration});
        batches.mic.push(file);
    } catch (e) {
        el('timer').textContent = e.message;
        el('timer').hidden = false;
    } finally {
        recording = null;
        mode.disabled = false;
        for (const control of sourceButtons) control.disabled = false;
        button.disabled = false;
        button.title = button.ariaLabel = 'Record';
        button.removeAttribute('aria-pressed');
        showSource();
    }
};

function lock(value) {
    busy = value;
    blockPlayback(value ? 'Wait for training to finish.' : '');
    if (!busy && mode.value === 'listen') reader.load();
    if (!busy && mode.value === 'generation') generation.load();
    el('controls').disabled = value;
    el('dub-panel').disabled = value;
    el('dub-blocked').hidden = !value;
    el('start').hidden = value;
    el('stop').hidden = !value;
    el('stop').disabled = false;
    if (value) {
        player.pause();
        el('progress').value = 0;
    }
}

function report(job) {
    el('stop').disabled = cancelled || job.status === 'stopping';
    stage.set(job.status === 'stopping' ? 'Stopping' : job.stage === 'prepare' ? 'Preparing' : 'Training');
    const [current,total] = job.progress || [];
    el('progress').value = total ? current / total * 100 : 0;
    updateLog(job.log);
}

const log = el('log');
let trainingLog = [];
el('logs').onclick = () => showLog(trainingLog);

function updateLog(lines) {
    trainingLog = lines;
    el('logs').hidden = !lines.length;
    if (el('job-details').open && mode.value === 'training') showLog(lines);
}

function showLog(lines) {
    const dialog = el('job-details');
    if (!dialog.open) {
        dialog.showModal();
        log.scrollTop = log.scrollHeight;
    }
    const text = lines.join('\n');
    if (log.textContent === text) return;
    const atEnd = log.scrollHeight - log.scrollTop <= log.clientHeight + 1;
    log.textContent = text;
    if (atEnd) log.scrollTop = log.scrollHeight;
}

el('stop').onclick = async () => {
    cancelled = true;
    el('stop').disabled = true;
    if (!activeJob) return;
    try { await engine.stop(); }
    catch (e) { message.set(e.message); el('stop').disabled = false; }
};

async function processJob(task) {
    cancelled = false;
    lock(true);
    message.set('');
    updateLog([]);
    let result;
    try {
        const job = await task();
        activeJob = job.id;
        folder.value = job.folder;
        voice.value = job.run;
        settings = { model: job.model, steps: job.steps };
        update();
        const done = await engine.follow(job, report);
        result = 'Voice saved to ' + done.output;
        el('progress').value = 100;
        stage.set('Complete');
    } catch (error) {
        stage.set(cancelled || error.name === 'AbortError' ? 'Stopped' : 'Check job');
        result = error.message;
    }
    activeJob = null;
    el('stop').disabled = true;
    try { await load(); }
    catch (error) { result += ' ' + error.message; }
    lock(false);
    message.set(result);
}

el('training').onsubmit = event => {
    event.preventDefault();
    if (busy || recording || el('start').disabled) return;
    const run = runName();
    const files = batch();
    const target = files ? run + '-' + crypto.randomUUID().slice(0, 8) : folder.value;
    const request = {
        folder: target, run, ...settings,
        replaceClips: !files && el('refresh').checked
    };
    processJob(async () => {
        if (files) {
            stage.set('Saving audio');
            for (const file of files) {
                if (cancelled) throw new Error('Stopped saving audio.');
                await engine.upload(target, file);
            }
            files.length = 0;
            source = 'folder';
            await load();
            folder.value = target;
            showSource();
        }
        if (cancelled) throw new Error('Stopped before training.');
        stage.set('Starting');
        el('stop').disabled = true;
        return engine.train(request);
    });
};

try {
    await load();
    const job = await engine.status();
    mode.disabled = false;
    const active = job && ['running','stopping'].includes(job.status);
    if (job?.action === 'listen') {
        lock(false);
        if (active) {
            mode.value = 'listen';
            mode.dispatchEvent(new Event('change'));
            reader.reconnect(job);
        }
    } else if (job?.action === 'speak') {
        lock(false);
        if (active || job.status === 'done' || (job.status === 'stopped' && job.output)) {
            mode.value = 'generation';
            mode.dispatchEvent(new Event('change'));
            await loadingVoices;
            await generation.resume(job);
        }
    } else if (job?.dubId) {
        lock(false);
        if (active || job.status === 'done') {
            mode.value = 'dub';
            mode.dispatchEvent(new Event('change'));
            const editor = await dub;
            await editor?.resume(job);
        }
    } else if (active) {
        await processJob(() => job);
    } else {
        lock(false);
        updateLog(job?.log ?? []);
        if (job?.status === 'done') message.set('Last voice saved to ' + job.output);
        if (job?.status === 'failed') message.set(job.log.at(-1) || 'Last job failed.');
        if (job?.status === 'stopped') message.set('Last job stopped.');
    }
} catch (error) { message.set(error.message); }
