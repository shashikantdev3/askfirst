// Captures microphone audio as 16-bit PCM in ~40 ms chunks, at the AudioContext's rate (16 kHz).
class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Int16Array(640);
    this.n = 0;
    this.power = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    let peak = 0;
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      peak = Math.max(peak, Math.abs(s));
      this.power += s * s;
      this.buf[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.n === this.buf.length) {
        this.port.postMessage({ pcm: this.buf.buffer, peak, db: 10 * Math.log10(this.power / this.n + 1e-12) }, [this.buf.buffer]);
        this.buf = new Int16Array(640);
        this.n = 0;
        this.power = 0;
        peak = 0;
      }
    }
    return true;
  }
}
registerProcessor("pcm-capture", PcmCapture);
