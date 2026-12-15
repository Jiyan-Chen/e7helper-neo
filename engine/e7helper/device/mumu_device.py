"""MuMu 设备：IPC 为主通道，adb 为后备。"""

from __future__ import annotations

import logging
from enum import StrEnum

import numpy as np

from .adb import Adb, AdbError
from .base import Device, DeviceError
from .mumu_manager import InstanceInfo, MuMuInstall, MuMuManager, find_install
from .nemu_ipc import NemuIpc, NemuIpcError

log = logging.getLogger(__name__)

KEYCODE_BACK = 4
LOST_MESSAGE = "设备连接已失效（MuMu 被关掉或重启了），需要重新连接"


class Backend(StrEnum):
    AUTO = "auto"  # IPC 优先，失败回退 adb
    IPC = "ipc"
    ADB = "adb"


class MuMuDevice(Device):
    def __init__(
        self,
        install: MuMuInstall,
        info: InstanceInfo,
        backend: Backend = Backend.AUTO,
    ):
        self.install = install
        self.info = info
        self.backend = Backend(backend)
        self.ipc: NemuIpc | None = None
        self.adb: Adb | None = None

        if not info.android_started:
            raise DeviceError(f"MuMu 实例 {info.index}（{info.name}）未启动")

        if self.backend in (Backend.AUTO, Backend.IPC):
            try:
                if install.ipc_dll is None:
                    raise NemuIpcError("未找到 external_renderer_ipc.dll")
                self.ipc = NemuIpc(install.ipc_dll, install.root, info.index)
            except NemuIpcError as e:
                if self.backend is Backend.IPC:
                    raise
                log.warning("IPC 不可用，回退到 adb：%s", e)

        if self.backend in (Backend.AUTO, Backend.ADB):
            if install.adb_exe and info.adb_serial:
                adb = Adb(install.adb_exe, info.adb_serial)
                try:
                    adb.connect()
                    self.adb = adb
                except AdbError as e:
                    if self.backend is Backend.ADB or self.ipc is None:
                        raise
                    log.warning("adb 连接失败（仅影响后备通道）：%s", e)
            elif self.backend is Backend.ADB:
                raise DeviceError("未找到 adb.exe 或实例没有 adb 端口")

        if self.ipc is None and self.adb is None:
            raise DeviceError("IPC 与 adb 均不可用")

        self._resolution = self._detect_resolution()

    def _detect_resolution(self) -> tuple[int, int]:
        if self.ipc:
            try:
                return self.ipc.size()
            except NemuIpcError as e:
                # 实例刚启动时显示可能还没就绪：先断开 IPC（不泄漏句柄），AUTO 模式下改用 adb
                self.close()
                if self.backend is Backend.IPC or self.adb is None:
                    raise
                log.warning("IPC 获取分辨率失败，改用 adb：%s", e)
        h, w = self.adb.screenshot().shape[:2]
        return w, h

    @property
    def name(self) -> str:
        return f"MuMu#{self.info.index} {self.info.name}"

    @property
    def resolution(self) -> tuple[int, int]:
        return self._resolution

    @property
    def active_backend(self) -> str:
        return "ipc" if self.ipc else "adb"

    # 连接之后 IPC 再失败，就是实例被关掉或重启了：实测旧句柄从此一直失败，重新连接才恢复。
    # 这时把设备标记成失效、断开旧句柄，之后的操作直接报错（不再改走 adb：重启后的 adb 截图要 1 秒多，
    # 游戏也已经被关掉了），由上层重新连接。

    def _lose(self, e: Exception) -> DeviceError:
        if not self.lost:
            self.lost = True
            log.warning("MuMu#%d 的 IPC 已失效（实例被关掉或重启？）：%s", self.info.index, e)
            if self.ipc:
                self.ipc.close()  # 只关句柄，不把 self.ipc 置空：别的线程可能正要调用它
        return DeviceError(f"{LOST_MESSAGE}：{e}")

    def _check_lost(self) -> None:
        if self.lost:
            raise DeviceError(LOST_MESSAGE)

    def probe(self) -> bool:
        if self.ipc and not self.lost:
            try:
                self.ipc.size()
            except NemuIpcError as e:
                self._lose(e)
        return not self.lost

    def screenshot(self) -> np.ndarray:
        self._check_lost()
        if self.ipc:
            try:
                return self.ipc.capture()
            except NemuIpcError as e:
                raise self._lose(e) from e
        return self.adb.screenshot()

    def tap(self, x: int, y: int, duration: float = 0.05) -> None:
        self._check_lost()
        if self.ipc:
            try:
                self.ipc.tap(x, y, duration)
            except NemuIpcError as e:
                raise self._lose(e) from e
        else:
            self.adb.tap(x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.3) -> None:
        self._check_lost()
        if self.ipc:
            try:
                self.ipc.swipe(x1, y1, x2, y2, duration)
            except NemuIpcError as e:
                raise self._lose(e) from e
        else:
            self.adb.swipe(x1, y1, x2, y2, duration)

    def back(self) -> None:
        self._check_lost()
        # IPC 只有触控接口，按键走 adb
        if self.adb is None:
            raise DeviceError("返回键需要 adb，但 adb 不可用")
        self.adb.keyevent(KEYCODE_BACK)

    def input_text(self, text: str) -> None:
        # 只用来输入频道号之类的数字；adb `input text` 不支持中文，空格等字符要转义，这里直接拒绝
        if not text.isascii() or not text.isalnum():
            raise DeviceError(f"只支持输入字母和数字：{text!r}")
        self._check_lost()
        if self.adb is None:
            raise DeviceError("输入文字需要 adb，但 adb 不可用")
        self.adb.shell("input", "text", text)

    def close(self) -> None:
        if self.ipc:
            self.ipc.close()
            self.ipc = None


def connect(
    index: int | None = None,
    backend: Backend | str = Backend.AUTO,
    mumu_root: str | None = None,
) -> MuMuDevice:
    """连接 MuMu 实例；index 为空时选第一个已启动的实例。"""
    install = find_install(mumu_root)
    manager = MuMuManager(install)
    if index is None:
        running = [i for i in manager.instances() if i.android_started]
        if not running:
            raise DeviceError("没有已启动的 MuMu 实例")
        info = running[0]
    else:
        info = manager.instance(index)
    return MuMuDevice(install, info, Backend(backend))
