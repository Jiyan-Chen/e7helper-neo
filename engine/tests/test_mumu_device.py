"""MuMuDevice 连接逻辑（用假的 IPC / adb，不需要真机）。"""

from pathlib import Path

import numpy as np
import pytest

from e7helper.device import DeviceError, mumu_device
from e7helper.device.mumu_device import Backend, MuMuDevice
from e7helper.device.mumu_manager import InstanceInfo, MuMuInstall
from e7helper.device.nemu_ipc import NemuIpc, NemuIpcError


class FakeIpc:
    """size() 失败：模拟实例刚启动、显示还没就绪。"""

    instances: list["FakeIpc"] = []

    def __init__(self, dll, root, index):
        self.closed = 0
        FakeIpc.instances.append(self)

    def size(self):
        raise NemuIpcError("获取分辨率失败（ret=-1）")

    def close(self):
        self.closed += 1


class FakeAdb:
    def __init__(self, exe, serial):
        pass

    def connect(self):
        pass

    def screenshot(self):
        return np.zeros((900, 1600, 3), np.uint8)


@pytest.fixture
def fakes(monkeypatch):
    FakeIpc.instances = []
    monkeypatch.setattr(mumu_device, "NemuIpc", FakeIpc)
    monkeypatch.setattr(mumu_device, "Adb", FakeAdb)
    install = MuMuInstall(
        root=Path("mumu"), manager_exe=Path("mumu/manager.exe"),
        ipc_dll=Path("mumu/ipc.dll"), adb_exe=Path("mumu/adb.exe"),
    )
    info = InstanceInfo(
        index=0, name="test", android_version="15", process_started=True, android_started=True,
        adb_host="127.0.0.1", adb_port=16384, player_state=None,
    )
    return install, info


def test_auto_falls_back_to_adb_when_ipc_size_fails(fakes):
    dev = MuMuDevice(*fakes, Backend.AUTO)
    assert dev.resolution == (1600, 900)
    assert dev.active_backend == "adb"
    assert [i.closed for i in FakeIpc.instances] == [1]


def test_ipc_mode_closes_ipc_when_size_fails(fakes):
    with pytest.raises(NemuIpcError):
        MuMuDevice(*fakes, Backend.IPC)
    assert [i.closed for i in FakeIpc.instances] == [1]


# ---------------------------------------------------------------- 运行中掉线（FX-04）


class LiveIpc:
    """能用的 IPC；fail=True 之后截图 / 触控都失败（模拟实例被关掉或重启后旧句柄失效）。"""

    def __init__(self, dll, root, index):
        self.fail = False
        self.closed = 0
        self.calls: list[str] = []
        LiveIpc.last = self

    def size(self):
        self.calls.append("size")
        if self.fail:
            raise NemuIpcError("获取分辨率失败（ret=1）")
        return 1600, 900

    def capture(self):
        self.calls.append("capture")
        if self.fail:
            raise NemuIpcError("获取分辨率失败（ret=1）")
        return np.zeros((900, 1600, 3), np.uint8)

    def tap(self, x, y, duration):
        self.calls.append("tap")
        if self.fail:
            raise NemuIpcError("触控按下失败（ret=4）")

    def swipe(self, *a):
        self.calls.append("swipe")

    def close(self):
        self.closed += 1


class CountingAdb(FakeAdb):
    calls: list[str] = []

    def screenshot(self):
        CountingAdb.calls.append("screenshot")
        return super().screenshot()

    def tap(self, x, y):
        CountingAdb.calls.append("tap")


@pytest.fixture
def live(fakes, monkeypatch):
    monkeypatch.setattr(mumu_device, "NemuIpc", LiveIpc)
    monkeypatch.setattr(mumu_device, "Adb", CountingAdb)
    CountingAdb.calls = []
    dev = MuMuDevice(*fakes, Backend.AUTO)
    assert dev.active_backend == "ipc" and not dev.lost
    return dev, LiveIpc.last


def test_ipc_screenshot_failure_marks_lost(live):
    dev, ipc = live
    dev.screenshot()
    ipc.fail = True
    with pytest.raises(DeviceError, match="失效"):
        dev.screenshot()
    assert dev.lost and ipc.closed == 1
    assert CountingAdb.calls == []  # 不再逐帧改走 adb
    ipc.calls.clear()
    for op in (dev.screenshot, lambda: dev.tap(1, 2), lambda: dev.swipe(1, 2, 3, 4), dev.back):
        with pytest.raises(DeviceError, match="失效"):
            op()
    assert ipc.calls == [] and CountingAdb.calls == []  # 失效后不再碰旧通道


def test_ipc_tap_failure_raises_and_marks_lost(live):
    dev, ipc = live
    dev.tap(10, 10)
    ipc.fail = True
    with pytest.raises(DeviceError, match="ret=4"):
        dev.tap(10, 10)
    assert dev.lost and ipc.closed == 1 and CountingAdb.calls == []


def test_probe_detects_lost(live):
    dev, ipc = live
    assert dev.probe() is True and not dev.lost
    ipc.fail = True
    assert dev.probe() is False and dev.lost and ipc.closed == 1


class FakeLib:
    def __init__(self, down=0, up=0):
        self.down, self.up = down, up

    def nemu_input_event_touch_down(self, handle, display, x, y):
        return self.down

    def nemu_input_event_touch_up(self, handle, display):
        return self.up


def _ipc_with(lib):
    import threading

    ipc = NemuIpc.__new__(NemuIpc)  # 不加载 DLL
    ipc._lock, ipc._lib, ipc._handle, ipc.display_id = threading.Lock(), lib, 1, 0
    return ipc


def test_touch_return_codes_are_checked():
    _ipc_with(FakeLib()).tap(1, 2, 0)  # 返回 0：正常
    with pytest.raises(NemuIpcError, match="ret=4"):
        _ipc_with(FakeLib(down=4)).touch_down(1, 2)
    with pytest.raises(NemuIpcError, match="ret=1"):
        _ipc_with(FakeLib(up=1)).touch_up()
