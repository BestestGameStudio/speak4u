class VoiceuRecorder extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.samples = new Float32Array(Math.floor(sampleRate * options.processorOptions.seconds));
    this.length = 0;
    this.peakSize = options.processorOptions.peaks ? Math.round(sampleRate / 30) : 0;
    this.nextPeak = this.peakSize;
    this.port.onmessage = () => this.finish();
  }

  sendPeak(end) {
    let peak = 0;
    for (let i = this.nextPeak - this.peakSize; i < end; i++) {
      peak = Math.max(peak, Math.abs(this.samples[i]));
    }
    this.port.postMessage({peak, seconds: end / sampleRate});
    this.nextPeak += this.peakSize;
  }

  finish() {
    if (!this.samples) return;
    if (this.peakSize && this.length % this.peakSize) this.sendPeak(this.length);
    const audio = this.samples.subarray(0, this.length);
    this.samples = null;
    this.port.postMessage(audio, [audio.buffer]);
  }

  process(inputs) {
    if (!this.samples) return false;
    const channel = inputs[0]?.[0];
    if (channel) {
      const count = Math.min(channel.length, this.samples.length - this.length);
      this.samples.set(channel.subarray(0, count), this.length);
      this.length += count;
      if (this.peakSize && this.length >= this.nextPeak) this.sendPeak(this.nextPeak);
      if (this.length === this.samples.length) this.finish();
    }
    return Boolean(this.samples);
  }
}

registerProcessor('voiceu-recorder', VoiceuRecorder);
