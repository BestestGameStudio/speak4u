const icons = {
    play: 'M6 3v18l15-9z',
    pause: 'M5 4h5v16H5zm9 0h5v16h-5z',
    stop: 'M5 5h14v14H5z',
    back: 'M12 5v14L2 12zm10 0v14l-10-7z',
    forward: 'M2 5v14l10-7zm10 0v14l10-7z',
    sound: 'M2 9h4l6-5v16l-6-5H2zm13-2q6 5 0 10v-3q2-2 0-4zm3-4q10 9 0 18v-3q6-6 0-12z',
    muted: 'M2 9h4l6-5v16l-6-5H2zm13-1 2-1 2 3 2-3 2 1-3 4 3 4-2 1-2-3-2 3-2-1 3-4z'
};

function clock(seconds) {
    const whole = Math.floor(seconds);
    return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0');
}

class AudioPlayer extends HTMLElement {
    #events;
    #panel;

    connectedCallback() {
        const audio = this.querySelector('audio');
        if (!audio) return;
        this.#events = new AbortController();
        const { signal } = this.#events;
        const panel = this.#panel = document.createElement('div');
        panel.className = 'ds-transport';
        panel.innerHTML = `
            <div class="ds-timeline">
                <span>0:00</span>
                <input type="range" min="0" max="1" step="0.01" value="0" aria-label="Playback position">
                <span>0:00</span>
            </div>
            <div class="ds-keys"></div>
            <span class="ds-audio-error" role="status"></span>`;
        this.append(panel);
        const seek = panel.querySelector('input');
        const keys = panel.querySelector('.ds-keys');
        const error = panel.querySelector('.ds-audio-error');
        const selector = this.querySelector('select');
        function showTitle() {
            if (selector) selector.title = selector.selectedOptions[0]?.text || '';
        }
        selector?.addEventListener('change', showTitle, { signal });
        audio.addEventListener('loadstart', showTitle, { signal });
        showTitle();
        const key = (name, label, action) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path/></svg>';
            const set = (icon, text) => {
                button.title = text;
                button.setAttribute('aria-label', text);
                button.querySelector('path').setAttribute('d', icons[icon]);
            };
            set(name, label);
            button.onclick = action;
            keys.append(button);
            return set;
        };
        const extraKey = this.querySelector(':scope > button[data-player-key]');
        if (extraKey) keys.append(extraKey);
        const jump = time => { audio.currentTime = Math.max(0, Math.min(time, audio.duration)); };
        key('back', 'Back 5 seconds', () => jump(audio.currentTime - 5));
        const play = key('play', 'Play', async () => {
            if (!audio.paused) return audio.pause();
            error.textContent = '';
            try { await audio.play(); }
            catch (e) {
                if (e.name !== 'AbortError') error.textContent = 'Unable to play this clip.';
            }
        });
        key('stop', 'Stop playback', () => { audio.pause(); jump(0); });
        key('forward', 'Forward 5 seconds', () => jump(audio.currentTime + 5));
        const mute = key('sound', 'Mute', () => {
            if (!audio.volume) {
                audio.volume = 1;
                audio.muted = false;
            } else {
                audio.muted = !audio.muted;
            }
            sync();
        });
        const volume = document.createElement('input');
        volume.type = 'range';
        volume.min = 0;
        volume.max = 1;
        volume.step = 0.01;
        volume.setAttribute('aria-label', 'Volume');
        volume.oninput = () => {
            audio.muted = false;
            audio.volume = volume.valueAsNumber;
        };
        keys.append(volume);
        const playbackKeys = keys.querySelectorAll('button:not([data-player-key])');
        seek.oninput = () => jump(seek.valueAsNumber);

        function position() {
            const duration = Number.isFinite(audio.duration) ? audio.duration : 0;
            seek.max = duration || 1;
            seek.value = audio.currentTime;
            seek.previousElementSibling.textContent = clock(audio.currentTime);
            seek.nextElementSibling.textContent = clock(duration);
            seek.setAttribute('aria-valuetext', clock(audio.currentTime) + ' of ' + clock(duration));
            seek.style.setProperty('--level', 100 * seek.valueAsNumber / seek.max + '%');
        }

        function sync() {
            const ready = Number.isFinite(audio.duration) && !audio.error;
            showTitle();
            seek.disabled = volume.disabled = !ready;
            for (const button of playbackKeys) button.disabled = !ready;
            if (audio.paused) play('play', 'Play');
            else play('pause', 'Pause');
            volume.value = audio.muted ? 0 : audio.volume;
            volume.style.setProperty('--level', volume.value * 100 + '%');
            if (audio.muted || !audio.volume) mute('muted', 'Unmute');
            else mute('sound', 'Mute');
            error.textContent = audio.error ? 'Preview unavailable for this file.' : '';
            position();
        }

        for (const event of ['loadedmetadata', 'durationchange', 'emptied', 'play', 'pause', 'ended', 'error', 'volumechange']) {
            audio.addEventListener(event, sync, { signal });
        }
        audio.addEventListener('timeupdate', position, { signal });
        audio.addEventListener('seeking', position, { signal });
        audio.controls = false;
        sync();
    }

    disconnectedCallback() {
        this.#events?.abort();
        const extraKey = this.#panel?.querySelector('[data-player-key]');
        if (extraKey) this.append(extraKey);
        this.#panel?.remove();
        this.querySelector('audio')?.pause();
    }
}

customElements.define('ds-player', AudioPlayer);
