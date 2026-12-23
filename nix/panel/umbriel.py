"""Umbriel Wayland compositor virtual output & display controller."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from typing import Any


NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MODE_RE = re.compile(r"^[1-9][0-9]{2,4}x[1-9][0-9]{2,4}(@[1-9][0-9]{0,3}(\.[0-9]{1,3})?)?$")
_PREP_NAME_RE = re.compile(r"\bumbriel\s+output-create\s+([A-Za-z0-9][A-Za-z0-9._-]{0,63})\b")

VIRTUAL_MODE_PRESETS = (
    "1920x1080@60",
    "1920x1080@120",
    "2560x1440@60",
    "2560x1440@120",
    "2560x1440@144",
    "3840x2160@60",
)

_tracked_lock = threading.Lock()
_created_virtual_outputs: set[str] = set()


@dataclass(frozen=True)
class UmbrielOutput:
    name: str
    enabled: bool
    powered: bool
    mode_summary: str
    is_virtual: bool
    hdr_active: bool


def is_umbriel_available() -> bool:
    return bool(shutil.which("umbriel") and (os.environ.get("UMBRIEL_SOCKET") or os.environ.get("WAYLAND_DISPLAY")))


def _run_umbriel(args: list[str], timeout: float = 4.0) -> tuple[bool, str, str]:
    binary = shutil.which("umbriel")
    if not binary:
        return False, "", "未在 PATH 中找到 umbriel 命令"
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return False, "", "umbriel 命令执行超时"
    except Exception as exc:
        return False, "", str(exc)


def list_outputs() -> tuple[bool, list[UmbrielOutput], str]:
    ok, out, err = _run_umbriel(["outputs", "--json"])
    if not ok:
        return False, [], err or "无法查询 Umbriel 输出列表"
    try:
        raw = json.loads(out)
    except json.JSONDecodeError as exc:
        return False, [], f"解析 umbriel outputs --json 失败: {exc}"

    entries = raw if isinstance(raw, list) else raw.get("ok", []) if isinstance(raw, dict) else []
    with _tracked_lock:
        tracked = set(_created_virtual_outputs)

    outputs: list[UmbrielOutput] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        enabled = bool(item.get("enabled", True))
        powered = bool(item.get("powered", enabled))
        hdr_active = bool(item.get("hdr_active", False))

        # Format active mode or logical size
        mode_summary = "已禁用"
        modes = item.get("modes") or []
        current_mode = next((m for m in modes if isinstance(m, dict) and m.get("current")), None)
        if current_mode:
            w = current_mode.get("width", 0)
            h = current_mode.get("height", 0)
            hz = (current_mode.get("refresh_mhz") or 0) / 1000.0
            mode_summary = f"{w}x{h}@{hz:.0f}Hz" if hz else f"{w}x{h}"
        else:
            logical = item.get("logical_size")
            if isinstance(logical, dict) and logical.get("width") and logical.get("height"):
                mode_summary = f"{logical['width']}x{logical['height']}"
            elif isinstance(logical, list) and len(logical) == 2 and logical[0] and logical[1]:
                mode_summary = f"{logical[0]}x{logical[1]}"

        # Virtual outputs created by this panel or lacking EDID / physical mode identity.
        has_identity = bool(item.get("config_name") or item.get("make") or item.get("model") or item.get("serial"))
        is_virtual = (name in tracked) or ((not has_identity) and (len(modes) <= 1))
        outputs.append(
            UmbrielOutput(
                name=name,
                enabled=enabled,
                powered=powered,
                mode_summary=mode_summary,
                is_virtual=is_virtual,
                hdr_active=hdr_active,
            )
        )
    return True, outputs, ""


def create_virtual_output(name: str, mode: str) -> tuple[bool, str]:
    clean_name = name.strip()
    clean_mode = mode.strip()
    if not NAME_RE.match(clean_name):
        return False, "虚拟屏名称须以字母或数字开头，仅支持字母、数字、. _ -（1-64 字符）"
    args = ["output-create", clean_name]
    if clean_mode:
        if not MODE_RE.match(clean_mode):
            return False, "分辨率格式应为 WIDTHxHEIGHT 或 WIDTHxHEIGHT@HZ（例如 2560x1440@120）"
        args.append(clean_mode)
    ok, out, err = _run_umbriel(args)
    if ok:
        created_name = out.splitlines()[0].strip() if out else clean_name
        with _tracked_lock:
            _created_virtual_outputs.add(clean_name)
            if created_name:
                _created_virtual_outputs.add(created_name)
        return True, f"已创建虚拟显示器：{created_name} ({clean_mode or '1280x720'})"
    return False, err or "创建虚拟显示器失败"


def destroy_virtual_output(name: str) -> tuple[bool, str]:
    clean_name = name.strip()
    if not NAME_RE.match(clean_name):
        return False, "无效的输出名称"
    ok, _, err = _run_umbriel(["output-destroy", clean_name])
    if ok:
        with _tracked_lock:
            _created_virtual_outputs.discard(clean_name)
        return True, f"已销毁虚拟显示器：{clean_name}"
    return False, err or "销毁失败（仅虚拟显示器支持销毁）"


def set_output_enabled(name: str, enabled: bool) -> tuple[bool, str]:
    clean_name = name.strip()
    if not NAME_RE.match(clean_name):
        return False, "无效的输出名称"
    action = "output-enable" if enabled else "output-disable"
    ok, _, err = _run_umbriel(["msg", action, clean_name])
    if ok:
        return True, f"已{'启用' if enabled else '禁用'}显示器：{clean_name}"
    return False, err or f"执行 {action} 失败"


def extract_prep_output_name(prep_cmd: list[Any] | None) -> str | None:
    """Extract an existing Umbriel virtual output name from a Sunshine prep-cmd list."""
    if not isinstance(prep_cmd, list):
        return None
    for item in prep_cmd:
        if not isinstance(item, dict):
            continue
        match = _PREP_NAME_RE.search(str(item.get("do", "")))
        if match:
            return match.group(1)
    return None


def make_sunshine_prep_cmd(output_name: str = "stream") -> dict[str, str]:
    """Return a Sunshine prep-cmd dict that creates/destroys an Umbriel virtual output per stream."""
    safe_name = output_name.strip() if NAME_RE.match(output_name.strip()) else "stream"
    return {
        "do": f"umbriel output-create {safe_name} ${{SUNSHINE_CLIENT_WIDTH}}x${{SUNSHINE_CLIENT_HEIGHT}}@${{SUNSHINE_CLIENT_FPS}}",
        "undo": f"umbriel output-destroy {safe_name}",
        "elevated": "false",
    }
