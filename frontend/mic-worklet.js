// Microphone -> 16 kHz mono 16-bit PCM in exact 40 ms frames.
// Low-pass first (removes hiss above speech that would alias), then resample with
// linear interpolation keeping the fractional position across blocks, so the output
// rate is exactly 16 000 samples/s whatever the device rate (44.1k, 48k, 16k...).
//
// Noise gate (construction sites): the gate tracks the room's own noise floor. Frames clearly louder than it
// are speech and pass through; once speech has been quiet for 320 ms, frames are sent as digital silence.
// Gemini's turn detection then sees a clean end of speech at once, instead of waiting it out under steady
// drilling or mixer noise, which is what made replies late. The stream keeps its exact timing.
class MicProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.step = sampleRate / 16000;          // input samples per output sample
    this.pos = 0;                            // read position relative to the current block
    this.prev = 0;                           // last filtered sample of the previous block
    this.lp = 0;                             // one-pole low-pass state
    const fc = 7000;                         // cutoff (Hz)
    this.alpha = 1 - Math.exp((-2 * Math.PI * fc) / sampleRate);
    this.frame = new Int16Array(640);        // 40 ms at 16 kHz
    this.fill = 0;
    this.peak = 0;
    const o = (options && options.processorOptions) || {};
    this.gate = o.gate !== false;
    this.noise = 300;                        // running background RMS (16-bit scale)
    this.hang = 0;                           // frames left before the gate closes
    this.HANG = 8;                           // 8 x 40 ms = 320 ms after the last loud frame
  }

  rms(f) {
    let s = 0;
    for (let i = 0; i < f.length; i++) s += f[i] * f[i];
    return Math.sqrt(s / f.length);
  }

  emit() {
    let out = this.frame.slice(0);
    let open = true;
    if (this.gate) {
      const r = this.rms(out);
      // noise floor: follows quiet frames quickly, creeps up slowly under sustained noise
      this.noise = r < this.noise ? this.noise * 0.8 + r * 0.2 : this.noise * 0.995 + r * 0.005;
      const loud = r > Math.max(450, this.noise * 2.2);
      if (loud) this.hang = this.HANG; else if (this.hang > 0) this.hang--;
      open = this.hang > 0;
      if (!open) out = new Int16Array(out.length);   // digital silence, same length and timing
    }
    this.port.postMessage({ pcm: out.buffer, peak: this.peak, open, noise: Math.round(this.noise) }, [out.buffer]);
  }

  process(inputs) {
    const raw = inputs[0] && inputs[0][0];
    if (!raw) return true;
    const n = raw.length;
    const x = new Float32Array(n);
    for (let i = 0; i < n; i++) { this.lp += this.alpha * (raw[i] - this.lp); x[i] = this.lp; }

    while (this.pos < n - 1) {
      const i = Math.floor(this.pos);
      const f = this.pos - i;
      const a = i < 0 ? this.prev : x[i];
      const b = i < 0 ? x[0] : x[i + 1];
      const s = Math.max(-1, Math.min(1, a + (b - a) * f));
      this.frame[this.fill++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      this.peak = Math.max(this.peak, Math.abs(s));
      if (this.fill === this.frame.length) {
        this.emit();
        this.fill = 0; this.peak = 0;
      }
      this.pos += this.step;
    }
    this.pos -= n;
    this.prev = x[n - 1];
    return true;
  }
}
registerProcessor("mic-processor", MicProcessor);
