"""BLE 传输层数据模型与抽象接口。"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class ConnectionStatus(str, Enum):
    DISCONNECTED = "disconnected"
    SCANNING = "scanning"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    READY = "ready"
    ERROR = "error"


@dataclass
class DiscoveredDevice:
    device_id: str
    name: str
    rssi: int = -100
    last_seen: float = field(default_factory=time.time)
    is_simulated: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "deviceId": self.device_id,
            "deviceName": self.name,
            "rssi": self.rssi,
            "lastSeen": self.last_seen,
            "isSimulated": self.is_simulated,
        }


@dataclass
class TransportCallbacks:
    on_status: Callable[[ConnectionStatus, str | None, str | None, str | None], None]
    on_control: Callable[[bytes], None]
    on_audio: Callable[[bytes], None]
    on_discovered: Callable[[list[DiscoveredDevice]], None]
    on_diagnostic: Callable[[str], None]


class BleTransport(ABC):
    """BLE 传输后端抽象（真实 Bleak 客户端 / 虚拟模拟设备）。"""

    @abstractmethod
    def start(self) -> None:
        """启动后端线程/事件循环。"""

    @abstractmethod
    def stop(self) -> None:
        """停止后端并释放连接。"""

    @abstractmethod
    def scan(self, timeout: float = 4.0) -> list[DiscoveredDevice]:
        """扫描附近兼容设备。"""

    @abstractmethod
    def connect(self, device_id: str, device_name: str | None = None) -> None:
        """连接指定设备（由用户显式选择）。"""

    @abstractmethod
    def disconnect(self) -> None:
        """断开当前连接。"""

    @abstractmethod
    def send_control(self, payload: bytes) -> bool:
        """向 Control 特征发送有响应写。"""

    @abstractmethod
    def is_available(self) -> bool:
        """返回该传输后端在当前环境是否可用。"""
