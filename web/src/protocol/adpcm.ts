const STEP_TABLE = [
  7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
  50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209,
  230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
  876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499,
  2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845,
  8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350,
  22385, 24623, 27086, 29794, 32767,
];
const INDEX_TABLE = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8];

export const ADPCM_FRAME_BYTES = 166;
export const FRAME_SAMPLE_COUNT = 320;

export function decodeImaAdpcmFrame(input: Uint8Array): Int16Array {
  if (input.byteLength !== ADPCM_FRAME_BYTES) {
    throw new Error(`Invalid ADPCM frame length: ${input.byteLength}`);
  }
  const view = new DataView(input.buffer, input.byteOffset, input.byteLength);
  const sampleCount = view.getUint16(3, true);
  if (sampleCount !== FRAME_SAMPLE_COUNT) {
    throw new Error(`Invalid ADPCM sample count: ${sampleCount}`);
  }
  if (input[5] !== 0) throw new Error('Invalid ADPCM reserved byte');
  if ((input[ADPCM_FRAME_BYTES - 1] & 0xf0) !== 0) {
    throw new Error('Invalid ADPCM padding nibble');
  }
  let predictor = view.getInt16(0, true);
  let stepIndex = input[2];
  if (stepIndex > 88) throw new Error(`Invalid ADPCM step index: ${stepIndex}`);

  const out = new Int16Array(sampleCount);
  out[0] = predictor;
  for (let i = 1; i < sampleCount; i += 1) {
    const nibIdx = i - 1;
    const byte = input[6 + (nibIdx >> 1)];
    const nibble = nibIdx % 2 === 0 ? byte & 0x0f : byte >> 4;
    const step = STEP_TABLE[stepIndex];
    let delta = step >> 3;
    if (nibble & 4) delta += step;
    if (nibble & 2) delta += step >> 1;
    if (nibble & 1) delta += step >> 2;
    predictor += nibble & 8 ? -delta : delta;
    if (predictor > 32767) predictor = 32767;
    if (predictor < -32768) predictor = -32768;
    stepIndex += INDEX_TABLE[nibble];
    if (stepIndex > 88) stepIndex = 88;
    if (stepIndex < 0) stepIndex = 0;
    out[i] = predictor;
  }
  return out;
}

export function encodeWavFromFrames(frames: Int16Array[], sampleRate = 16000): Blob {
  let totalSamples = 0;
  for (const f of frames) totalSamples += f.length;
  const dataBytes = totalSamples * 2;
  const buf = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buf);
  const writeStr = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i += 1) view.setUint8(offset + i, s.charCodeAt(i));
  };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataBytes, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, dataBytes, true);
  const pcm = new Int16Array(buf, 44);
  let pos = 0;
  for (const f of frames) {
    pcm.set(f, pos);
    pos += f.length;
  }
  return new Blob([buf], { type: 'audio/wav' });
}
