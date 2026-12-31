// Records raw samples from the microphone, with the browser's clean-up turned off so that faint sounds survive.
const WORKLET = `registerProcessor("tap", class extends AudioWorkletProcessor {
  process([input]) { if (input[0]) this.port.postMessage(input[0].slice()); return true; }
});`;

export function record(seconds, onLevel) {
  let stream, context, stopped = false, abort;
  const stop = () => { stopped = true; stream?.getTracks().forEach((t) => t.stop()); if (context && context.state !== "closed") context.close(); abort?.(new DOMException("Stopped", "AbortError")); };
  const result = (async () => {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("unsupported");
    stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    if (stopped) { stream.getTracks().forEach((t) => t.stop()); throw new DOMException("Stopped", "AbortError"); }
    context = new AudioContext();
    await context.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" })));
    const rate = context.sampleRate, wanted = Math.round(rate * seconds), samples = new Float32Array(wanted), block = Math.round(rate * seconds / 200);
    let skip = Math.round(rate * .4), filled = 0, sum = 0, counted = 0; // microphones take a moment to start
    await new Promise((resolve, reject) => {
      abort = reject;
      const tap = new AudioWorkletNode(context, "tap");
      tap.port.onmessage = ({ data }) => {
        if (skip > 0) { skip -= data.length; return; }
        if (filled >= wanted) return;
        const part = data.subarray(0, wanted - filled);
        samples.set(part, filled);
        filled += part.length;
        for (const v of part) sum += v * v;
        counted += part.length;
        if (counted >= block) { onLevel(Math.sqrt(sum / counted), seconds - filled / rate); sum = counted = 0; }
        if (filled >= wanted) resolve();
      };
      context.createMediaStreamSource(stream).connect(tap);
    });
    abort = null;
    stop();
    return { samples, rate };
  })();
  return { stop, result };
}

// 32-bit float WAV, so that saving adds no rounding of its own.
export function wav(samples, rate) {
  const header = new DataView(new ArrayBuffer(44)), bytes = samples.length * 4;
  const text = (at, s) => [...s].forEach((c, i) => header.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); header.setUint32(4, 36 + bytes, true); text(8, "WAVEfmt "); header.setUint32(16, 16, true); header.setUint16(20, 3, true); header.setUint16(22, 1, true);
  header.setUint32(24, rate, true); header.setUint32(28, rate * 4, true); header.setUint16(32, 4, true); header.setUint16(34, 32, true); text(36, "data"); header.setUint32(40, bytes, true);
  return new Blob([header, samples], { type: "audio/wav" });
}
