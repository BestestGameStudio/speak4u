export function createDub({ createTimeline, follow, decorate = () => {}, onBusy = () => {}, onReset = () => {} } = {}) {
  const $ = id => document.getElementById(id);
  const fileInput = $('dub-file');
  if (!fileInput) return;
  for (let count = 1; count <= 12; count++) $('dub-speaker-count').add(new Option(String(count), String(count)));
  let uploadId = '';
  let segments = [];
  let speakers = [];
  let voices = [];
  let assignments = Object.create(null);
  let running = false;
  let previewUrl = '';
  let sampleStop = null;
  let videoDuration = NaN;
  let saveTimer = null;
  let editVersion = 0;
  let savedVersion = 0;
  let saving = false;
  let loadingProject = false;
  const preview = $('dub-preview');
  const output = $('dub-player');
  preview.onplay = () => output.pause();
  output.onplay = () => preview.pause();

  async function json(path, options) {
    const response = await fetch(path, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Request failed.');
    return data;
  }
  function status(message) { $('dub-status').textContent = message; }
  function projectStatus(message) { $('dub-project-status').textContent = message; }
  function parseTime(value) { return value == null || value === '' ? NaN : Number(value); }
  function formatTime(value) { const number = parseTime(value); return Number.isFinite(number) ? number.toFixed(3) : ''; }
  function changed() {
    if (loadingProject || !uploadId) return;
    editVersion++;
    $('dub-save').disabled = false;
    projectStatus('Unsaved changes. Saving automatically…');
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => saveProject(), 800);
  }
  async function saveProject() {
    clearTimeout(saveTimer);
    if (!uploadId || saving || savedVersion === editVersion) return savedVersion === editVersion;
    saving = true;
    const version = editVersion;
    const payload = {id: uploadId, segments, speakers, voices: assignments};
    try {
      await json('/api/dub/project', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
      savedVersion = version;
      $('dub-save').disabled = savedVersion === editVersion;
      projectStatus(savedVersion === editVersion ? 'All edits saved.' : 'Saving the latest edits…');
      await refreshProjects();
      if (savedVersion !== editVersion) saveTimer = setTimeout(() => saveProject(), 0);
      return true;
    } catch (error) {
      projectStatus(`Save failed: ${error.message}. Use Save now to retry.`);
      return false;
    } finally { saving = false; }
  }
  async function refreshProjects() {
    try {
      const result = await json('/api/dub/projects');
      const select = $('dub-projects');
      const selected = uploadId;
      select.replaceChildren(new Option('Open a saved project…', ''));
      for (const project of result.projects || []) {
        const when = project.updated ? ` · ${new Date(project.updated).toLocaleString()}` : '';
        select.add(new Option(`${project.name}${when}`, project.id));
      }
      if (selected && [...select.options].some(option => option.value === selected)) select.value = selected;
    } catch (error) { projectStatus(`Could not load saved projects: ${error.message}`); }
  }
  async function openProject(id) {
    if (!id || id === uploadId) return;
    if (savedVersion !== editVersion && !await saveProject()) {
      $('dub-projects').value = uploadId || '';
      return;
    }
    try {
      loadingProject = true;
      const project = await json('/api/dub/project?id=' + encodeURIComponent(id));
      if (previewUrl) { URL.revokeObjectURL(previewUrl); previewUrl = ''; }
      clearAnalysis();
      fileInput.value = '';
      uploadId = project.id; videoDuration = Number(project.duration);
      segments = Array.isArray(project.segments) ? project.segments.map(segment => ({...segment,
        start: segment.start == null || segment.start === '' ? NaN : Number(segment.start),
        end: segment.end == null || segment.end === '' ? NaN : Number(segment.end),
      })) : [];
      speakers = Array.isArray(project.speakers) ? project.speakers : [];
      assignments = Object.assign(Object.create(null), project.voices || {});
      await loadVoices();
      const known = new Set(voices.map(item => item.path));
      const missing = Object.values(assignments).filter(path => !known.has(path));
      $('dub-preview').src = '/api/dub/source?id=' + encodeURIComponent(id);
      $('dub-preview-wrap').hidden = false;
      $('dub-file-name').textContent = project.name;
      status('');
      $('dub-editor').hidden = false;
      renderSpeakers(); drawSegments();
      editVersion = savedVersion = 0;
      $('dub-save').disabled = true;
      $('dub-projects').value = id;
      projectStatus(missing.length ? `${missing.length} saved voice assignment(s) are unavailable. Choose a replacement to continue.` : 'Project loaded. Edits save automatically.');
      state(false);
    } catch (error) {
      $('dub-projects').value = uploadId || '';
      projectStatus(`Could not open project: ${error.message}`);
    } finally { loadingProject = false; }
  }
  function state(disabled) {
    running = disabled;
    onBusy(disabled);
    $('dub-analyze').disabled = disabled || !fileInput.files[0];
    $('dub-add-speaker').disabled = disabled;
    $('dub-editor').querySelectorAll('input, select, textarea, button').forEach(control => {
      control.disabled = disabled || (control.dataset.sampleButton === 'true' && control.dataset.hasSample !== 'true');
    });
    $('dub-file').disabled = disabled;
    $('dub-projects').disabled = disabled;
    $('dub-refresh-projects').disabled = disabled;
    $('dub-save').disabled = disabled || !uploadId || savedVersion === editVersion;
    const validTiming = updateValidation();
    $('dub-render').disabled = disabled || !uploadId || !activeSpeakers().length || !validTiming;
  }
  function recorded(line) { return line.take && line.useTake !== false; }
  function activeSpeakers() {
    return [...new Set(segments.map(segment => segment.speaker).filter(speaker => speakers.includes(speaker)))];
  }
  function renderSpeakers() {
    const host = $('dub-speakers');
    host.replaceChildren();
    for (const [speakerIndex, speaker] of speakers.entries()) {
      const row = document.createElement('div'); row.className = 'grid'; row.style.minWidth = '0';
      const name = document.createElement('label'); name.textContent = 'Speaker name'; name.style.minWidth = '0';
      const input = document.createElement('input'); input.value = speaker; input.maxLength = 80;
      input.onchange = () => {
        const renamed = input.value.trim() || speaker;
        if (renamed === speaker) { input.value = speaker; return; }
        if (speakers.some((name, index) => name.toLocaleLowerCase() === renamed.toLocaleLowerCase() && index !== speakerIndex)) {
          status('Speaker names must be unique.'); input.value = speaker; return;
        }
        const mapped = assignments[speaker];
        speakers[speakerIndex] = renamed;
        if (mapped) assignments[renamed] = mapped;
        delete assignments[speaker];
        segments.forEach(segment => { if (segment.speaker === speaker) segment.speaker = renamed; });
        renderSpeakers(); drawSegments(); changed();
      };
      name.append(input);
      const count = segments.filter(segment => segment.speaker === speaker).length;
      const voiceWrap = document.createElement('div'); voiceWrap.className = 'stack'; voiceWrap.style.minWidth = '0';
      const voice = document.createElement('label'); voice.textContent = `Voice · ${count} ${count === 1 ? 'line' : 'lines'}`; voice.style.minWidth = '0';
      const select = document.createElement('select'); select.dataset.speaker = speaker;
      select.add(new Option('Choose a voice', ''));
      for (const item of voices) {
        if (item.hidden && item.path !== assignments[speaker]) continue;
        select.add(new Option(item.name, item.path));
      }
      const previousVoice = assignments[speaker];
      if (previousVoice && !voices.some(item => item.path === previousVoice)) select.add(new Option(`Unavailable · ${voiceName(previousVoice)}`, previousVoice));
      select.value = assignments[speaker] || '';
      select.onchange = () => { assignments[speaker] = select.value; changed(); };
      voice.append(select);
      const lines = segments.filter(segment => segment.speaker === speaker);
      const sample = lines.find(segment => Number(segment.end) - Number(segment.start) >= 2 && Number(segment.end) - Number(segment.start) <= 5)
        || lines
          .sort((a, b) => (Number(b.end) - Number(b.start)) - (Number(a.end) - Number(a.start)))[0];
      const listen = document.createElement('button'); listen.type = 'button'; listen.textContent = 'Play sample';
      listen.dataset.sampleButton = 'true'; listen.dataset.hasSample = String(Boolean(sample)); listen.disabled = !sample || running;
      listen.title = sample ? `Play ${Number(sample.start).toFixed(2)}–${Number(sample.end).toFixed(2)} s from original` : 'No dialogue line for this speaker yet';
      listen.onclick = () => {
        playWindow(sample, 5);
      };
      voiceWrap.append(voice, listen); row.append(name, voiceWrap); host.append(row);
    }
    decorate(host);
  }
  const timeline = createTimeline?.({
    preview, playWindow, cancelSamplePlayback, projectId: () => uploadId, originalOnly: () => !!sampleStop,
    edit() { updateValidation(); changed(); },
    redraw(selected) { renderSpeakers(); drawSegments(selected); changed(); }
  });
  function drawSegments(selected) {
    segments.sort((a, b) => parseTime(a.start) - parseTime(b.start) || parseTime(a.end) - parseTime(b.end));
    if (timeline) {
      timeline.draw(segments, speakers, videoDuration, selected);
      updateValidation();
      return;
    }
    const host = $('dub-segments'); host.replaceChildren();
    segments.forEach((segment, index) => {
      const row = document.createElement('div'); row.className = 'dub-segment'; row.style.minWidth = '0';
      row._segmentRef = segment;
      const seek = document.createElement('button'); seek.type = 'button'; seek.className = 'dub-time';
      seek.textContent = `${formatTime(segment.start) || '—'}–${formatTime(segment.end) || '—'} s`;
      seek.title = 'Preview this line'; seek.onclick = () => playWindow(segment);
      const timing = document.createElement('div'); timing.className = 'dub-time-edit';
      const startLabel = document.createElement('label'); startLabel.textContent = 'Start (seconds)';
      const startInput = document.createElement('input'); startInput.type = 'number'; startInput.min = '0'; startInput.step = '0.001'; startInput.value = formatTime(segment.start);
      startInput.setAttribute('aria-label', `Segment ${index + 1} start seconds`);
      startInput.oninput = () => { segment.start = parseTime(startInput.value); segment.manualTiming = true; seek.textContent = `${formatTime(segment.start) || '—'}–${formatTime(segment.end) || '—'} s`; updateValidation(); changed(); };
      startLabel.append(startInput);
      const endLabel = document.createElement('label'); endLabel.textContent = 'End (seconds)';
      const endInput = document.createElement('input'); endInput.type = 'number'; endInput.min = '0'; endInput.step = '0.001'; endInput.value = formatTime(segment.end);
      endInput.setAttribute('aria-label', `Segment ${index + 1} end seconds`);
      endInput.oninput = () => { segment.end = parseTime(endInput.value); segment.manualTiming = true; seek.textContent = `${formatTime(segment.start) || '—'}–${formatTime(segment.end) || '—'} s`; updateValidation(); changed(); };
      endLabel.append(endInput); timing.append(startLabel, endLabel);
      const timeActions = document.createElement('div'); timeActions.className = 'dub-time-actions';
      const setStart = document.createElement('button'); setStart.type = 'button'; setStart.textContent = 'Set start to preview';
      setStart.onclick = () => { segment.start = $('dub-preview').currentTime; segment.manualTiming = true; drawSegments(); changed(); };
      const setEnd = document.createElement('button'); setEnd.type = 'button'; setEnd.textContent = 'Set end to preview';
      setEnd.onclick = () => { segment.end = $('dub-preview').currentTime; segment.manualTiming = true; drawSegments(); changed(); };
      timeActions.append(setStart, setEnd);
      const text = document.createElement('textarea'); text.value = segment.text || ''; text.setAttribute('aria-label', `Segment ${index + 1} text`); text.oninput = () => { segment.text = text.value; updateValidation(); changed(); };
      const who = document.createElement('label'); who.textContent = 'Speaker'; who.style.minWidth = '0';
      const select = document.createElement('select'); speakers.forEach(speaker => select.add(new Option(speaker, speaker)));
      select.value = segment.speaker || speakers[0] || ''; select.onchange = () => { segment.speaker = select.value; renderSpeakers(); drawSegments(); state(running); changed(); };
      who.append(select);
      const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Remove'; remove.setAttribute('aria-label', `Remove segment ${index + 1}`);
      remove.onclick = () => { segments.splice(segments.indexOf(segment), 1); renderSpeakers(); drawSegments(); state(false); changed(); };
      const insert = document.createElement('button'); insert.type = 'button'; insert.textContent = 'Insert line after'; insert.onclick = () => addLine(segment);
      const actions = document.createElement('div'); actions.className = 'dub-line-actions'; actions.append(insert, remove);
      row.append(seek, who, timing, timeActions, text, actions); host.append(row);
    });
    decorate(host);
    updateValidation();
  }
  function addLine(after = null) {
    if (!speakers.length) speakers.push('Speaker 1');
    const duration = Number.isFinite(videoDuration) ? videoDuration : (Number.isFinite($('dub-preview').duration) ? $('dub-preview').duration : Infinity);
    const index = after ? segments.indexOf(after) : -1;
    let start = after ? Number(after.end) : Math.max(0, Number($('dub-preview').currentTime) || 0);
    if (!after) {
      const previous = [...segments].filter(item => Number(item.start) <= start).sort((a, b) => Number(b.end) - Number(a.end))[0];
      if (previous && start < Number(previous.end)) start = Number(previous.end);
    }
    const next = index >= 0 ? segments[index + 1] : segments.find(item => Number(item.start) >= start);
    const end = Math.min(start + 2, duration, next ? Number(next.start) : duration);
    if (timeline && end <= start) {
      status('Move the playhead into a gap or split a line to make room.');
      return;
    }
    const segment = {start, end, text:'', speaker:after?.speaker || speakers[0], manualTiming:true};
    if (after) segments.splice(index + 1, 0, segment); else segments.push(segment);
    renderSpeakers(); drawSegments(segment); state(false); changed();
    if (timeline) return $('line-text').focus();
    const input = [...$('dub-segments').querySelectorAll('.dub-segment')].find(row => row._segmentRef === segment)?.querySelector('textarea');
    if (input) input.focus();
  }
  function updateValidation() {
    const messages = [];
    const duration = Number.isFinite(videoDuration) ? videoDuration : $('dub-preview').duration;
    const ordered = [...segments].sort((a, b) => parseTime(a.start) - parseTime(b.start));
    ordered.forEach((segment, index) => {
      const start = parseTime(segment.start), end = parseTime(segment.end);
      if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start) messages.push(`Line ${index + 1} needs a valid start and an end after it.`);
      else if (Number.isFinite(duration) && end > duration) messages.push(`Line ${index + 1} ends past the video duration (${duration.toFixed(3)} s).`);
      if (!recorded(segment) && !String(segment.text || '').trim()) messages.push(`Line ${index + 1} needs transcript text.`);
      if (index && Number.isFinite(start) && start < parseTime(ordered[index - 1].end)) messages.push(`Line ${index + 1} overlaps the previous line. Adjust the times so lines do not overlap.`);
    });
    const target = $('dub-validation'); target.textContent = [...new Set(messages)].join(' '); target.hidden = messages.length === 0;
    $('dub-render').disabled = running || !uploadId || !activeSpeakers().length || messages.length > 0;
    return messages.length === 0;
  }
  $('dub-add-line').onclick = () => addLine();
  function cancelSamplePlayback() {
    const player = $('dub-preview');
    if (sampleStop) { player.removeEventListener('timeupdate', sampleStop); sampleStop = null; }
  }
  preview.addEventListener('pause', cancelSamplePlayback);
  function playWindow(segment, maxDuration = Infinity) {
    cancelSamplePlayback();
    const player = $('dub-preview');
    const start = parseTime(segment.start);
    const end = Math.min(parseTime(segment.end), start + maxDuration);
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start || (Number.isFinite(videoDuration) && end > videoDuration)) {
      status('This line has invalid timing. Fix its start and end before previewing.'); return;
    }
    player.currentTime = start;
    sampleStop = () => {
      if (player.currentTime >= end || player.ended) {
        player.pause(); cancelSamplePlayback();
      }
    };
    player.addEventListener('timeupdate', sampleStop);
    player.play().catch(() => cancelSamplePlayback());
  }
  function voiceName(path) {
    return path.replace(/\/checkpoints\/.*$/, '').replace(/\/(?:final_adapter|adapters)$/, '');
  }
  async function loadVoices() {
    const inventory = await json('/api/inventory');
    const saved = inventory.adapters.filter(item => item.hasVoice);
    const paths = new Set(saved.map(item => item.path));
    voices = saved.map(({path, checkpoint}) => {
      const name = voiceName(path);
      const duplicate = path.endsWith('/adapters') && paths.has(name + '/final_adapter');
      // Keep an existing project's exact voice binding until the user changes it.
      const hidden = checkpoint || duplicate;
      return {path, hidden, name: hidden ? name + ' · Previous selection' : name};
    });
  }
  function clearAnalysis() {
    onReset();
    uploadId = ''; segments = []; speakers = []; assignments = Object.create(null); videoDuration = NaN;
    $('dub-editor').hidden = true; $('dub-output').hidden = true;
    cancelSamplePlayback();
    if (timeline) timeline.reset();
    else $('dub-segments').replaceChildren();
    $('dub-speakers').replaceChildren();
    $('dub-player').removeAttribute('src'); $('dub-player').load();
  }
  function track(job) {
    return follow ? follow(job) : pollJob(job.action, job.dubId);
  }
  function pollJob(action, id) {
    return new Promise((resolve, reject) => {
      const timer = setInterval(async () => {
        try {
          const job = await json('/api/job');
          if (!job || job.action !== action || job.dubId !== id) {
            clearInterval(timer); reject(new Error('This job was replaced by another task.')); return;
          }
          if (['running', 'stopping'].includes(job.status)) return;
          clearInterval(timer); resolve(job);
        } catch (error) { clearInterval(timer); reject(error); }
      }, 1200);
    });
  }

  fileInput.onchange = async () => {
    if (uploadId && savedVersion !== editVersion && !await saveProject()) {
      fileInput.value = '';
      projectStatus('Kept the open project because its changes could not be saved. Retry Save now before switching videos.');
      return;
    }
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = '';
    clearAnalysis();
    const file = fileInput.files[0];
    $('dub-file-name').textContent = file?.name || '';
    if (file) {
      previewUrl = URL.createObjectURL(file);
      $('dub-preview').src = previewUrl;
      $('dub-preview-wrap').hidden = false;
      status('Analyze the video to find dialogue.');
    } else {
      $('dub-preview-wrap').hidden = true;
      status('Choose a video to begin.');
    }
    state(false);
  };
  $('dub-add-speaker').onclick = () => {
    let n = 1; while (speakers.some(speaker => speaker.toLocaleLowerCase() === `speaker ${n}`.toLocaleLowerCase())) n++;
    speakers.push(`Speaker ${n}`); renderSpeakers(); drawSegments(); state(false); changed();
  };
  $('dub-analyze').onclick = async () => {
    const file = fileInput.files[0]; if (!file) return;
    if (file.size > 512 * 1024 * 1024) { status('Choose a video smaller than 512 MiB.'); return; }
    clearAnalysis(); state(true); status('Uploading video and analyzing dialogue…');
    try {
      const uploaded = await json('/api/dub/upload?filename=' + encodeURIComponent(file.name), {method:'POST', headers:{'Content-Type':'application/octet-stream'}, body:file});
      uploadId = uploaded.id;
      const requestedCount = $('dub-speaker-count').value;
      const transcriptionHint = $('dub-hint').value.trim().slice(0, 500);
      const started = await json('/api/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({action:'dub-analyze', id:uploadId, speakerCount: requestedCount ? Number(requestedCount) : null, transcriptionHint})});
      status('Analyzing dialogue…');
      const job = await track(started);
      if (job.status !== 'done') { state(false); status('Analysis ' + job.status + '. Check the job log for details.'); return; }
      const result = await json('/api/dub/transcript?id=' + encodeURIComponent(uploadId));
      segments = result.segments || []; speakers = [...new Set(segments.map(segment => segment.speaker).filter(Boolean))];
      if (Number.isFinite(result.duration)) videoDuration = result.duration;
      await loadVoices(); $('dub-editor').hidden = false; renderSpeakers(); drawSegments();
      editVersion = savedVersion = 0;
      changed();
      if (!segments.length) status('No dialogue was detected. Try another video.');
      else if (timeline) status('Select a line to record your voice or assign a generated voice below.');
      else if (!voices.some(item => !item.hidden)) status('Transcript ready, but no saved voices are available. Save a voice, then reload this page.');
      else status('Transcript ready. Assign a saved voice to each speaker.');
      state(false);
    } catch (error) { state(false); status(error.message); }
  };
  $('dub-render').onclick = async () => {
    if (!updateValidation()) { status('Fix the transcript timing warnings before rendering.'); return; }
    const used = activeSpeakers();
    if (!used.length) { status('Assign a speaker to at least one dialogue segment.'); return; }
    const mapped = Object.create(null);
    for (const speaker of used) {
      if (!segments.some(line => line.speaker === speaker && !recorded(line))) continue;
      if (!assignments[speaker]) { status(`Choose a saved voice for ${speaker}.`); return; }
      mapped[speaker] = assignments[speaker];
    }
    state(true); status('Rendering dubbed video…'); $('dub-output').hidden = true;
    try {
      const started = await json('/api/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({action:'dub-render', id:uploadId, segments, voices:mapped})});
      const job = await track(started); state(false);
      if (job.status !== 'done') { status('Render ' + job.status + '. Check the job log for details.'); return; }
      showVideo(uploadId);
    } catch (error) { state(false); status(error.message); }
  };
  $('dub-save').onclick = () => saveProject();
  $('dub-refresh-projects').onclick = () => refreshProjects();
  $('dub-projects').onchange = () => openProject($('dub-projects').value);
  window.addEventListener('pagehide', () => {
    if (!uploadId || savedVersion === editVersion) return;
    clearTimeout(saveTimer);
    fetch('/api/dub/project', {
      method: 'POST', keepalive: true, headers: {'Content-Type':'application/json'},
      body: JSON.stringify({id:uploadId, segments, speakers, voices:assignments}),
    }).catch(() => {});
  });
  function showVideo(id) {
    const url = '/api/dub/video?id=' + encodeURIComponent(id) + '&t=' + Date.now();
    $('dub-player').src = url; $('dub-download').href = url; $('dub-output').hidden = false;
    status('Dubbed video is ready.');
  }
  const ready = refreshProjects();
  return {
    async resume(job) {
      state(true);
      try {
        const finished = await track(job);
        await ready;
        if (job.status !== 'done') await refreshProjects();
        await openProject(finished.dubId);
        if ($('dub-editor').hidden) return;
        if (finished.action === 'dub-render') showVideo(finished.dubId);
        else status('Select a line to record your voice or assign a generated voice below.');
      } catch (error) { status(error.message); }
      finally { state(false); }
    }
  };
}
