import * as engine from './engine.js';

// All public times are seconds in the original narration, independent of speed.
export class BookPlayback extends EventTarget {
    clips = [];
    paused = true;
    position = 0;
    sources = new Set();
    generation = 0;
    speed = 1;
    level = 1;
    silent = false;

    get duration() { return this.clips.at(-1)?.end ?? NaN; }
    get currentTime() {
        if (this.paused || !this.sources.size) return this.position;
        return Math.max(this.position, Math.min(this.scheduled, (this.context.currentTime - this.anchor) * this.speed));
    }
    set currentTime(time) {
        const playing = !this.paused;
        this.pause();
        this.position = Math.max(0, Math.min(time, this.duration));
        this.update();
        if (playing && !(this.done && this.position === this.duration)) this.play();
    }
    set playbackRate(value) {
        const playing = !this.paused;
        this.pause();
        this.speed = value;
        if (playing) this.play();
    }
    get volume() { return this.level; }
    set volume(value) { this.level = value; this.syncVolume(); }
    get muted() { return this.silent; }
    set muted(value) { this.silent = value; this.syncVolume(); }
    syncVolume() {
        if (this.gain) this.gain.gain.value = this.silent ? 0 : this.level;
        this.dispatchEvent(new Event('volumechange'));
    }

    play() {
        if (!this.paused || !this.context || !this.clips.length) return;
        if (this.done && this.position >= this.duration) this.position = 0;
        this.paused = false;
        this.timer = setInterval(() => this.update(), 100);
        this.next = this.clips.findIndex(clip => clip.end > this.position);
        if (this.next < 0) this.next = this.clips.length;
        this.scheduled = this.position;
        this.anchor = this.context.currentTime - this.position / this.speed;
        this.dispatchEvent(new Event('play'));
        this.schedule();
        this.update();
    }

    pause() {
        if (this.paused) return;
        this.position = this.currentTime;
        this.paused = true;
        clearInterval(this.timer);
        this.generation++;
        for (const source of this.sources) source.stop();
        this.sources.clear();
        this.dispatchEvent(new Event('pause'));
        this.update();
    }

    update() {
        if (!this.clips.length) return;
        const time = this.currentTime;
        const clip = this.clips.find(item => item.end > time) || this.clips.at(-1);
        if (this.active !== clip) {
            this.active = clip;
            this.showClip(clip.data);
        }
        this.dispatchEvent(new Event('timeupdate'));
        const waiting = !this.paused && !this.sources.size;
        if (waiting && this.done && this.next === this.clips.length) this.pause();
        else this.report(this.paused, waiting, this.done);
    }

    async schedule() {
        const token = this.generation;
        if (this.paused || this.loading === token) return;
        this.loading = token;
        try {
            while (token === this.generation && this.sources.size < 3 && this.next < this.clips.length) {
                const clip = this.clips[this.next];
                const url = '/reading?' + new URLSearchParams({id: this.jobId, clip: this.next});
                const response = await fetch(url, {signal: this.signal});
                if (!response.ok) throw new Error('Could not load the next passage.');
                const buffer = await this.context.decodeAudioData(await response.arrayBuffer());
                if (token !== this.generation) return;
                const source = this.context.createBufferSource();
                source.buffer = stretchNarration(this.context, buffer, this.speed);
                source.connect(this.gain);
                const start = Math.max(this.context.currentTime, this.anchor + this.scheduled / this.speed);
                this.anchor = start - this.scheduled / this.speed;
                this.sources.add(source);
                source.onended = () => {
                    if (token !== this.generation) return;
                    this.sources.delete(source);
                    this.position = clip.end;
                    this.update();
                    this.schedule();
                };
                source.start(start, Math.max(0, this.scheduled - clip.start) / this.speed);
                this.scheduled = clip.end;
                this.next++;
                this.update();
            }
        } catch (error) {
            if (token === this.generation) {
                this.pause();
                this.fail(error);
            }
        } finally {
            if (this.loading === token) this.loading = null;
        }
    }

    clear() {
        this.pause();
        this.context?.close();
        this.context = this.gain = null;
        this.clips = [];
        this.position = 0;
        this.active = null;
        this.done = false;
        this.dispatchEvent(new Event('emptied'));
    }

    async run({context, signal, job}, showClip, report, fail) {
        Object.assign(this, {context, signal, showClip, report, fail, jobId: job.id});
        this.gain = context.createGain();
        this.gain.connect(context.destination);
        this.syncVolume();
        return engine.follow(job, state => {
            if (signal.aborted) return;
            this.done = ['done', 'stopped'].includes(state.status);
            const first = this.clips.length === 0;
            while (this.clips.length < state.clips.length) {
                const data = state.clips[this.clips.length];
                const start = this.clips.at(-1)?.end ?? 0;
                this.clips.push({data, start, end: start + data[1]});
            }
            this.dispatchEvent(new Event('durationchange'));
            if (first && ['running', 'done'].includes(state.status)) this.play();
            else if (!this.paused) this.schedule();
        }, {keepStopped: true});
    }
}
