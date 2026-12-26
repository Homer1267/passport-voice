import { ADPCM_FRAME_BYTES } from './adpcm.ts';

export const SERVICE_UUID = '7f0e0001-6a7b-4b6f-9d1a-564f4b494500';
export const CONTROL_UUID = '7f0e0002-6a7b-4b6f-9d1a-564f4b494500';
export const AUDIO_UUID = '7f0e0003-6a7b-4b6f-9d1a-564f4b494500';
export const INFO_UUID = '7f0e0004-6a7b-4b6f-9d1a-564f4b494500';

export const AUDIO_MAGIC = 0x5041;
export const AUDIO_VERSION = 1;
export const AUDIO_HEADER_BYTES = 16;
export const EMPTY_FINAL_SEQUENCE = 0xffffffff;
export const MAX_CONTROL_PAYLOAD_BYTES = 182;
export const MAX_AUDIO_FRAGMENTS = 64;
export const MAX_AUDIO_SEQUENCES_PER_SESSION = 15_000;

export type HostState = 'ready' | 'recording' | 'processing' | 'success' | 'error';

export type ControlMessage =
  | {
      v: 1;
      type: 'hello';
      device: 'ai-passport';
      fw: string;
      codec: 'ima-adpcm';
      sampleRate: 16000;
      channels: 1;
      frameMs: 20;
    }
  | { v: 1; type: 'ptt_down'; sessionId: number; seq: number }
  | { v: 1; type: 'ptt_up'; sessionId: number; seq: number; finalSequence: number }
  | { v: 1; type: 'button_event'; button: 'down' | 'ok'; event: 'click' | 'long'; durationMs?: number; seq?: number }
  | { v: 1; type: 'battery'; soc: number; mv: number; charging: boolean; usb: boolean }
  | { v: 1; type: 'device_error'; sessionId: number; message?: string };

const utf8Decoder = new TextDecoder('utf-8', { fatal: true });
const utf8Encoder = new TextEncoder();

export function parseControlMessage(bytes: Uint8Array): ControlMessage {
  if (bytes.byteLength === 0 || bytes.byteLength > MAX_CONTROL_PAYLOAD_BYTES) {
    throw new Error('Control payload exceeds size limit');
  }
  const obj = JSON.parse(utf8Decoder.decode(bytes)) as Record<string, unknown>;
  if (!obj || typeof obj !== 'object' || obj.v !== 1) {
    throw new Error('Invalid control message');
  }
  const t = obj.type;
  if (t === 'hello') {
    if (obj.device !== 'ai-passport' || obj.codec !== 'ima-adpcm') {
      throw new Error('Unsupported device or codec');
    }
    return obj as ControlMessage;
  }
  if (t === 'ptt_down' || t === 'ptt_up' || t === 'button_event' || t === 'battery' || t === 'device_error') {
    return obj as ControlMessage;
  }
  throw new Error(`Unsupported control type: ${String(t)}`);
}

export function encodeHostReady(): Uint8Array {
  return utf8Encoder.encode('{"v":1,"type":"host_ready"}');
}

export function encodeHostState(state: HostState, message?: string): Uint8Array {
  const body: Record<string, unknown> = { v: 1, type: 'host_state', state };
  if (message) body.message = message.slice(0, 48);
  return utf8Encoder.encode(JSON.stringify(body));
}

export interface AudioFragment {
  sessionId: number;
  sequence: number;
  fragmentIndex: number;
  fragmentCount: number;
  payload: Uint8Array;
}

export function parseAudioFragment(bytes: Uint8Array): AudioFragment {
  if (bytes.byteLength < AUDIO_HEADER_BYTES) throw new Error('Audio fragment too short');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (view.getUint16(0, true) !== AUDIO_MAGIC) throw new Error('Invalid audio magic');
  if (bytes[2] !== AUDIO_VERSION || bytes[3] !== 0) throw new Error('Invalid audio header');
  const sessionId = view.getUint32(4, true);
  const sequence = view.getUint32(8, true);
  const fragmentIndex = bytes[12];
  const fragmentCount = bytes[13];
  const payloadLength = view.getUint16(14, true);
  if (!fragmentCount || fragmentCount > MAX_AUDIO_FRAGMENTS || fragmentIndex >= fragmentCount) {
    throw new Error('Invalid fragment index');
  }
  if (sequence >= MAX_AUDIO_SEQUENCES_PER_SESSION) throw new Error('Invalid sequence');
  if (payloadLength === 0 || payloadLength > ADPCM_FRAME_BYTES) throw new Error('Invalid payload length');
  if (bytes.byteLength !== AUDIO_HEADER_BYTES + payloadLength) throw new Error('Fragment length mismatch');
  return {
    sessionId,
    sequence,
    fragmentIndex,
    fragmentCount,
    payload: bytes.slice(AUDIO_HEADER_BYTES),
  };
}

interface PendingFrame {
  sessionId: number;
  sequence: number;
  fragmentCount: number;
  parts: (Uint8Array | undefined)[];
  received: number;
  totalBytes: number;
}

export class AudioFrameAssembler {
  private frames = new Map<string, PendingFrame>();
  private completed = new Set<string>();

  reset(): void {
    this.frames.clear();
    this.completed.clear();
  }

  push(frag: AudioFragment): { sessionId: number; sequence: number; payload: Uint8Array } | null {
    const key = `${frag.sessionId}:${frag.sequence}`;
    if (this.completed.has(key)) return null;
    let frame = this.frames.get(key);
    if (!frame) {
      if (this.frames.size >= 64) {
        const oldest = this.frames.keys().next().value;
        if (oldest !== undefined) this.frames.delete(oldest);
      }
      frame = {
        sessionId: frag.sessionId,
        sequence: frag.sequence,
        fragmentCount: frag.fragmentCount,
        parts: new Array(frag.fragmentCount),
        received: 0,
        totalBytes: 0,
      };
      this.frames.set(key, frame);
    }
    if (frame.fragmentCount !== frag.fragmentCount) return null;
    if (!frame.parts[frag.fragmentIndex]) {
      if (frame.totalBytes + frag.payload.byteLength > ADPCM_FRAME_BYTES) {
        this.frames.delete(key);
        return null;
      }
      frame.parts[frag.fragmentIndex] = frag.payload;
      frame.totalBytes += frag.payload.byteLength;
      frame.received += 1;
    }
    if (frame.received !== frame.fragmentCount) return null;
    this.frames.delete(key);
    if (frame.totalBytes !== ADPCM_FRAME_BYTES) return null;
    this.completed.add(key);
    if (this.completed.size > 128) {
      const first = this.completed.values().next().value;
      if (first !== undefined) this.completed.delete(first);
    }
    const merged = new Uint8Array(ADPCM_FRAME_BYTES);
    let offset = 0;
    for (const part of frame.parts) {
      if (!part) return null;
      merged.set(part, offset);
      offset += part.byteLength;
    }
    return { sessionId: frame.sessionId, sequence: frame.sequence, payload: merged };
  }
}
