import { decodeImaAdpcmFrame, encodeWavFromFrames } from '../protocol/adpcm.ts';
import {
  AUDIO_UUID,
  AudioFrameAssembler,
  CONTROL_UUID,
  EMPTY_FINAL_SEQUENCE,
  SERVICE_UUID,
  encodeHostReady,
  encodeHostState,
  parseAudioFragment,
  parseControlMessage,
} from '../protocol/bleV1.ts';
import type { BatteryInfo, ConnectionStatus } from './types.ts';

interface WebBtDevice {
  id: string;
  name?: string;
  gatt?: {
    connected: boolean;
    connect(): Promise<WebBtServer>;
    disconnect(): void;
  };
  addEventListener(type: 'gattserverdisconnected', listener: () => void): void;
}
interface WebBtServer {
  getPrimaryService(uuid: string): Promise<WebBtService>;
}
interface WebBtService {
  getCharacteristic(uuid: string): Promise<WebBtCharacteristic>;
}
interface WebBtCharacteristic {
  value?: DataView;
  startNotifications(): Promise<WebBtCharacteristic>;
  writeValueWithResponse(data: BufferSource): Promise<void>;
  addEventListener(type: 'characteristicvaluechanged', listener: (ev: Event) => void): void;
}

export interface WebBtCallbacks {
  onStatus: (status: ConnectionStatus, info?: { id?: string; name?: string; fw?: string; error?: string }) => void;
  onBattery: (bat: BatteryInfo) => void;
  onRecording: (recording: boolean) => void;
  onAudioRecorded: (wavUrl: string, durationMs: number) => void;
  onButtonAction: (action: 'send_enter' | 'delete_char' | 'clear_input' | 'cancel') => void;
  onLog: (message: string) => void;
}

export function isWebBluetoothSupported(): boolean {
  return typeof navigator !== 'undefined' && 'bluetooth' in navigator;
}

export class WebBluetoothPassportClient {
  private device: WebBtDevice | null = null;
  private controlChar: WebBtCharacteristic | null = null;
  private assembler = new AudioFrameAssembler();
  private frames = new Map<number, Int16Array>();
  private activeSession: number | null = null;
  private cb: WebBtCallbacks;

  constructor(callbacks: WebBtCallbacks) {
    this.cb = callbacks;
  }

  async connect(): Promise<void> {
    if (!isWebBluetoothSupported()) {
      throw new Error('当前浏览器不支持 Web Bluetooth，请使用桌面 Chrome/Edge 或 Android Chrome。');
    }
    const bt = (navigator as unknown as { bluetooth: { requestDevice(opts: unknown): Promise<WebBtDevice> } }).bluetooth;
    this.cb.onStatus('scanning');
    const device = await bt.requestDevice({
      filters: [{ services: [SERVICE_UUID] }],
      optionalServices: [SERVICE_UUID],
    });
    this.device = device;
    device.addEventListener('gattserverdisconnected', () => {
      this.controlChar = null;
      this.activeSession = null;
      this.assembler.reset();
      this.frames.clear();
      this.cb.onRecording(false);
      this.cb.onStatus('disconnected');
      this.cb.onLog('蓝牙设备已断开');
    });

    this.cb.onStatus('connecting', { id: device.id, name: device.name || 'AI Passport' });
    const server = await device.gatt!.connect();
    const service = await server.getPrimaryService(SERVICE_UUID);
    this.controlChar = await service.getCharacteristic(CONTROL_UUID);
    const audioChar = await service.getCharacteristic(AUDIO_UUID);

    this.controlChar.addEventListener('characteristicvaluechanged', (ev) => {
      const target = ev.target as unknown as WebBtCharacteristic;
      if (!target.value) return;
      this.handleControl(new Uint8Array(target.value.buffer, target.value.byteOffset, target.value.byteLength));
    });
    audioChar.addEventListener('characteristicvaluechanged', (ev) => {
      const target = ev.target as unknown as WebBtCharacteristic;
      if (!target.value) return;
      this.handleAudio(new Uint8Array(target.value.buffer, target.value.byteOffset, target.value.byteLength));
    });

    await this.controlChar.startNotifications();
    await audioChar.startNotifications();
    this.cb.onStatus('connected', { id: device.id, name: device.name || 'AI Passport' });
    this.cb.onLog(`已通过浏览器 Web Bluetooth 连接 ${device.name || 'AI Passport'}`);
  }

  disconnect(): void {
    this.device?.gatt?.disconnect();
    this.device = null;
    this.controlChar = null;
    this.cb.onStatus('disconnected');
  }

  private async writeControl(payload: Uint8Array): Promise<void> {
    if (!this.controlChar) return;
    await this.controlChar.writeValueWithResponse(payload as BufferSource);
  }

  private handleControl(bytes: Uint8Array): void {
    let msg;
    try {
      msg = parseControlMessage(bytes);
    } catch {
      return;
    }
    if (msg.type === 'hello') {
      void this.writeControl(encodeHostReady()).then(() => {
        this.cb.onStatus('ready', {
          id: this.device?.id,
          name: this.device?.name || 'Passport Voice',
          fw: msg.fw,
        });
        this.cb.onLog(`BLE V1 握手成功（fw ${msg.fw}）`);
      });
    } else if (msg.type === 'battery') {
      this.cb.onBattery({
        soc: msg.soc,
        mv: msg.mv,
        charging: msg.charging,
        usb: msg.usb,
        updatedAt: Date.now() / 1000,
      });
    } else if (msg.type === 'ptt_down') {
      this.activeSession = msg.sessionId;
      this.assembler.reset();
      this.frames.clear();
      this.cb.onRecording(true);
    } else if (msg.type === 'ptt_up') {
      if (this.activeSession !== msg.sessionId) return;
      this.cb.onRecording(false);
      if (msg.finalSequence === EMPTY_FINAL_SEQUENCE) {
        this.activeSession = null;
        void this.writeControl(encodeHostState('ready'));
        return;
      }
      const ordered: Int16Array[] = [];
      for (let i = 0; i < msg.finalSequence; i += 1) {
        ordered.push(this.frames.get(i) ?? new Int16Array(320));
      }
      this.activeSession = null;
      this.frames.clear();
      const wav = encodeWavFromFrames(ordered, 16000);
      const url = URL.createObjectURL(wav);
      this.cb.onAudioRecorded(url, msg.finalSequence * 20);
      void this.writeControl(encodeHostState('success'));
    } else if (msg.type === 'button_event') {
      if (msg.button === 'down' && msg.event === 'click') this.cb.onButtonAction('send_enter');
      else if (msg.button === 'ok' && this.activeSession !== null) {
        this.activeSession = null;
        this.cb.onRecording(false);
        this.cb.onButtonAction('cancel');
        void this.writeControl(encodeHostState('error', 'cancelled'));
      } else if (msg.button === 'ok') {
        this.cb.onButtonAction(msg.event === 'long' ? 'clear_input' : 'delete_char');
      }
    }
  }

  private handleAudio(bytes: Uint8Array): void {
    if (this.activeSession === null) return;
    try {
      const frag = parseAudioFragment(bytes);
      if (frag.sessionId !== this.activeSession) return;
      const frame = this.assembler.push(frag);
      if (!frame) return;
      this.frames.set(frame.sequence, decodeImaAdpcmFrame(frame.payload));
    } catch {
      // ignore corrupted packets
    }
  }
}
