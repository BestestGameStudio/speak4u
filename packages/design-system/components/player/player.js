const icons = {
    expand: 'M3 3h7v2H5v5H3zm11 0h7v7h-2V5h-5zM3 14h2v5h5v2H3zm16 0h2v7h-7v-2h5z',
    shrink: 'M8 3h2v7H3V8h5zm6 0h2v5h5v2h-7zM3 14h7v7H8v-5H3zm11 0h7v2h-5v5h-2z',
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

class MediaPlayer extends HTMLElement {
    #events;
    #panel;
    #media;

    // Streamed audio can expose the same transport interface as a media element.
    set media(value) {
        this.#detach();
        this.#media = value;
        if (this.isConnected) this.#connect();
    }

    connectedCallback() {
        this.#connect();
    }

    #connect() {
        const media = this.#media || this.querySelector('audio, video');
        if (!media) return;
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
            <span class="ds-media-error" role="status"></span>`;
        this.append(panel);
        const seek = panel.querySelector('input');
        const keys = panel.querySelector('.ds-keys');
        const error = panel.querySelector('.ds-media-error');
        const selector = this.querySelector('select');
        function showTitle() {
            if (selector) selector.title = selector.selectedOptions[0]?.text || '';
        }
        selector?.addEventListener('change', showTitle, { signal });
        media.addEventListener('loadstart', showTitle, { signal });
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
        const jump = time => { media.currentTime = Math.max(0, Math.min(time, media.duration)); };
        const skip = Number(this.getAttribute('skip-seconds')) || 5;
        const skipKey = (name, label, delta) => {
            key(name, label + ' ' + skip + ' seconds', () => jump(media.currentTime + delta));
            if (this.hasAttribute('skip-seconds')) keys.lastElementChild.dataset.skip = (delta < 0 ? '−' : '+') + skip;
        };
        skipKey('back', 'Back', -skip);
        const togglePlayback = async () => {
            if (!media.paused) return media.pause();
            error.textContent = '';
            try { await media.play(); }
            catch (e) {
                if (e.name !== 'AbortError') error.textContent = 'Unable to play this clip.';
            }
        };
        const play = key('play', 'Play', togglePlayback);
        key('stop', 'Stop playback', () => {
            if (media.stop) return media.stop();
            media.pause();
            jump(0);
        });
        skipKey('forward', 'Forward', skip);
        const mute = key('sound', 'Mute', () => {
            if (!media.volume) {
                media.volume = 1;
                media.muted = false;
            } else {
                media.muted = !media.muted;
            }
            sync();
        });
        if (media instanceof HTMLVideoElement) {
            media.addEventListener('click', togglePlayback, { signal });
            if (document.fullscreenEnabled) {
                const fullscreen = key('expand', 'Enter fullscreen', async () => {
                    try {
                        if (document.fullscreenElement === this) await document.exitFullscreen();
                        else await this.requestFullscreen();
                    } catch { error.textContent = 'Fullscreen unavailable.'; }
                });
                this.addEventListener('fullscreenchange', () => {
                    if (document.fullscreenElement === this) fullscreen('shrink', 'Exit fullscreen');
                    else fullscreen('expand', 'Enter fullscreen');
                }, { signal });
            } else if (media.webkitEnterFullscreen) {
                key('expand', 'Enter fullscreen', () => media.webkitEnterFullscreen());
            }
        }
        const volume = document.createElement('input');
        volume.type = 'range';
        volume.min = 0;
        volume.max = 1;
        volume.step = 0.01;
        volume.setAttribute('aria-label', 'Volume');
        volume.oninput = () => {
            media.muted = false;
            media.volume = volume.valueAsNumber;
        };
        keys.append(volume);
        const playbackKeys = keys.querySelectorAll('button:not([data-player-key])');
        seek.oninput = () => jump(seek.valueAsNumber);

        function position() {
            const duration = Number.isFinite(media.duration) ? media.duration : 0;
            seek.max = duration || 1;
            seek.value = media.currentTime;
            seek.previousElementSibling.textContent = clock(media.currentTime);
            seek.nextElementSibling.textContent = clock(duration);
            seek.setAttribute('aria-valuetext', clock(media.currentTime) + ' of ' + clock(duration));
            seek.style.setProperty('--level', 100 * seek.valueAsNumber / seek.max + '%');
        }

        function sync() {
            const ready = Number.isFinite(media.duration) && !media.error;
            showTitle();
            seek.disabled = volume.disabled = !ready;
            for (const button of playbackKeys) button.disabled = !ready;
            if (media.paused) play('play', 'Play');
            else play('pause', 'Pause');
            volume.value = media.muted ? 0 : media.volume;
            volume.style.setProperty('--level', volume.value * 100 + '%');
            if (media.muted || !media.volume) mute('muted', 'Unmute');
            else mute('sound', 'Mute');
            error.textContent = media.error ? 'Preview unavailable for this file.' : '';
            position();
        }

        for (const event of ['loadedmetadata', 'durationchange', 'emptied', 'play', 'pause', 'ended', 'error', 'volumechange']) {
            media.addEventListener(event, sync, { signal });
        }
        media.addEventListener('timeupdate', position, { signal });
        media.addEventListener('seeking', position, { signal });
        media.controls = false;
        sync();
    }

    disconnectedCallback() {
        this.#detach();
    }

    #detach() {
        this.#events?.abort();
        const extraKey = this.#panel?.querySelector('[data-player-key]');
        if (extraKey) this.append(extraKey);
        this.#panel?.remove();
        (this.#media || this.querySelector('audio, video'))?.pause();
    }
}

customElements.define('ds-player', MediaPlayer);
