function createSingingEditor({start, audioUrl}) {
  const element = id => document.getElementById('sing-' + id);
  const noteNames = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];
  const pitches = Array.from({length: 24}, (_, index) => index + 48);
  const lengths = [0.25, 0.5, 1, 2, 4];
  const phraseLengths = [2, 4, 8, 16];
  const maximumPhrases = 8;
  const draftKey = 'voiceu.singing.draft.v1';
  const pitchName = pitch => pitch === null ? 'Rest' : noteNames[pitch % 12] + (Math.floor(pitch / 12) - 1);
  const makeOption = (label, value) => new Option(label, value);
  const tempoInput = element('tempo');
  const modeInput = element('mode');
  const phraseEditor = element('phrase-editor');
  const noteEditor = element('note-editor');
  const phraseRows = element('phrases');
  const addPhrase = element('add-phrase');
  const example = element('example');
  const octaveInput = element('octave');
  const adapterInput = element('adapter');
  const referenceInput = element('reference');
  const keys = element('keys');
  const rows = element('notes');
  const roll = element('roll');
  const preview = element('preview');
  const exportButton = element('export');
  const addRest = element('add-rest');
  const renderButton = element('render');
  let notes = [];
  let phrases = [{pitch: 60, beats: 8, lyric: ''}, {pitch: 64, beats: 8, lyric: ''}];
  let busy = false;
  let adapters = [];
  let draftAdapter = '';
  let draftReference = '';
  let audioContext;
  let previewNodes = [];
  let previewTimer;

  try {
    const draft = JSON.parse(localStorage.getItem(draftKey));
    if (draft) {
      if (Array.isArray(draft.notes)) notes = draft.notes.filter(note => note &&
        (note.pitch === null || pitches.includes(note.pitch)) && lengths.includes(note.beats) &&
        typeof note.lyric === 'string').slice(0, 32).map(note => ({...note, lyric: note.lyric.slice(0, 32)}));
      if (Array.isArray(draft.phrases)) phrases = draft.phrases.filter(phrase => phrase &&
        pitches.includes(phrase.pitch) && phraseLengths.includes(phrase.beats) &&
        typeof phrase.lyric === 'string').slice(0, maximumPhrases).map(phrase => ({
        pitch: phrase.pitch, beats: phrase.beats, lyric: phrase.lyric.slice(0, 120),
      }));
      if (['phrases', 'notes'].includes(draft.mode)) modeInput.value = draft.mode;
      if (Number.isInteger(draft.tempo) && draft.tempo >= 40 && draft.tempo <= 240) tempoInput.value = draft.tempo;
      if (['3', '4'].includes(draft.octave)) octaveInput.value = draft.octave;
      draftAdapter = typeof draft.adapter === 'string' ? draft.adapter : '';
      draftReference = typeof draft.reference === 'string' ? draft.reference : '';
    }
  } catch {
    // The editor still works when browser storage is unavailable.
  }

  function save() {
    try {
      localStorage.setItem(draftKey, JSON.stringify({
        tempo: tempoInput.valueAsNumber, octave: octaveInput.value, mode: modeInput.value, notes, phrases,
        adapter: draftAdapter, reference: draftReference,
      }));
    } catch {
      // Storage is optional for a local draft.
    }
  }

  function setVoices(availableAdapters, references) {
    adapters = availableAdapters;
    adapterInput.replaceChildren(makeOption('Choose an adapter', ''), ...adapters.map(item => makeOption(item.path, item.path)));
    referenceInput.replaceChildren(makeOption('Use saved voice', ''), ...references.map(item => makeOption(item.label, item.path)));
    adapterInput.value = adapters.some(item => item.path === draftAdapter) ? draftAdapter : '';
    referenceInput.value = references.some(item => item.path === draftReference) ? draftReference : '';
    update(busy);
  }

  function update(isBusy) {
    busy = isBusy;
    const hasPitches = notes.some(note => note.pitch !== null);
    const validTempo = Number.isInteger(tempoInput.valueAsNumber) &&
      tempoInput.valueAsNumber >= 40 && tempoInput.valueAsNumber <= 240;
    const voice = adapters.find(item => item.path === adapterInput.value);
    const validLyrics = notes.every(note => note.pitch === null || /^\S+$/.test(note.lyric.trim()));
    const validScore = modeInput.value === 'phrases'
      ? phrases.length > 0 && phrases.every(phrase => phrase.lyric.trim().length > 0)
      : hasPitches && validLyrics;
    preview.disabled = !hasPitches || !validTempo;
    exportButton.disabled = !hasPitches || !validTempo;
    renderButton.disabled = busy || !voice || (!voice.hasVoice && !referenceInput.value) ||
      !validTempo || !validScore;
    referenceInput.required = Boolean(voice && !voice.hasVoice);
    keys.querySelectorAll('button').forEach(button => button.disabled = notes.length >= 32);
    addRest.disabled = notes.length >= 32;
    addPhrase.disabled = phrases.length >= maximumPhrases;
  }

  function drawRoll() {
    const beats = notes.reduce((total, note) => total + note.beats, 0);
    let elapsed = 0;
    const bars = notes.map((note, index) => {
      const bar = document.createElement('div');
      bar.className = note.pitch === null ? 'sing-bar rest' : 'sing-bar';
      bar.style.left = (100 * elapsed / beats) + '%';
      bar.style.width = (100 * note.beats / beats) + '%';
      bar.style.top = (note.pitch === null ? 94 : 4 + (71 - note.pitch) * 3.7) + '%';
      bar.textContent = note.pitch === null ? '' : pitchName(note.pitch);
      bar.title = `Event ${index + 1} · ${pitchName(note.pitch)} · ${note.beats} beats`;
      elapsed += note.beats;
      return bar;
    });
    roll.replaceChildren(...bars);
  }

  function control(label, choices, selected, onChange) {
    const select = document.createElement('select');
    select.setAttribute('aria-label', label);
    select.append(...choices.map(([name, value]) => makeOption(name, value)));
    select.value = selected;
    select.addEventListener('change', () => onChange(select.value));
    return select;
  }

  function action(label, text, run, disabled = false) {
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('aria-label', label);
    button.textContent = text;
    button.disabled = disabled;
    button.addEventListener('click', run);
    return button;
  }

  function field(labelText, input) {
    const label = document.createElement('label');
    label.textContent = labelText;
    label.append(input);
    return label;
  }

  function drawPhrases() {
    const pitchChoices = pitches.map(pitch => [pitchName(pitch), pitch]);
    const beatChoices = phraseLengths.map(beats => [beats, beats]);
    phraseRows.replaceChildren(...phrases.map((phrase, index) => {
      const row = document.createElement('div');
      row.className = 'sing-phrase-row';
      const position = index + 1;
      const lyric = document.createElement('input');
      lyric.type = 'text';
      lyric.maxLength = 120;
      lyric.value = phrase.lyric;
      lyric.placeholder = 'Type a full lyric line';
      lyric.setAttribute('aria-label', `Phrase ${position} lyrics`);
      lyric.addEventListener('input', () => {
        phrase.lyric = lyric.value;
        save();
        update(busy);
      });
      const pitch = control(`Phrase ${position} pitch`, pitchChoices, phrase.pitch, value => {
        phrase.pitch = Number(value);
        save();
        audition(phrase.pitch);
      });
      const length = control(`Phrase ${position} length in beats`, beatChoices, phrase.beats, value => {
        phrase.beats = Number(value);
        save();
      });
      row.append(
        field(`Phrase ${position}`, lyric), field('Note', pitch), field('Beats', length),
        action(`Delete phrase ${position}`, 'Remove', () => {
          phrases.splice(index, 1);
          drawPhrases();
          const next = phraseRows.children[Math.min(index, phrases.length - 1)];
          (next?.querySelector('input') ?? addPhrase).focus();
        }),
      );
      return row;
    }));
    update(busy);
    save();
  }

  function showMode() {
    const phraseMode = modeInput.value === 'phrases';
    phraseEditor.hidden = !phraseMode;
    noteEditor.hidden = phraseMode;
    if (phraseMode) stopPreview();
    update(busy);
    save();
  }

  function move(from, to) {
    const [note] = notes.splice(from, 1);
    notes.splice(to, 0, note);
    drawScore();
    rows.children[to].querySelector('select').focus();
  }

  function drawScore() {
    rows.replaceChildren(...notes.map((note, index) => {
      const row = document.createElement('tr');
      const position = index + 1;
      row.insertCell().textContent = position;
      row.insertCell().append(control(
        `Note ${position} pitch`, [['Rest', 'rest'], ...pitches.map(pitch => [pitchName(pitch), pitch])],
        note.pitch === null ? 'rest' : note.pitch, value => {
          note.pitch = value === 'rest' ? null : Number(value);
          if (note.pitch !== null && !note.lyric) note.lyric = 'la';
          drawScore();
          rows.children[index].querySelector('select').focus();
        },
      ));
      row.insertCell().append(control(
        `Note ${position} length in beats`, lengths.map(beats => [beats, beats]), note.beats, value => {
          note.beats = Number(value);
          drawRoll();
          save();
        },
      ));
      const lyric = document.createElement('input');
      lyric.type = 'text';
      lyric.maxLength = 32;
      lyric.value = note.pitch === null ? '' : note.lyric;
      lyric.placeholder = 'la';
      lyric.autocomplete = 'off';
      lyric.setAttribute('aria-label', `Note ${position} lyric`);
      lyric.disabled = note.pitch === null;
      lyric.addEventListener('input', () => {
        note.lyric = lyric.value;
        save();
        update(busy);
      });
      row.insertCell().append(lyric);
      const controls = row.insertCell();
      controls.className = 'sing-row-actions';
      controls.append(
        action(`Move note ${position} earlier`, '↑', () => move(index, index - 1), index === 0),
        action(`Move note ${position} later`, '↓', () => move(index, index + 1), index === notes.length - 1),
        action(`Delete note ${position}`, '×', () => {
          notes.splice(index, 1);
          drawScore();
          const next = rows.children[Math.min(index, notes.length - 1)];
          if (next) next.querySelector('select').focus();
          else keys.querySelector('button')?.focus();
        }),
      );
      return row;
    }));
    drawRoll();
    update(busy);
    save();
  }

  function append(pitch) {
    if (notes.length >= 32) return;
    notes.push({pitch, beats: 1, lyric: pitch === null ? '' : 'la'});
    drawScore();
    if (pitch !== null) audition(pitch);
  }

  function drawKeys() {
    const octave = Number(octaveInput.value);
    const first = (octave + 1) * 12;
    const white = [];
    const black = [];
    noteNames.forEach((name, offset) => {
      const pitch = first + offset;
      const isBlack = name.includes('♯');
      const button = action(pitchName(pitch), pitchName(pitch), () => append(pitch));
      button.className = 'sing-key ' + (isBlack ? 'black' : 'white');
      button.style.left = (100 * white.length / 7) + '%';
      (isBlack ? black : white).push(button);
    });
    keys.replaceChildren(...white, ...black);
    update(busy);
  }

  async function getAudioContext() {
    if (!audioContext) audioContext = new AudioContext();
    await audioContext.resume();
    return audioContext;
  }

  function tone(context, pitch, at, duration) {
    const oscillator = context.createOscillator();
    const volume = context.createGain();
    oscillator.frequency.value = 440 * 2 ** ((pitch - 69) / 12);
    const edge = Math.min(0.04, duration / 3);
    volume.gain.setValueAtTime(0, at);
    volume.gain.linearRampToValueAtTime(0.18, at + edge);
    volume.gain.setValueAtTime(0.18, at + duration - edge);
    volume.gain.linearRampToValueAtTime(0, at + duration);
    oscillator.connect(volume).connect(context.destination);
    oscillator.start(at);
    oscillator.stop(at + duration);
    oscillator.onended = () => {
      oscillator.disconnect();
      volume.disconnect();
    };
    return oscillator;
  }

  async function audition(pitch) {
    try {
      const context = await getAudioContext();
      tone(context, pitch, context.currentTime, 0.22);
    } catch (error) {
      console.warn('Keyboard preview is unavailable.', error);
    }
  }

  function stopPreview() {
    clearTimeout(previewTimer);
    previewTimer = undefined;
    for (const oscillator of previewNodes) oscillator.stop();
    previewNodes = [];
    preview.textContent = 'Preview melody';
  }

  async function previewMelody() {
    if (previewTimer !== undefined) {
      stopPreview();
      return;
    }
    try {
      const context = await getAudioContext();
      const secondsPerBeat = 60 / tempoInput.valueAsNumber;
      let when = context.currentTime + 0.04;
      for (const {pitch, beats} of notes) {
        const duration = beats * secondsPerBeat;
        if (pitch !== null) previewNodes.push(tone(context, pitch, when, duration));
        when += duration;
      }
      preview.textContent = 'Stop preview';
      previewTimer = setTimeout(stopPreview, (when - context.currentTime) * 1000);
    } catch (error) {
      console.warn('Melody preview is unavailable.', error);
    }
  }

  // MIDI encodes the tempo and each event's delta time in a single track.
  function variableLength(value) {
    const bytes = [value & 127];
    while ((value >>= 7) > 0) bytes.unshift((value & 127) | 128);
    return bytes;
  }

  function exportMidi() {
    const ticksPerBeat = 480;
    const microseconds = Math.round(60_000_000 / tempoInput.valueAsNumber);
    const track = [0, 255, 81, 3, (microseconds >> 16) & 255, (microseconds >> 8) & 255, microseconds & 255];
    const encoder = new TextEncoder();
    let pending = 0;
    for (const {pitch, beats, lyric} of notes) {
      const duration = beats * ticksPerBeat;
      if (pitch === null) {
        pending += duration;
      } else {
        const text = encoder.encode(lyric.trim());
        track.push(...variableLength(pending), 255, 5, ...variableLength(text.length), ...text);
        track.push(0, 144, pitch, 96, ...variableLength(duration), 128, pitch, 0);
        pending = 0;
      }
    }
    track.push(...variableLength(pending), 255, 47, 0);
    const data = new Uint8Array(22 + track.length);
    data.set([77, 84, 104, 100, 0, 0, 0, 6, 0, 0, 0, 1, ticksPerBeat >> 8, ticksPerBeat & 255]);
    data.set([77, 84, 114, 107], 14);
    new DataView(data.buffer).setUint32(18, track.length);
    data.set(track, 22);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([data], {type: 'audio/midi'}));
    link.download = 'voiceu-melody.mid';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function play(file) {
    const url = audioUrl(file);
    element('player').src = url;
    element('download').href = url;
    element('download').download = file.split('/').pop();
    element('output').hidden = false;
  }

  octaveInput.addEventListener('change', () => {
    drawKeys();
    save();
  });
  tempoInput.addEventListener('input', () => {
    update(busy);
    save();
  });
  adapterInput.addEventListener('change', () => {
    draftAdapter = adapterInput.value;
    update(busy);
    save();
  });
  referenceInput.addEventListener('change', () => {
    draftReference = referenceInput.value;
    update(busy);
    save();
  });
  addRest.addEventListener('click', () => append(null));
  modeInput.addEventListener('change', showMode);
  addPhrase.addEventListener('click', () => {
    if (phrases.length >= maximumPhrases) return;
    phrases.push({pitch: 60, beats: 8, lyric: ''});
    drawPhrases();
    phraseRows.lastElementChild.querySelector('input').focus();
  });
  example.addEventListener('click', () => {
    phrases = [
      {pitch: 60, beats: 8, lyric: 'Twinkle twinkle little star'},
      {pitch: 64, beats: 8, lyric: 'How I wonder what you are'},
    ];
    drawPhrases();
    phraseRows.querySelector('input').focus();
  });
  preview.addEventListener('click', previewMelody);
  exportButton.addEventListener('click', exportMidi);
  element('form').addEventListener('submit', event => {
    event.preventDefault();
    if (renderButton.disabled) return;
    const score = {tempo: tempoInput.valueAsNumber};
    if (modeInput.value === 'phrases') {
      score.phrases = phrases.map(phrase => ({...phrase, lyric: phrase.lyric.trim()}));
    } else {
      score.notes = notes.map(note => ({...note, lyric: note.pitch === null ? '' : note.lyric.trim()}));
    }
    start('sing', {adapter: adapterInput.value, reference: referenceInput.value, score});
  });
  drawKeys();
  drawScore();
  drawPhrases();
  showMode();
  return {setVoices, update, play};
}
