export function recordingFile(samples, rate) {
  const wav = new DataView(new ArrayBuffer(44 + samples.length * 2));
  function tag(offset, text) {
    for (let i = 0; i < text.length; i++) wav.setUint8(offset + i, text.charCodeAt(i));
  }
  tag(0, 'RIFF');
  wav.setUint32(4, wav.byteLength - 8, true);
  tag(8, 'WAVEfmt ');
  wav.setUint32(16, 16, true);
  wav.setUint16(20, 1, true);
  wav.setUint16(22, 1, true);
  wav.setUint32(24, rate, true);
  wav.setUint32(28, rate * 2, true);
  wav.setUint16(32, 2, true);
  wav.setUint16(34, 16, true);
  tag(36, 'data');
  wav.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const sample = Math.max(-1, Math.min(1, samples[i]));
    wav.setInt16(44 + i * 2, sample * (sample < 0 ? 32768 : 32767), true);
  }
  return new File([wav], 'Recording ' + new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-') + '.wav',
                  {type: 'audio/wav'});
}

export async function capture(started, onPeak, {seconds = 30, minimum = 3, beforeStart} = {}) {
    const context = new AudioContext();
    let stream;
    try {
        await context.resume();
        await context.audioWorklet.addModule('/recorder-worklet.js');
        stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1}});
        await beforeStart?.();
        const node = new AudioWorkletNode(context, 'voiceu-recorder', {
            channelCount: 1, channelCountMode: 'explicit', processorOptions: {seconds, peaks: true}
        });
        const stop = () => node.port.postMessage('stop');
        const samples = await new Promise((resolve, reject) => {
            node.port.onmessage = ({data}) => {
                if (data instanceof Float32Array) resolve(data);
                else onPeak(data.peak, data.seconds);
            };
            node.onprocessorerror = () => reject(new Error('Recording failed. Please retry.'));
            stream.getAudioTracks()[0].addEventListener('ended', stop);
            context.createMediaStreamSource(stream).connect(node).connect(context.destination);
            started(stop);
        });
        if (!samples.length) throw new Error('No audio captured. Try again.');
        if (samples.length < minimum * context.sampleRate) throw new Error('Record at least 3 seconds and try again.');
        return recordingFile(samples, context.sampleRate);
    } finally {
        stream?.getTracks().forEach(track => track.stop());
        await context.close();
    }
}
