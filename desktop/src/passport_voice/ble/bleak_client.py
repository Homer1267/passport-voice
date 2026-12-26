"""基于 bleak 的跨平台（Windows/macOS/Linux）AI Passport BLE V1 客户端。"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import threading
import time
from typing import Any

from ..protocol.ble_v1 import (
    ADVERTISED_NAME_HINTS,
    AUDIO_UUID,
    CONTROL_UUID,
    INFO_UUID,
    MIN_ATT_MTU,
    SERVICE_UUID,
)
from .base import BleTransport, ConnectionStatus, DiscoveredDevice, TransportCallbacks


def is_bleak_installed() -> bool:
    return importlib.util.find_spec("bleak") is not None


class BleakPassportTransport(BleTransport):
    """后台 asyncio 线程驱动的 Bleak 客户端，支持快捷配对与受控自动重连。"""

    def __init__(
        self,
        callbacks: TransportCallbacks,
        get_preferred_device: callable | None = None,
        get_preferred_device_name: callable | None = None,
        should_auto_reconnect: callable | None = None,
    ) -> None:
        self._cb = callbacks
        self._get_preferred_device = get_preferred_device or (lambda: None)
        self._get_preferred_device_name = get_preferred_device_name or (lambda: None)
        self._should_auto_reconnect = should_auto_reconnect or (lambda: False)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._client: Any = None
        self._connected_id: str | None = None
        self._connected_name: str | None = None
        self._last_devices: dict[str, DiscoveredDevice] = {}
        self._manual_disconnect = False
        self._hello_received = False
        self._reconnect_task: asyncio.Task[None] | None = None
        self._op_lock: asyncio.Lock | None = None
        # 严格保序的单线程派发器：避免在 bleak-ble asyncio 线程内直接回调
        # SessionManager -> send_control().result() 导致事件循环同线程死锁。
        self._dispatch_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ble-dispatch")
        self._dispatch_closed = False

    def is_available(self) -> bool:
        return is_bleak_installed()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self.is_available():
            self._cb.on_diagnostic("当前环境未安装 bleak，真实蓝牙连接暂不可用（可使用模拟设备测试）")
            return
        self._stop_event.clear()
        self._ready_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="bleak-ble", daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=3.0)

    def stop(self) -> None:
        self._stop_event.set()
        self._manual_disconnect = True
        loop = self._loop
        if loop and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown_async(), loop)
            try:
                fut.result(timeout=5.0)
            except Exception:
                pass
            loop.call_soon_threadsafe(loop.stop)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._dispatch_closed = True
        self._dispatch_pool.shutdown(wait=False, cancel_futures=True)

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._op_lock = asyncio.Lock()
        self._ready_event.set()
        self._reconnect_task = loop.create_task(self._auto_reconnect_watcher())
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()
            self._loop = None

    async def _shutdown_async(self) -> None:
        if self._reconnect_task:
            self._reconnect_task.cancel()
        await self._disconnect_async(emit_status=False)

    def scan(self, timeout: float = 4.0) -> list[DiscoveredDevice]:
        if not self.is_available():
            self._cb.on_diagnostic("未安装 bleak，无法扫描真实蓝牙设备。请运行 pip install bleak")
            return []
        loop = self._loop
        if not loop or not loop.is_running():
            self.start()
            loop = self._loop
        if not loop:
            return []
        fut = asyncio.run_coroutine_threadsafe(self._scan_async(timeout), loop)
        try:
            return fut.result(timeout=timeout + 8.0)
        except Exception as exc:
            self._cb.on_diagnostic(f"BLE 扫描失败：{exc}")
            return list(self._last_devices.values())

    async def _scan_async(self, timeout: float) -> list[DiscoveredDevice]:
        from bleak import BleakScanner

        if self._connected_id is None:
            self._cb.on_status(ConnectionStatus.SCANNING, None, None, None)
        found: dict[str, DiscoveredDevice] = {}
        try:
            discovered = await BleakScanner.discover(timeout=timeout, return_adv=True)
            for address, pair in discovered.items():
                device, adv = pair
                name = (getattr(device, "name", None) or getattr(adv, "local_name", None) or "").strip()
                service_uuids = [u.lower() for u in (getattr(adv, "service_uuids", None) or [])]
                matches_service = SERVICE_UUID.lower() in service_uuids
                matches_name = any(hint.lower() in name.lower() for hint in ADVERTISED_NAME_HINTS)
                if not (matches_service or matches_name):
                    continue
                rssi = int(getattr(adv, "rssi", -100) or -100)
                found[address] = DiscoveredDevice(
                    device_id=address,
                    name=name or "AI Passport",
                    rssi=rssi,
                    last_seen=time.time(),
                    is_simulated=False,
                )
        except Exception as exc:
            self._cb.on_diagnostic(f"BLE 扫描异常：{exc}")
            if self._connected_id is None:
                self._cb.on_status(ConnectionStatus.ERROR, None, None, str(exc))
            raise
        finally:
            if self._connected_id is None:
                self._cb.on_status(ConnectionStatus.DISCONNECTED, None, None, None)

        self._last_devices = found
        ordered = sorted(found.values(), key=lambda d: d.rssi, reverse=True)
        self._cb.on_discovered(ordered)
        self._cb.on_diagnostic(f"BLE 扫描完成，发现 {len(ordered)} 台兼容设备")
        return ordered

    def connect(self, device_id: str, device_name: str | None = None) -> None:
        if not self.is_available():
            raise RuntimeError("未安装 bleak，无法连接真实蓝牙设备")
        self._manual_disconnect = False
        loop = self._loop
        if not loop or not loop.is_running():
            self.start()
            loop = self._loop
        if not loop:
            raise RuntimeError("BLE 事件循环未就绪")
        asyncio.run_coroutine_threadsafe(self._connect_async(device_id, device_name), loop)

    async def _connect_async(self, device_id: str, device_name: str | None = None) -> None:
        from bleak import BleakClient

        if self._op_lock is None:
            return
        async with self._op_lock:
            await self._disconnect_async(emit_status=False)
            resolved_name = device_name or (
                self._last_devices[device_id].name if device_id in self._last_devices else "AI Passport"
            )
            self._cb.on_status(ConnectionStatus.CONNECTING, device_id, resolved_name, None)
            self._hello_received = False

            def _on_disconnected(_client: Any) -> None:
                if self._stop_event.is_set():
                    return
                old_id = self._connected_id
                old_name = self._connected_name
                self._client = None
                self._connected_id = None
                self._connected_name = None
                self._cb.on_diagnostic(f"BLE 设备已断开：{old_name or old_id or device_id}")
                self._cb.on_status(ConnectionStatus.DISCONNECTED, None, None, None)

            client = BleakClient(device_id, disconnected_callback=_on_disconnected)
            try:
                await client.connect()
                self._client = client
                self._connected_id = device_id
                self._connected_name = resolved_name
                self._cb.on_status(ConnectionStatus.CONNECTED, device_id, resolved_name, None)

                # 检查 MTU（Windows WinRT 后端在连接时自动协商大 MTU）
                mtu = getattr(client, "mtu_size", None)
                if isinstance(mtu, int) and mtu > 0:
                    self._cb.on_diagnostic(f"BLE 已连接 {resolved_name} ({device_id})，MTU={mtu}")
                    if mtu < MIN_ATT_MTU:
                        self._cb.on_diagnostic(
                            f"警告：当前 ATT MTU ({mtu}) 小于协议要求 ({MIN_ATT_MTU})，可能无法完整传输单帧音频"
                        )

                await client.start_notify(CONTROL_UUID, self._handle_control_notify)
                await client.start_notify(AUDIO_UUID, self._handle_audio_notify)

                # 等待设备主动发 hello；若未收到则尝试读取 INFO_UUID 兜底
                for _ in range(10):
                    if self._hello_received:
                        break
                    await asyncio.sleep(0.1)
                if not self._hello_received and client.is_connected:
                    try:
                        info_bytes = await client.read_gatt_char(INFO_UUID)
                        if info_bytes:
                            self._hello_received = True
                            self._submit_dispatch(self._cb.on_control, bytes(info_bytes))
                    except Exception as exc:
                        self._cb.on_diagnostic(f"读取 Device info 失败：{type(exc).__name__}: {exc}")
            except Exception as exc:
                self._cb.on_diagnostic(f"BLE 连接失败 ({device_id})：{type(exc).__name__}: {exc}")
                self._client = None
                self._connected_id = None
                self._connected_name = None
                try:
                    await client.disconnect()
                except Exception:
                    pass
                self._cb.on_status(ConnectionStatus.ERROR, device_id, resolved_name, str(exc))

    def _submit_dispatch(self, fn: Any, arg: bytes) -> None:
        if self._dispatch_closed:
            return
        try:
            self._dispatch_pool.submit(fn, arg)
        except RuntimeError:
            pass

    def _handle_control_notify(self, _sender: Any, data: bytearray) -> None:
        raw = bytes(data)
        try:
            obj = json.loads(raw.decode("utf-8"))
            if isinstance(obj, dict) and obj.get("type") == "hello":
                self._hello_received = True
        except Exception:
            pass
        self._submit_dispatch(self._cb.on_control, raw)

    def _handle_audio_notify(self, _sender: Any, data: bytearray) -> None:
        self._submit_dispatch(self._cb.on_audio, bytes(data))

    def disconnect(self) -> None:
        self._manual_disconnect = True
        loop = self._loop
        if not loop or not loop.is_running():
            self._cb.on_status(ConnectionStatus.DISCONNECTED, None, None, None)
            return
        fut = asyncio.run_coroutine_threadsafe(self._disconnect_async(emit_status=True), loop)
        try:
            fut.result(timeout=5.0)
        except Exception:
            pass

    async def _disconnect_async(self, emit_status: bool = True) -> None:
        client = self._client
        self._client = None
        self._connected_id = None
        self._connected_name = None
        if client is not None:
            for char_uuid in (CONTROL_UUID, AUDIO_UUID):
                try:
                    await client.stop_notify(char_uuid)
                except Exception:
                    pass
            try:
                await client.disconnect()
            except Exception:
                pass
        if emit_status:
            self._cb.on_status(ConnectionStatus.DISCONNECTED, None, None, None)

    def send_control(self, payload: bytes) -> bool:
        loop = self._loop
        client = self._client
        if not loop or not loop.is_running() or client is None:
            return False
        # 双保险：若调用方意外处于事件循环线程本身，异步投递而非阻塞等待自身。
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.create_task(self._write_control_async(client, payload))
            return True
        fut = asyncio.run_coroutine_threadsafe(self._write_control_async(client, payload), loop)
        try:
            return bool(fut.result(timeout=3.0))
        except Exception as exc:
            self._cb.on_diagnostic(f"Control 写入失败：{type(exc).__name__}: {exc}")
            return False

    async def _write_control_async(self, client: Any, payload: bytes) -> bool:
        if not client.is_connected:
            return False
        # V1 协议严格要求 Control 使用有响应写（response=True）
        await client.write_gatt_char(CONTROL_UUID, payload, response=True)
        return True

    async def _auto_reconnect_watcher(self) -> None:
        """仅在用户已选择首选设备且未手动断开时自动重连。"""
        while not self._stop_event.is_set():
            await asyncio.sleep(5.0)
            if self._stop_event.is_set() or self._manual_disconnect:
                continue
            if self._client is not None or not self._should_auto_reconnect():
                continue
            preferred = self._get_preferred_device()
            if not preferred:
                continue
            try:
                await self._connect_async(preferred, self._get_preferred_device_name())
            except Exception:
                await asyncio.sleep(5.0)
