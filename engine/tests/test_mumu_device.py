"""MuMuDevice 连接逻辑（用假的 IPC / adb，不需要真机）。"""

from pathlib import Path

import numpy as np
import pytest

from e7helper.device import mumu_device
from e7helper.device.mumu_device import Backend, MuMuDevice
from e7helper.device.mumu_manager import InstanceInfo, MuMuInstall
from e7helper.device.nemu_ipc import NemuIpcError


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
