"""Linux, systemd, Wayland, NVIDIA, and PipeWire diagnostics for Foundation Sunshine Panel."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
from dataclasses import dataclass


SERVICE_UNIT = "foundation-sunshine.service"


@dataclass(frozen=True)
class ServiceStatus:
    active_state: str
    sub_state: str
    enabled_state: str
    running: bool
    summary: str


@dataclass(frozen=True)
class SystemSnapshot:
    service: ServiceStatus
    gpu_name: str
    wayland_session: str
    pipewire_active: bool
    avahi_active: bool
    uinput_accessible: bool
    webui_reachable: bool


def _run(cmd: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "command timed out"
    except Exception as exc:
        return 1, "", str(exc)


def get_service_status(unit: str = SERVICE_UNIT) -> ServiceStatus:
    if not shutil.which("systemctl"):
        return ServiceStatus("unknown", "unknown", "unknown", False, "未检测到 systemctl")

    rc, out, _ = _run(
        [
            "systemctl",
            "--user",
            "show",
            unit,
            "--property=ActiveState,SubState,UnitFileState",
            "--no-pager",
        ]
    )
    if rc != 0:
        return ServiceStatus("unknown", "unknown", "unknown", False, "未检测到服务单元")

    props: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()

    active = props.get("ActiveState", "unknown")
    sub = props.get("SubState", "unknown")
    enabled = props.get("UnitFileState", "unknown")
    running = active == "active"
    if running:
        summary = f"运行中 ({sub})"
    elif active == "activating":
        summary = "正在启动…"
    elif active == "failed":
        summary = f"启动失败 ({sub})"
    else:
        summary = f"已停止 ({active})"
    return ServiceStatus(active, sub, enabled, running, summary)


def control_service(action: str, unit: str = SERVICE_UNIT) -> tuple[bool, str]:
    if action not in ("start", "stop", "restart"):
        return False, f"不支持的操作: {action}"
    if not shutil.which("systemctl"):
        return False, "未检测到 systemctl"
    rc, _, err = _run(["systemctl", "--user", action, unit], timeout=10.0)
    if rc == 0:
        return True, f"已执行 {action}"
    return False, err or f"systemctl --user {action} 返回 {rc}"


def get_gpu_name() -> str:
    if shutil.which("nvidia-smi"):
        rc, out, _ = _run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            timeout=2.5,
        )
        if rc == 0 and out:
            first = out.splitlines()[0].strip()
            return f"NVIDIA {first}" if not first.startswith("NVIDIA") else first
    return "未检测到 nvidia-smi"


def get_wayland_session() -> str:
    desktop = os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "未知桌面"
    session_type = os.environ.get("XDG_SESSION_TYPE", "")
    wayland_display = os.environ.get("WAYLAND_DISPLAY", "")
    if wayland_display:
        return f"{desktop} (Wayland · {wayland_display})"
    if session_type:
        return f"{desktop} ({session_type})"
    return desktop


def check_unit_active(unit: str, user: bool = True) -> bool:
    if not shutil.which("systemctl"):
        return False
    cmd = ["systemctl", "--user", "is-active", "--quiet", unit] if user else ["systemctl", "is-active", "--quiet", unit]
    rc, _, _ = _run(cmd, timeout=2.0)
    return rc == 0


def check_port(host: str = "127.0.0.1", port: int = 47990, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_system_snapshot(port: int = 47990) -> SystemSnapshot:
    return SystemSnapshot(
        service=get_service_status(),
        gpu_name=get_gpu_name(),
        wayland_session=get_wayland_session(),
        pipewire_active=check_unit_active("pipewire.service", user=True),
        avahi_active=check_unit_active("avahi-daemon.service", user=False),
        uinput_accessible=os.access("/dev/uinput", os.R_OK | os.W_OK),
        webui_reachable=check_port("127.0.0.1", port),
    )


def read_service_logs(lines: int = 200, unit: str = SERVICE_UNIT) -> str:
    if not shutil.which("journalctl"):
        return "未检测到 journalctl，无法读取 systemd 用户日志。"
    rc, out, err = _run(
        [
            "journalctl",
            "--user",
            "-u",
            unit,
            "-n",
            str(lines),
            "--no-pager",
            "-o",
            "short-iso",
        ],
        timeout=4.0,
    )
    if rc == 0:
        return out or "（暂无日志输出）"
    return err or f"读取日志失败 (exit {rc})"
