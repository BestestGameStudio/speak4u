import { capture } from './microphone.js';

const el = id => document.getElementById(id);
const takeUrl = (id, take) => '/api/dub/take?' + new URLSearchParams({id, take});

export function createBooth(preview, projectId, commit) {
    const dialog = el('booth'), video = el('booth-video'), audio = new Audio();
    const record = el('booth-record'), listen = el('booth-preview'), keep = el('booth-keep');
    const status = el('booth-status'), progress = el('booth-progress');
    let line, file, url, stopCapture, frame, session, controller;

    function stopPlayback() {
        cancelAnimationFrame(frame);
        video.pause();
        audio.pause();
    }

    function ready(message) {
        stopPlayback();
        status.textContent = message;
        record.classList.remove('recording');
        record.textContent = audio.src ? 'Retake' : 'Record';
        record.disabled = false;
        listen.textContent = 'Preview take';
        listen.disabled = keep.disabled = !audio.src;
        el('booth-cancel').disabled = false;
    }

    function reset() {
        stopPlayback();
        progress.value = 0;
        video.currentTime = line.start;
        audio.currentTime = 0;
        keep.disabled = listen.disabled = record.disabled = true;
    }

    function playback() {
        progress.value = video.currentTime - line.start;
        if (!audio.ended && Math.abs(audio.currentTime - progress.value) > .1) {
            audio.currentTime = progress.value;
        }
        if (video.ended || video.currentTime >= line.end) {
            ready('Preview complete.');
        } else {
            frame = requestAnimationFrame(playback);
        }
    }

    listen.onclick = async () => {
        if (!video.paused) return ready('Preview stopped.');
        reset();
        const current = session;
        try {
            await Promise.all([video.play(), audio.play()]);
            if (session !== current) return;
            listen.disabled = false;
            listen.textContent = 'Stop preview';
            status.textContent = 'Playing your take';
            playback();
        } catch {
            if (session === current) ready('Could not play this take. Try recording again.');
        }
    };

    record.onclick = async () => {
        if (stopCapture) return stopCapture();
        reset();
        const current = session;
        const seconds = line.end - line.start;
        status.textContent = 'Connecting microphone…';
        try {
            const take = await capture(stop => {
                stopCapture = stop;
                record.disabled = false;
                record.textContent = 'Stop';
                record.classList.add('recording');
                status.textContent = 'Recording…';
                video.play().catch(stop);
            }, (_, elapsed) => {
                if (session === current) progress.value = elapsed;
            }, {
                seconds, minimum: 0,
                async beforeStart() {
                    for (let i = 3; i > 0; i--) {
                        current.throwIfAborted();
                        status.textContent = 'Recording in ' + i;
                        await new Promise(resolve => setTimeout(resolve, 1000));
                    }
                    current.throwIfAborted();
                }
            });
            if (session !== current) return;
            if (url) URL.revokeObjectURL(url);
            file = take;
            audio.src = url = URL.createObjectURL(file);
            ready('Preview your take or record again.');
        } catch (error) {
            if (session === current) ready(error.message);
        } finally {
            if (session === current) stopCapture = null;
        }
    };

    keep.onclick = async () => {
        keep.disabled = listen.disabled = record.disabled = el('booth-cancel').disabled = true;
        status.textContent = 'Saving take…';
        try {
            if (file) {
                const response = await fetch('/api/dub/take?' + new URLSearchParams({id: projectId()}),
                    {method: 'POST', body: file});
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Could not save take.');
                line.take = data.take;
            }
            line.useTake = true;
            commit();
            dialog.close();
        } catch (error) { ready(error.message); }
    };

    el('booth-cancel').onclick = () => dialog.close();
    dialog.oncancel = event => { if (el('booth-cancel').disabled) event.preventDefault(); };
    dialog.onclose = () => {
        controller.abort();
        session = null;
        stopCapture?.();
        stopCapture = null;
        stopPlayback();
        for (const media of [video, audio]) {
            media.removeAttribute('src');
            media.load();
        }
        if (url) URL.revokeObjectURL(url);
        file = url = null;
    };

    return selected => {
        line = selected;
        controller = new AbortController();
        session = controller.signal;
        preview.pause();
        el('dub-player').pause();
        el('booth-title').textContent = 'Record dialogue · ' + line.speaker;
        el('booth-script').textContent = line.text || 'Speak along with the video';
        progress.max = line.end - line.start;
        progress.value = 0;
        video.muted = true;
        video.src = preview.src;
        if (line.take) audio.src = takeUrl(projectId(), line.take);
        ready(progress.max.toFixed(2) + ' s · Recording stops at the end of the clip.');
        record.disabled = listen.disabled = true;
        video.onloadedmetadata = () => {
            video.currentTime = line.start;
            record.disabled = false;
            listen.disabled = !line.take;
        };
        video.onerror = () => { status.textContent = 'Video unavailable. Reopen the project and try again.'; };
        dialog.showModal();
    };
}

// The video is the transport clock. Route only its soundtrack through a gain
// node so muting a clip never changes the player's mute button or volume.
export function createTakePlayback(video, originalOnly, warning) {
    let context, original, takes, origin, playing = false, lines = [];
    const cache = new Map();
    const scheduled = new Map();

    function volume() {
        if (takes) takes.gain.value = video.muted ? 0 : video.volume;
    }

    function connect() {
        if (context) return;
        context = new AudioContext();
        original = context.createGain();
        takes = context.createGain();
        context.createMediaElementSource(video).connect(original);
        original.connect(context.destination);
        takes.connect(context.destination);
        volume();
    }

    function clear() {
        if (!context) return;
        for (const source of scheduled.values()) source?.stop();
        scheduled.clear();
        origin = undefined;
        original.gain.cancelScheduledValues(0);
        original.gain.value = 1;
    }

    function schedule(nearby) {
        const rate = video.playbackRate;
        if (!playing || video.paused || video.seeking || originalOnly() || rate <= 0) return;
        // Use one clock conversion for adjacent clips, even if downloads finish out of order.
        const now = context.currentTime;
        const offset = now - video.currentTime / rate;
        if (Math.abs(origin - offset) > .08) clear();
        origin ??= offset;
        original.gain.cancelScheduledValues(now);
        original.gain.setValueAtTime(1, now);
        for (const line of nearby) {
            const {buffer, failed} = cache.get(line.url);
            if (failed) continue;
            const start = origin + line.start / rate;
            const until = origin + line.end / rate;
            if (until <= now) continue;
            const from = Math.max(now, start);
            // Keep the full line muted, including any silence after a short take.
            original.gain.setValueAtTime(0, from);
            original.gain.setValueAtTime(1, until);
            if (!buffer || scheduled.has(line)) continue;
            const skip = (from - start) * rate;
            if (skip >= buffer.duration) continue;
            const source = context.createBufferSource();
            source.buffer = buffer;
            source.playbackRate.value = rate;
            source.connect(takes);
            source.start(from, skip);
            source.stop(until);
            scheduled.set(line, source);
        }
    }

    function prepare() {
        if (!context) return;
        const time = video.currentTime;
        const nearby = lines.filter(line => line.end > time && line.start < time + 4);
        for (const [url, entry] of cache) {
            if (nearby.some(line => line.url === url)) continue;
            entry.controller.abort();
            cache.delete(url);
        }
        for (const line of scheduled.keys()) {
            if (line.end + .1 <= time) scheduled.delete(line);
        }
        for (const line of nearby) {
            const {url} = line;
            if (cache.has(url)) continue;
            const controller = new AbortController();
            const pending = {controller};
            cache.set(url, pending);
            fetch(url, {signal: controller.signal}).then(response => {
                if (!response.ok) throw new Error('Missing recording');
                return response.arrayBuffer();
            }).then(data => context.decodeAudioData(data)).then(buffer => {
                if (controller.signal.aborted) return;
                pending.buffer = buffer;
                prepare();
            }).catch(() => {
                if (controller.signal.aborted) return;
                pending.failed = true;
                warning.textContent = 'A recording could not load. Playing the original audio for that line.';
                prepare();
            });
        }
        schedule(nearby);
    }

    function start() {
        if (context?.state === 'suspended') context.resume();
        playing = true;
        prepare();
    }
    function stop() {
        playing = false;
        clear();
    }
    video.closest('ds-player')?.addEventListener('click', () => {
        if (context?.state === 'suspended') context.resume();
    }, true);
    video.addEventListener('volumechange', volume);
    video.addEventListener('playing', start);
    video.addEventListener('timeupdate', prepare);
    for (const event of ['pause', 'waiting', 'seeking', 'ended', 'emptied']) video.addEventListener(event, stop);
    video.addEventListener('seeked', () => {
        if (!video.paused && video.readyState >= 3) start();
        else prepare();
    });
    video.addEventListener('ratechange', () => { clear(); prepare(); });

    return {
        setLines(id, recorded) {
            clear();
            warning.textContent = '';
            lines = recorded.filter(line => line.start >= 0 && line.end > line.start)
                .map(({start, end, take}) => ({start, end, url: takeUrl(id, take)}));
            if (lines.length) connect();
            prepare();
        }
    };
}
