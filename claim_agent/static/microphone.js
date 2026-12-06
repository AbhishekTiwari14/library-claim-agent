// The AudioContext runs at 16 kHz. Send 32 ms of mono little-endian PCM per chunk.
class MicrophoneProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.pcm = new Int16Array(512);
    this.offset = 0;
  }
  process(inputs) {
    for (const sample of inputs[0]?.[0] ?? []) {
      const clipped = Math.max(-1, Math.min(1, sample));
      this.pcm[this.offset++] = clipped * (clipped < 0 ? 32768 : 32767);
      if (this.offset === this.pcm.length) {
        this.port.postMessage(this.pcm.buffer, [this.pcm.buffer]);
        this.pcm = new Int16Array(512);
        this.offset = 0;
      }
    }
    return true;
  }
}
registerProcessor("sweep-microphone", MicrophoneProcessor);
