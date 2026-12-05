class VoiceuRecorder extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.samples = new Float32Array(Math.floor(sampleRate * options.processorOptions.seconds));
    this.length = 0;
    this.port.onmessage = () => this.finish();
  }

  finish() {
    if (!this.samples) return;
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
      if (this.length === this.samples.length) this.finish();
    }
    return Boolean(this.samples);
  }
}

registerProcessor('voiceu-recorder', VoiceuRecorder);
