// Capture mono PCM rather than browser-specific WebM, which the speech API does not accept.
class AudioReplyPlayer {
  constructor() { this.version = 0; this.context = null; }
  async unlock() {
    this.context ||= new AudioContext({ latencyHint: 'interactive' });
    await this.context.resume();
  }
  stop() {
    this.version++;
    if (this.source) {
      this.source.onended = null;
      try { this.source.stop(); } catch {}
      this.source.disconnect(); this.source = null;
    }
    this.finish?.(false); this.finish = null;
  }
  async play(bytes, onStart = () => {}) {
    this.stop(); const version = this.version;
    await this.unlock();
    if (version !== this.version) return false;
    const buffer = await this.context.decodeAudioData(bytes);
    if (version !== this.version) return false;
    return new Promise(resolve => {
      const source = this.context.createBufferSource(); source.buffer = buffer;
      source.connect(this.context.destination); this.source = source; this.finish = resolve;
      source.onended = () => { source.disconnect(); if (this.source === source) this.source = null; this.finish = null; resolve(true); };
      // Schedule only after decoding and resuming, always from sample zero.
      source.start(this.context.currentTime + 0.06, 0);
      onStart(buffer.duration);
    });
  }
}
window.AudioReplyPlayer = AudioReplyPlayer;

class WavRecorder {
  async start(onAutoStop) {
    this.parts = []; this.frames = 0; this.heardSpeech = false; this.started = performance.now();
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
      this.context = new AudioContext({ sampleRate: 16000 });
      await this.context.audioWorklet.addModule('/recorder-worklet.js');
      this.source = this.context.createMediaStreamSource(this.stream);
      this.capture = new AudioWorkletNode(this.context, 'chotu-capture');
      this.gain = this.context.createGain(); this.gain.gain.value = 0;
      this.source.connect(this.capture); this.capture.connect(this.gain); this.gain.connect(this.context.destination);
      this.capture.port.onmessage = ({ data }) => {
        this.parts.push(data); this.frames += data.length;
        let energy = 0; for (const value of data) energy += value * value;
        if (Math.sqrt(energy / data.length) > 0.018) { this.heardSpeech = true; this.lastSpeech = performance.now(); }
      };
      this.timer = setInterval(() => {
        const elapsed = performance.now() - this.started;
        if (elapsed > 25000 || (this.heardSpeech && elapsed > 1500 && performance.now() - this.lastSpeech > 1600)) onAutoStop();
      }, 200);
      await this.context.resume();
    } catch (error) { await this.cleanup(); throw error; }
  }
  async cleanup() {
    clearInterval(this.timer);
    this.stream?.getTracks().forEach(track => track.stop());
    this.source?.disconnect(); this.capture?.disconnect(); this.gain?.disconnect();
    if (this.context && this.context.state !== 'closed') await this.context.close();
  }
  async stop() {
    const sampleRate = this.context.sampleRate;
    await this.cleanup();
    const samples = new Float32Array(this.frames);
    let position = 0; for (const part of this.parts) { samples.set(part, position); position += part.length; }
    const ratio = sampleRate / 16000;
    const count = Math.floor(samples.length / ratio);
    const buffer = new ArrayBuffer(44 + count * 2); const view = new DataView(buffer);
    const word = (offset, text) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
    word(0, 'RIFF'); view.setUint32(4, 36 + count * 2, true); word(8, 'WAVE'); word(12, 'fmt ');
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, 16000, true); view.setUint32(28, 32000, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    word(36, 'data'); view.setUint32(40, count * 2, true);
    for (let i = 0; i < count; i++) { const sample = Math.max(-1, Math.min(1, samples[Math.floor(i * ratio)])); view.setInt16(44 + i * 2, sample * (sample < 0 ? 32768 : 32767), true); }
    return new Blob([buffer], { type: 'audio/wav' });
  }
}
window.WavRecorder = WavRecorder;
