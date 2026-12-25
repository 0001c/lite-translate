"""Windows auto-start management via HKCU Run registry key."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import winreg
from pathlib import Path

from .config import get_base_dir

APP_NAME = "LiteTranslate"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def get_legacy_shortcut_path() -> Path | None:
    """Return legacy Startup-folder shortcut path if APPDATA is available."""
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return None
    return (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / f"{APP_NAME}.lnk"
    )


def get_pythonw_executable() -> Path:
    """Resolve pythonw.exe matching the current Python installation."""
    exe = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        return exe

    if exe.name.lower() == "pythonw.exe" and exe.exists():
        return exe

    sibling = exe.with_name("pythonw.exe")
    if sibling.exists():
        return sibling

    found = shutil.which("pythonw")
    if found and "windowsapps" not in found.lower():
        return Path(found).resolve()

    return exe


def build_startup_command() -> str:
    """Build the command line stored in HKCU\\...\\Run."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    pyw = get_pythonw_executable()
    script = (get_base_dir() / "run.pyw").resolve()
    return f'"{pyw}" "{script}"'


def _is_approved_disabled() -> bool:
    """Return True if Task Manager Startup Apps explicitly disabled this entry."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_PATH, 0, winreg.KEY_READ
        ) as key:
            data, reg_type = winreg.QueryValueEx(key, APP_NAME)
            if reg_type == winreg.REG_BINARY and isinstance(data, (bytes, bytearray)) and data:
                # Odd first byte (e.g. 0x03, 0x05, 0x07) means disabled in Task Manager
                return bool(data[0] & 1)
    except OSError:
        pass
    return False


def _clear_startup_approved() -> None:
    """Remove any stale Task Manager StartupApproved override for this app."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, APP_NAME)
    except OSError:
        pass


def _remove_legacy_shortcut() -> None:
    """Delete legacy Startup-folder .lnk to prevent duplicate launches."""
    lnk = get_legacy_shortcut_path()
    if lnk is None:
        return
    try:
        if lnk.exists():
            lnk.unlink()
    except OSError:
        pass


def get_registered_command() -> str | None:
    """Return the current HKCU Run command for LiteTranslate, or None."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ
        ) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            if isinstance(value, str) and value.strip():
                return value.strip()
    except OSError:
        pass
    return None


def is_auto_start_enabled() -> bool:
    """Check whether LiteTranslate is currently configured to launch at Windows sign-in."""
    reg_cmd = get_registered_command()
    if reg_cmd:
        return not _is_approved_disabled()

    lnk = get_legacy_shortcut_path()
    try:
        if lnk is not None and lnk.exists():
            return True
    except OSError:
        pass
    return False


def enable_auto_start() -> str:
    """Register LiteTranslate in HKCU Run and clean up any legacy shortcut."""
    cmd = build_startup_command()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
    _clear_startup_approved()
    _remove_legacy_shortcut()
    return cmd


def disable_auto_start() -> None:
    """Remove LiteTranslate from HKCU Run and clean up any legacy shortcut."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, APP_NAME)
    except FileNotFoundError:
        pass
    except OSError:
        pass
    _clear_startup_approved()
    _remove_legacy_shortcut()


def set_auto_start(enabled: bool) -> bool:
    """Enable or disable auto-start and return the resulting state."""
    if enabled:
        enable_auto_start()
    else:
        disable_auto_start()
    return is_auto_start_enabled()


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Manage LiteTranslate Windows auto-start.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="Show current auto-start status")
    group.add_argument("--enable", action="store_true", help="Enable auto-start")
    group.add_argument("--disable", action="store_true", help="Disable auto-start")
    group.add_argument("--toggle", action="store_true", help="Toggle auto-start")
    args = parser.parse_args()

    if args.enable:
        cmd = enable_auto_start()
        print(f"已开启 LiteTranslate 开机自启动：{cmd}")
        return 0

    if args.disable:
        disable_auto_start()
        print("已取消 LiteTranslate 开机自启动。")
        return 0

    if args.toggle:
        if is_auto_start_enabled():
            disable_auto_start()
            print("已取消 LiteTranslate 开机自启动。")
        else:
            cmd = enable_auto_start()
            print(f"已开启 LiteTranslate 开机自启动：{cmd}")
        return 0

    enabled = is_auto_start_enabled()
    cmd = get_registered_command()
    if enabled:
        print(f"当前状态：已开启开机自启动 ({cmd or 'Startup 快捷方式'})")
    else:
        print("当前状态：未开启开机自启动")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
