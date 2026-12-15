// Waveform similarity overlap-add for the reader's mono narration.
// Keep the original samples' pitch by moving whole windows of speech.
// Match each overlap to the existing tail so adjacent cycles line up.
function stretchNarration(context, buffer, speed) {
  if (speed === 1) return buffer;
  const input = buffer.getChannelData(0);
  const rate = buffer.sampleRate;
  const output = context.createBuffer(1, Math.max(1, Math.round(input.length / speed)), rate);
  const samples = output.getChannelData(0);
  const hop = Math.round(rate * 0.020);
  const radius = Math.round(rate * 0.010);
  const stride = Math.max(1, Math.floor(rate / 8000));
  const fade = Float32Array.from({length: hop}, (_, i) => 0.5 - 0.5 * Math.cos(Math.PI * i / hop));

  samples.set(input.subarray(0, Math.min(samples.length, 2 * hop)));
  for (let out = hop; out < samples.length; out += hop) {
    const target = Math.round(out * speed);
    const count = Math.min(hop, samples.length - out);
    const low = Math.max(0, target - radius);
    const high = Math.min(input.length - count, target + radius);
    let best = Math.min(target, high);
    let energy = 0;
    for (let i = 0; i < count; i += stride) energy += samples[out + i] ** 2;
    if (energy > 1e-7) {
      function score(at) {
        let dot = 0, power = 0;
        for (let i = 0; i < count; i += stride) {
          const value = input[at + i];
          dot += value * samples[out + i];
          power += value * value;
        }
        return 2 * dot / (energy + power) - 0.02 * Math.abs(at - target) / radius;
      }
      let quality = score(best);
      function search(start, end, step) {
        for (let at = start; at <= end; at += step) {
          const value = score(at);
          if (value > quality) {
            best = at;
            quality = value;
          }
        }
      }
      search(low, high, stride);
      if (stride > 1) search(Math.max(low, best - stride), Math.min(high, best + stride), 1);
    }
    for (let i = 0; i < count; i++) {
      samples[out + i] += (input[best + i] - samples[out + i]) * fade[i];
    }
    const tail = Math.min(hop, samples.length - out - count, input.length - best - count);
    samples.set(input.subarray(best + count, best + count + tail), out + count);
  }
  return output;
}

function createListener(el, request, start) {
  const file = el('book'), from = el('book-from'), to = el('book-to');
  const status = el('book-status'), player = el('book-player'), play = el('book-play');
  let context, sections = [], titles = [], clips = [], id = '', playing = false, generating = false;
  let position = 0, anchor = 0, scheduled = 0, next = 0, epoch = 0;
  const sources = new Set();
  const speedMenu = el('book-speed');
  let speed = 1;
  for (let step = 5; step <= 20; step++) {
    const value = (step / 10).toFixed(1);
    speedMenu.add(new Option(value + '×', value, step === 10, step === 10));
  }
  speedMenu.onchange = () => {
    const wasPlaying = playing;
    if (wasPlaying) pause();
    speed = Number(speedMenu.value);
    if (wasPlaying) resume();
  };

  function time(seconds) {
    return Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0');
  }

  function current() {
    return playing ? Math.max(position, Math.min(scheduled, (context.currentTime - anchor) * speed)) : position;
  }

  function render() {
    if (!clips.length) return;
    const now = current();
    const clip = clips.find(c => now < c.end) || clips.at(-1);
    const end = clips.at(-1).end;
    play.textContent = playing ? 'Pause' : 'Play';
    el('book-position').textContent = titles[clip.section] + ' · ' + time(now);
    const waiting = playing && now >= scheduled;
    el('book-buffer').textContent = waiting && generating ? 'Waiting for narration…' :
      time(end) + (generating ? ' ready · generating more…' : ' total');
    el('book-seek').max = end;
    el('book-seek').value = now;
  }

  function pause() {
    position = current();
    playing = false;
    epoch++;
    for (const source of sources) source.stop();
    sources.clear();
    render();
  }

  async function schedule() {
    const token = epoch;
    if (!playing || next >= clips.length || sources.size >= 3 || loading === token) return;
    loading = token;
    try {
      while (playing && token === epoch && next < clips.length && sources.size < 3) {
        const clip = clips[next];
        const response = await fetch('/reading?' + new URLSearchParams({id, clip: next}));
        if (!response.ok) throw new Error('Audio unavailable. Start a new reading.');
        const buffer = await context.decodeAudioData(await response.arrayBuffer());
        if (token !== epoch) return;
        const source = context.createBufferSource();
        source.buffer = stretchNarration(context, buffer, speed);
        source.connect(context.destination);
        const when = Math.max(context.currentTime + 0.005, anchor + scheduled / speed);
        anchor = when - scheduled / speed;
        sources.add(source);
        source.onended = () => {
          if (token !== epoch) return;
          sources.delete(source);
          schedule();
          finish();
        };
        source.start(when, Math.max(0, scheduled - clip.start) / speed);
        scheduled = clip.end;
        next++;
      }
    } catch (err) {
      if (token === epoch) {
        pause();
        status.textContent = err.message;
      }
    } finally {
      if (loading === token) loading = null;
    }
  }

  let loading = null;
  function finish() {
    if (playing && !generating && !sources.size && next >= clips.length && clips.length) {
      playing = false;
      position = clips.at(-1).end;
    }
    render();
  }

  function resume() {
    if (context.state !== 'running') context.resume();
    if (position >= clips.at(-1).end && !generating) position = 0;
    next = clips.findIndex(clip => clip.end > position);
    if (next < 0) next = clips.length;
    scheduled = position;
    anchor = context.currentTime - position / speed;
    playing = true;
    schedule();
    render();
  }

  function seek(seconds) {
    const keepPlaying = playing;
    pause();
    position = Math.max(0, Math.min(clips.at(-1).end, seconds));
    if (keepPlaying && (position < clips.at(-1).end || generating)) resume();
    else render();
  }

  setInterval(() => { if (playing) render(); }, 150);
  play.onclick = () => playing ? pause() : resume();
  el('book-back').onclick = () => seek(current() - 10);
  el('book-next').onclick = () => seek(current() + 10);
  el('book-seek').oninput = event => seek(event.target.valueAsNumber);

  file.onchange = async () => {
    const book = file.files[0];
    el('book-options').hidden = true;
    if (!book) return;
    status.textContent = 'Finding pages and chapters…';
    try {
      const result = await request('/api/book', {method: 'POST', body: book});
      if (book !== file.files[0]) return;
      sections = result;
      for (const menu of [from, to]) {
        menu.replaceChildren(...sections.map(({title, text}, i) =>
          new Option(title + (text ? '' : ' · no text'), i)));
      }
      from.selectedIndex = to.selectedIndex = sections.findIndex(part => part.text);
      el('book-options').hidden = false;
      status.textContent = 'Choose a range or keep both ends the same for one section.';
    } catch (err) { status.textContent = err.message; }
  };
  from.onchange = () => { to.selectedIndex = from.selectedIndex; };
  to.onchange = () => { if (to.selectedIndex < from.selectedIndex) from.selectedIndex = to.selectedIndex; };
  el('book-all').onclick = () => {
    from.selectedIndex = 0;
    to.selectedIndex = sections.length - 1;
  };
  function read(mode) {
    context ||= new AudioContext();
    if (!mode) context.resume();
    const selected = sections.slice(from.selectedIndex, to.selectedIndex + 1);
    const book = file.files[0].name.replace(/\.(pdf|epub)$/i, '');
    const names = selected.map(part => part.title);
    start('listen', {adapter: el('book-voice').value, sections: selected.map(part => part.text),
      titles: names, book, export: mode, workers: Number(el('book-workers').value)}, job => {
      pause();
      titles = names;
      id = job.id;
      clips = [];
      position = 0;
      player.hidden = true;
      el('book-files').replaceChildren();
      status.textContent = mode ? 'Creating MP3 audio…' : 'Preparing the first passage…';
    });
  }
  el('book-start').onclick = () => read(null);
  el('book-save').onclick = () => read(el('book-format').value);
  let displayed = '';
  return job => {
    if (job.files?.length && displayed !== job.id) {
      displayed = job.id;
      const list = el('book-files');
      list.textContent = 'Saved in output/' + job.output;
      for (const filename of job.files) {
        const link = document.createElement('a');
        link.href = '/mp3?' + new URLSearchParams({file: job.output + '/' + filename});
        link.download = link.textContent = filename;
        list.append(link);
      }
    }
    if (job.id !== id || job.clips.length < clips.length) return;
    const first = !clips.length;
    const wasGenerating = generating;
    generating = job.status === 'stopping' || job.status === 'running';
    while (clips.length < job.clips.length) {
      const [section, duration] = job.clips[clips.length];
      const start = clips.at(-1)?.end || 0;
      clips.push({section, start, end: start + duration});
    }
    if (first && clips.length) {
      player.hidden = false;
      if (!job.output) {
        status.textContent = '';
        resume();
      }
    }
    if (job.status === 'done' && job.output) status.textContent = 'MP3 export complete.';
    if (job.status === 'failed') status.textContent = 'Narration failed. See job details.';
    if (job.status === 'stopped' && wasGenerating) {
      pause();
      status.textContent = 'Narration stopped.';
    }
    schedule();
    finish();
  };
}
