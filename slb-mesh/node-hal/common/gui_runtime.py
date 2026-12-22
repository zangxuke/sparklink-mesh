"""开发板 GUI 运行环境检查。"""

from __future__ import annotations

import os
import sys


def prepare_display(display: str | None = None,
                    xauthority: str | None = None) -> str:
    """设置图形显示目标，尊重 DISPLAY / --display，允许任意切换。

    窗口显示在哪里完全由 DISPLAY 决定：
    - SSH X11 转发时 DISPLAY 通常为 localhost:10.0，窗口显示在电脑上；
    - 开发板外接屏通常是 :0，窗口显示在板子上。
    程序不再强制限定在开发板本地桌面，仅在完全没有显示目标时报错。
    """
    if display:
        os.environ["DISPLAY"] = display
    if xauthority:
        if not os.path.exists(xauthority):
            raise RuntimeError(f"XAUTHORITY 文件不存在: {xauthority}")
        os.environ["XAUTHORITY"] = xauthority

    if sys.platform == "win32":
        return os.environ.get("DISPLAY", "Windows desktop")

    current = os.environ.get("DISPLAY", "")
    if not current:
        raise RuntimeError(
            "未设置 DISPLAY，当前会话没有图形显示目标；"
            "请用 ssh -X/-Y 登录以启用 X11 转发，或通过 --display 指定显示号")
    return current


def validate_device_interface(path: str, *, demo: bool,
                              writable: bool) -> None:
    """真实模式必须存在并具备相应权限；演示模式不检查设备接口。"""
    if demo:
        return
    if not os.path.exists(path):
        raise RuntimeError(
            f"设备接口不存在: {path}；请先加载驱动并创建对应 sysfs 接口。"
            "如仅需电脑仿真，请显式增加 --demo")
    mode = os.W_OK if writable else os.R_OK
    operation = "写入" if writable else "读取"
    if not os.access(path, mode):
        raise RuntimeError(f"设备接口不可{operation}: {path}；请检查用户和文件权限")
