import * as engine from './engine.js';

const el = id => document.getElementById(id);
const form = el('generation');
const inputs = el('generation-inputs');
const model = el('speech-model');
const reference = el('speech-reference');
const preview = el('reference-preview');
const message = el('speech-text');
const generate = el('generate');
const stop = el('speech-stop');
const output = el('speech-output');
const save = el('speech-save');

export function setupGeneration(setBusy) {
    let jobId;
    let models = [], clips = [], running = false, blocked = '', notice = '';
    const selected = () => models.find(item => item.path === model.value);

    function update() {
        const problem = blocked || (!models.length ? 'Train a voice to start generating speech.'
            : !reference.value ? 'Choose a reference WAV for this model.' : '');
        generate.disabled = running || !!problem || !message.value.trim();
        el('speech-status').textContent = running ? notice : problem || notice;
        el('speech-footer').hidden = !problem && !notice && el('speech-player').hidden;
    }

    function showReference() {
        reference.title = reference.selectedOptions[0]?.text || '';
        const saved = reference.value === 'saved';
        const tokensOnly = saved && selected()?.family !== 'qwen3_tts';
        el('no-preview').hidden = !tokensOnly;
        el('reference-player').hidden = tokensOnly || !reference.value;
        preview.pause();
        if (el('reference-player').hidden) {
            preview.removeAttribute('src');
            preview.load();
        } else {
            const file = saved ? 'saved/' + model.value : reference.value;
            preview.src = '/api/reference-audio?' + new URLSearchParams({file});
        }
        update();
    }

    function showModel() {
        const previous = reference.value;
        const voice = selected();
        reference.replaceChildren();
        if (voice?.hasVoice) reference.add(new Option('Saved speaker · ' + model.selectedOptions[0].text, 'saved'));
        else reference.add(new Option('Choose a WAV…', ''));
        for (const [kind, label] of Object.entries({uploaded: 'Uploaded', recordings: 'Recordings', prepared: 'Training clips'})) {
            const group = document.createElement('optgroup');
            group.label = label;
            for (const clip of clips) {
                if (clip.path.startsWith(kind + '/')) group.append(new Option(clip.path.slice(kind.length + 1), clip.path));
            }
            if (group.children.length) reference.append(group);
        }
        if (clips.some(clip => clip.path === previous)) reference.value = previous;
        showReference();
    }

    async function load() {
        if (running) return;
        inputs.disabled = true;
        try {
            const {adapters, references} = await engine.inventory();
            models = engine.voiceModels(adapters);
            clips = references;
            const previous = model.value;
            model.replaceChildren(...models.map(({path}) => engine.voiceOption(path)));
            if (models.some(item => item.path === previous)) model.value = previous;
            if (!models.length) model.add(new Option('No trained voices', ''));
            inputs.disabled = !models.length;
            showModel();
        } catch (error) {
            el('speech-footer').hidden = false;
            el('speech-status').textContent = error.message;
        }
    }

    async function run(existing) {
        running = inputs.disabled = true;
        setBusy(true);
        preview.pause();
        output.pause();
        save.hidden = el('speech-player').hidden = true;
        stop.hidden = el('speech-meter').hidden = false;
        stop.disabled = true;
        generate.ariaBusy = 'true';
        notice = 'Generating speech…';
        update();
        try {
            const clip = clips.find(item => item.path === reference.value);
            const job = existing || await engine.speak({
                adapter: model.value, reference: clip?.path || '',
                referenceText: clip?.transcript || '', text: message.value.trim()
            });
            jobId = job.id;
            const done = await engine.follow(job, current => {
                stop.disabled = current.status !== 'running';
                if (current.status === 'stopping') notice = 'Stopping…';
                else if (current.progress) notice = 'Generating segment ' + current.progress.join(' of ');
                update();
            }, {keepStopped: true});
            if (!done.output) {
                notice = 'Stopped before the first segment finished.';
                return;
            }
            output.src = '/audio?' + new URLSearchParams({file: done.output});
            save.href = output.src;
            save.download = done.output;
            save.hidden = el('speech-player').hidden = false;
            if (done.status === 'stopped') {
                notice = 'Generation stopped. Play or save the completed segments.';
                return;
            }
            notice = 'Generated speech';
            if (!form.hidden && !existing) {
                try { await output.play(); }
                catch { notice = 'Speech ready. Press Play to listen.'; }
            }
        } catch (error) {
            notice = error.message;
        } finally {
            running = false;
            inputs.disabled = !models.length;
            setBusy(false);
            generate.ariaBusy = 'false';
            stop.hidden = el('speech-meter').hidden = true;
            update();
        }
    }

    model.onchange = showModel;
    reference.onchange = showReference;
    message.oninput = update;
    preview.onplay = () => output.pause();
    output.onplay = () => preview.pause();
    form.onsubmit = event => {
        event.preventDefault();
        if (!generate.disabled && !inputs.disabled) run();
    };
    stop.onclick = async () => {
        stop.disabled = true;
        try { await engine.stopJob(jobId); }
        catch (error) { notice = error.message; update(); stop.disabled = false; }
    };
    return {
        load, resume: run,
        block(reason) { blocked = reason; update(); }
    };
}
