#!/usr/bin/env python3
"""Foundation Sunshine Panel — Native GTK4 + Libadwaita control panel for NixOS / Wayland.

Requires GTK >= 4.12 and Libadwaita >= 1.5.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import urllib.parse
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import keyring_store as keyring  # noqa: E402
import umbriel  # noqa: E402
from api import (  # noqa: E402
    ApiResult,
    SunshineApiClient,
    api_status_ok,
    merge_config_updates,
)
from system_info import (  # noqa: E402
    SystemSnapshot,
    control_service,
    get_system_snapshot,
    read_service_logs,
)

APP_ID = "dev.purilin.FoundationSunshinePanel"
DEFAULT_URL = os.environ.get("SUNSHINE_PANEL_URL", "https://localhost:47990")

CUSTOM_CSS = """
.status-pill-ok {
  background-color: alpha(@success_color, 0.16);
  color: @success_color;
  border-radius: 999px;
  padding: 4px 12px;
  font-weight: 700;
}
.status-pill-off {
  background-color: alpha(@warning_color, 0.16);
  color: @warning_color;
  border-radius: 999px;
  padding: 4px 12px;
  font-weight: 700;
}
.status-pill-accent {
  background-color: alpha(@accent_color, 0.16);
  color: @accent_color;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
}
.metric-card {
  padding: 14px 16px;
}
.metric-title {
  font-size: 12px;
  opacity: 0.72;
}
.metric-value {
  font-size: 16px;
  font-weight: 700;
  margin-top: 4px;
}
.metric-sub {
  font-size: 12px;
  opacity: 0.75;
  margin-top: 2px;
}
.log-view {
  font-family: monospace;
  font-size: 12px;
}
"""

CODEC_MODE_LABELS = [
    "0 · 自动 / 客户端决定",
    "1 · 允许（默认）",
    "2 · 允许 + HDR 10-bit",
    "3 · 强制开启",
]

NVENC_PRESET_LABELS = [
    "P1 · 最快（最低延迟）",
    "P2 · 更快",
    "P3 · 较快",
    "P4 · 均衡（推荐）",
    "P5 · 较高质量",
    "P6 · 高质量",
    "P7 · 最高质量",
]

MIC_BACKEND_VALUES = ["auto", "disabled"]
MIC_BACKEND_LABELS = ["自动（PipeWire 虚拟麦）", "禁用客户端麦克风回传"]


def _parse_port(url: str) -> int:
    try:
        parsed = urllib.parse.urlparse(url)
        return parsed.port or (443 if parsed.scheme == "https" else 80)
    except Exception:
        return 47990


def _run_async(fn: Callable[[], Any], on_done: Callable[[Any], None]) -> None:
    def _worker() -> None:
        try:
            result = fn()
        except Exception as exc:
            result = exc

        def _invoke() -> bool:
            on_done(result)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(_invoke)

    threading.Thread(target=_worker, daemon=True).start()


def _open_url(url: str) -> None:
    try:
        subprocess.Popen(
            ["xdg-open", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(val)
        return max(lo, min(hi, n))
    except Exception:
        return default


def _selected_index(combo: Adw.ComboRow, count: int, default: int = 0) -> int:
    idx = combo.get_selected()
    if idx == Gtk.INVALID_LIST_POSITION or idx < 0 or idx >= count:
        return default
    return int(idx)


class FoundationPanelWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="Foundation Sunshine 控制面板")
        self.set_default_size(1060, 720)
        self.set_size_request(780, 540)

        self.base_url = DEFAULT_URL
        self.port = _parse_port(self.base_url)
        self.api = SunshineApiClient(self.base_url)
        self._logged_in_user: str = ""
        self._config_cache: dict[str, Any] = {}
        self._apps_cache: list[dict[str, Any]] = []
        self._logs_full: str = ""
        self._closed: bool = False
        self._pending_timeouts: set[int] = set()
        self.connect("close-request", self._on_close_request)

        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        self.split_view = Adw.NavigationSplitView()
        self.split_view.set_min_sidebar_width(210)
        self.split_view.set_max_sidebar_width(250)
        self.toast_overlay.set_child(self.split_view)

        self._build_sidebar()
        self._build_content()

        first_row = self.nav_list.get_row_at_index(0)
        if first_row is not None:
            self.nav_list.select_row(first_row)

        self._try_keyring_autologin()

    def _on_close_request(self, *_args: Any) -> bool:
        self._closed = True
        for source_id in list(self._pending_timeouts):
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
        self._pending_timeouts.clear()
        return False

    def _run_bg(self, fn: Callable[[], Any], on_done: Callable[[Any], None]) -> None:
        def _guarded(res: Any) -> None:
            if not self._closed:
                on_done(res)

        _run_async(fn, _guarded)

    def _toast(self, message: str) -> None:
        if self._closed:
            return
        toast = Adw.Toast.new(message)
        toast.set_timeout(3)
        self.toast_overlay.add_toast(toast)

    # ------------------------------------------------------------------
    # Keyring auto-login
    # ------------------------------------------------------------------
    def _try_keyring_autologin(self) -> None:
        def _load_and_login() -> tuple[str, ApiResult | None]:
            creds = keyring.load_credentials(self.base_url)
            if not creds:
                return "", None
            user, pwd = creds
            return user, self.api.login(user, pwd)

        def _done(res: tuple[str, ApiResult | None] | Exception) -> None:
            if not isinstance(res, Exception):
                user, login_res = res
                if user and login_res is not None and login_res.ok:
                    self._logged_in_user = user
                    self.auth_btn.set_label(f"已登录 ({user})")
                    self.auth_banner.set_revealed(False)
            self.refresh_all()

        self._run_bg(_load_and_login, _done)

    # ------------------------------------------------------------------
    # Sidebar
    # ------------------------------------------------------------------
    def _build_sidebar(self) -> None:
        sidebar_toolbar = Adw.ToolbarView()
        sidebar_header = Adw.HeaderBar()
        sidebar_header.set_show_end_title_buttons(False)
        title_widget = Adw.WindowTitle(title="Foundation", subtitle="Linux · Wayland")
        sidebar_header.set_title_widget(title_widget)
        sidebar_toolbar.add_top_bar(sidebar_header)

        self.nav_list = Gtk.ListBox()
        self.nav_list.add_css_class("navigation-sidebar")
        self.nav_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.nav_list.connect("row-selected", self._on_nav_selected)

        nav_items = [
            ("overview", "概览", "view-grid-symbolic"),
            ("pairing", "配对与客户端", "network-wireless-symbolic"),
            ("streaming", "串流与虚拟屏", "video-display-symbolic"),
            ("apps", "应用列表", "application-x-executable-symbolic"),
            ("logs", "日志与诊断", "utilities-terminal-symbolic"),
        ]
        for page_id, label, icon_name in nav_items:
            row = Gtk.ListBoxRow()
            row.set_name(page_id)
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_margin_top(8)
            box.set_margin_bottom(8)
            box.set_margin_start(8)
            box.set_margin_end(8)
            icon = Gtk.Image.new_from_icon_name(icon_name)
            lbl = Gtk.Label(label=label, xalign=0)
            box.append(icon)
            box.append(lbl)
            row.set_child(box)
            self.nav_list.append(row)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_child(self.nav_list)
        sidebar_toolbar.set_content(scrolled)

        bottom_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        bottom_box.set_margin_top(8)
        bottom_box.set_margin_bottom(12)
        bottom_box.set_margin_start(12)
        bottom_box.set_margin_end(12)

        webui_btn = Gtk.Button(label="打开完整 WebUI")
        webui_btn.set_tooltip_text(self.base_url)
        webui_btn.connect("clicked", lambda *_: _open_url(self.base_url))
        bottom_box.append(webui_btn)
        sidebar_toolbar.add_bottom_bar(bottom_box)

        sidebar_page = Adw.NavigationPage.new(sidebar_toolbar, "导航")
        self.split_view.set_sidebar(sidebar_page)

    # ------------------------------------------------------------------
    # Main Content Stack
    # ------------------------------------------------------------------
    def _build_content(self) -> None:
        content_toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar()
        self.content_title = Adw.WindowTitle(title="概览", subtitle=self.base_url)
        header.set_title_widget(self.content_title)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("刷新状态")
        refresh_btn.connect("clicked", lambda *_: self.refresh_all())
        header.pack_end(refresh_btn)

        self.auth_btn = Gtk.Button(label="登录 API")
        self.auth_btn.set_tooltip_text("登录或退出 Sunshine 管理账号")
        self.auth_btn.connect("clicked", lambda *_: self._on_auth_button_clicked())
        header.pack_end(self.auth_btn)

        content_toolbar.add_top_bar(header)

        self.auth_banner = Adw.Banner(title="Sunshine API 需要身份验证才能读取配对设备、配置与应用")
        self.auth_banner.set_button_label("立即登录")
        self.auth_banner.connect("button-clicked", lambda *_: self._show_login_dialog())
        self.auth_banner.set_revealed(False)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.append(self.auth_banner)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)

        self.stack.add_named(self._build_overview_page(), "overview")
        self.stack.add_named(self._build_pairing_page(), "pairing")
        self.stack.add_named(self._build_streaming_page(), "streaming")
        self.stack.add_named(self._build_apps_page(), "apps")
        self.stack.add_named(self._build_logs_page(), "logs")

        outer.append(self.stack)
        content_toolbar.set_content(outer)

        content_page = Adw.NavigationPage.new(content_toolbar, "控制面板")
        self.split_view.set_content(content_page)

    def _on_nav_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        page_id = row.get_name() or "overview"
        titles = {
            "overview": "概览",
            "pairing": "配对与客户端",
            "streaming": "串流与虚拟屏",
            "apps": "应用列表",
            "logs": "日志与诊断",
        }
        self.content_title.set_title(titles.get(page_id, "控制面板"))
        self.stack.set_visible_child_name(page_id)
        if page_id == "logs" and not self._logs_full:
            self.refresh_logs()
        elif page_id == "streaming":
            self.refresh_umbriel_outputs()

    # ------------------------------------------------------------------
    # Page 1: Overview
    # ------------------------------------------------------------------
    def _build_overview_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        hero_group = Adw.PreferencesGroup(
            title="被控端服务",
            description="管理 systemd 用户服务 foundation-sunshine.service",
        )
        self.service_row = Adw.ActionRow(title="Foundation Sunshine", subtitle="正在检测服务状态…")
        self.service_pill = Gtk.Label(label="检测中")
        self.service_pill.add_css_class("status-pill-off")
        self.service_pill.set_valign(Gtk.Align.CENTER)
        self.service_row.add_suffix(self.service_pill)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_box.set_valign(Gtk.Align.CENTER)
        for label, action in (("启动", "start"), ("重启", "restart"), ("停止", "stop")):
            btn = Gtk.Button(label=label)
            if action == "start":
                btn.add_css_class("suggested-action")
            elif action == "stop":
                btn.add_css_class("destructive-action")
            btn.connect("clicked", lambda _b, a=action: self._on_service_action(a))
            btn_box.append(btn)
        self.service_row.add_suffix(btn_box)
        hero_group.add(self.service_row)
        page.add(hero_group)

        metrics_group = Adw.PreferencesGroup(title="运行状态一览")
        grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        self.card_clients = self._make_metric_card("已配对设备", "—", "等待连接 API")
        self.card_gpu = self._make_metric_card("GPU / 编码器", "检测中…", "NVENC / CUDA")
        self.card_display = self._make_metric_card("合成器 / 虚拟屏", "检测中…", "Wayland 抓屏")
        self.card_audio = self._make_metric_card("音频 / 局域网发现", "检测中…", "PipeWire · Avahi")

        grid.attach(self.card_clients[0], 0, 0, 1, 1)
        grid.attach(self.card_gpu[0], 1, 0, 1, 1)
        grid.attach(self.card_display[0], 0, 1, 1, 1)
        grid.attach(self.card_audio[0], 1, 1, 1, 1)
        metrics_group.add(grid)
        page.add(metrics_group)

        quick_group = Adw.PreferencesGroup(title="快捷操作")
        pair_row = Adw.ActionRow(
            title="Moonlight PIN 配对",
            subtitle="输入客户端显示的 PIN 码快速绑定设备",
            activatable=True,
        )
        pair_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        pair_row.connect("activated", lambda *_: self._select_page(1))
        quick_group.add(pair_row)

        vdd_row = Adw.ActionRow(
            title="Umbriel 虚拟显示器与编码设置",
            subtitle="一键创建串流虚拟屏、切换 NVENC / HEVC / AV1 与虚拟麦",
            activatable=True,
        )
        vdd_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        vdd_row.connect("activated", lambda *_: self._select_page(2))
        quick_group.add(vdd_row)

        webui_row = Adw.ActionRow(
            title="在浏览器中打开完整 WebUI",
            subtitle=f"{self.base_url}（查看全部高级参数）",
            activatable=True,
        )
        webui_row.add_suffix(Gtk.Image.new_from_icon_name("external-link-symbolic"))
        webui_row.connect("activated", lambda *_: _open_url(self.base_url))
        quick_group.add(webui_row)
        page.add(quick_group)

        return page

    def _make_metric_card(
        self, title: str, value: str, subtitle: str
    ) -> tuple[Gtk.Frame, Gtk.Label, Gtk.Label]:
        frame = Gtk.Frame()
        frame.add_css_class("card")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("metric-card")

        lbl_title = Gtk.Label(label=title, xalign=0)
        lbl_title.add_css_class("metric-title")
        lbl_val = Gtk.Label(label=value, xalign=0)
        lbl_val.add_css_class("metric-value")
        lbl_val.set_ellipsize(Pango.EllipsizeMode.END)
        lbl_sub = Gtk.Label(label=subtitle, xalign=0)
        lbl_sub.add_css_class("metric-sub")
        lbl_sub.set_ellipsize(Pango.EllipsizeMode.END)

        box.append(lbl_title)
        box.append(lbl_val)
        box.append(lbl_sub)
        frame.set_child(box)
        return frame, lbl_val, lbl_sub

    def _select_page(self, index: int) -> None:
        row = self.nav_list.get_row_at_index(index)
        if row is not None:
            self.nav_list.select_row(row)

    # ------------------------------------------------------------------
    # Page 2: Pairing & Clients
    # ------------------------------------------------------------------
    def _build_pairing_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        pin_group = Adw.PreferencesGroup(
            title="Moonlight PIN 配对",
            description="在 Moonlight 客户端点击本机后，将屏幕上显示的 4-8 位 PIN 填到这里",
        )
        self.pin_entry = Adw.EntryRow(title="PIN 码（4-8 位数字）")
        self.pin_name_entry = Adw.EntryRow(title="设备名称（可选）")
        self.pin_name_entry.set_text("Moonlight")

        submit_row = Adw.ActionRow(title="提交配对请求", subtitle="调用本地 POST /api/pin")
        submit_btn = Gtk.Button(label="配对")
        submit_btn.add_css_class("suggested-action")
        submit_btn.set_valign(Gtk.Align.CENTER)
        submit_btn.connect("clicked", lambda *_: self._on_submit_pin())
        submit_row.add_suffix(submit_btn)

        pin_group.add(self.pin_entry)
        pin_group.add(self.pin_name_entry)
        pin_group.add(submit_row)
        page.add(pin_group)

        self.clients_group = Adw.PreferencesGroup(
            title="已配对客户端",
            description="点击右侧按钮可取消单个设备的配对授权",
        )
        self._client_rows: list[Gtk.Widget] = []
        placeholder = Adw.ActionRow(title="正在加载客户端列表…")
        self.clients_group.add(placeholder)
        self._client_rows.append(placeholder)
        page.add(self.clients_group)

        return page

    # ------------------------------------------------------------------
    # Page 3: Streaming, Encoding & Umbriel Virtual Displays
    # ------------------------------------------------------------------
    def _build_streaming_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        # Umbriel Virtual Displays Group
        vdd_group = Adw.PreferencesGroup(
            title="Umbriel 虚拟显示器（原生替代 Windows VDD）",
            description="通过 `umbriel output-create / output-destroy` 动态创建无物理屏的串流虚拟输出",
        )
        self.vdd_name_row = Adw.EntryRow(title="虚拟屏名称")
        self.vdd_name_row.set_text("stream")

        self.vdd_preset_row = Adw.ComboRow(title="分辨率与刷新率预设")
        self.vdd_preset_row.set_model(Gtk.StringList.new(list(umbriel.VIRTUAL_MODE_PRESETS)))
        self.vdd_preset_row.set_selected(3)  # 2560x1440@120

        self.vdd_custom_mode_row = Adw.EntryRow(title="自定义模式（留空使用上方预设，如 1920x1080@90）")

        vdd_action_row = Adw.ActionRow(
            title="创建虚拟显示器",
            subtitle="创建后可在下方设为 Sunshine 输出目标，或在「应用列表」中开启按次自动创建/销毁",
        )
        create_vdd_btn = Gtk.Button(label="创建虚拟屏")
        create_vdd_btn.add_css_class("suggested-action")
        create_vdd_btn.set_valign(Gtk.Align.CENTER)
        create_vdd_btn.connect("clicked", lambda *_: self._on_create_virtual_output())
        vdd_action_row.add_suffix(create_vdd_btn)

        vdd_group.add(self.vdd_name_row)
        vdd_group.add(self.vdd_preset_row)
        vdd_group.add(self.vdd_custom_mode_row)
        vdd_group.add(vdd_action_row)
        page.add(vdd_group)

        # Live Umbriel Outputs List
        self.outputs_group = Adw.PreferencesGroup(
            title="当前 Umbriel 显示输出",
            description="支持设为 Sunshine 串流目标、临时开关输出或销毁虚拟显示器",
        )
        refresh_out_btn = Gtk.Button(label="刷新输出")
        refresh_out_btn.set_valign(Gtk.Align.CENTER)
        refresh_out_btn.connect("clicked", lambda *_: self.refresh_umbriel_outputs())
        self.outputs_group.set_header_suffix(refresh_out_btn)
        self._output_rows: list[Gtk.Widget] = []
        out_placeholder = Adw.ActionRow(title="正在查询 Umbriel 输出列表…")
        self.outputs_group.add(out_placeholder)
        self._output_rows.append(out_placeholder)
        page.add(self.outputs_group)

        # Core Streaming, Encoding & Audio Config
        cfg_group = Adw.PreferencesGroup(
            title="串流、编码与虚拟麦设置",
            description="基于完整配置安全合并写入 /api/config（部分选项需重启服务生效）",
        )
        self.cfg_name_row = Adw.EntryRow(title="主机名称 (sunshine_name)")
        self.cfg_output_row = Adw.EntryRow(title="目标显示器 (output_name，留空默认 / 填 stream 指定虚拟屏)")
        self.cfg_encoder_row = Adw.EntryRow(title="编码器 (encoder，留空自动 / nvenc)")
        self.cfg_capture_row = Adw.EntryRow(title="抓屏后端 (capture，留空自动 / wlr / portal)")

        self.cfg_nvenc_preset_row = Adw.ComboRow(title="NVENC 质量预设 (nvenc_preset)")
        self.cfg_nvenc_preset_row.set_model(Gtk.StringList.new(NVENC_PRESET_LABELS))
        self.cfg_nvenc_preset_row.set_selected(3)  # P4

        self.cfg_hevc_row = Adw.ComboRow(title="HEVC 编码模式 (hevc_mode)")
        self.cfg_hevc_row.set_model(Gtk.StringList.new(CODEC_MODE_LABELS))

        self.cfg_av1_row = Adw.ComboRow(title="AV1 编码模式 (av1_mode)")
        self.cfg_av1_row.set_model(Gtk.StringList.new(CODEC_MODE_LABELS))

        self.cfg_audio_sink_row = Adw.EntryRow(title="音频输出 Sink (audio_sink，留空自动 PipeWire)")
        self.cfg_mic_row = Adw.ComboRow(title="客户端麦克风重定向 (microphone_redirect_backend)")
        self.cfg_mic_row.set_model(Gtk.StringList.new(MIC_BACKEND_LABELS))

        self.cfg_upnp_row = Adw.SwitchRow(title="启用 UPnP 自动端口映射")

        save_row = Adw.ActionRow(title="保存串流配置", subtitle="合并写入 Sunshine /api/config")
        save_btn = Gtk.Button(label="保存配置")
        save_btn.add_css_class("suggested-action")
        save_btn.set_valign(Gtk.Align.CENTER)
        save_btn.connect("clicked", lambda *_: self._on_save_config())
        save_row.add_suffix(save_btn)

        for widget in (
            self.cfg_name_row,
            self.cfg_output_row,
            self.cfg_encoder_row,
            self.cfg_capture_row,
            self.cfg_nvenc_preset_row,
            self.cfg_hevc_row,
            self.cfg_av1_row,
            self.cfg_audio_sink_row,
            self.cfg_mic_row,
            self.cfg_upnp_row,
            save_row,
        ):
            cfg_group.add(widget)
        page.add(cfg_group)

        # Remaining Windows-only items clearly marked
        unavail_group = Adw.PreferencesGroup(
            title="Windows 专属组件（Linux 无需或暂不支持）",
        )
        for title, sub in (
            ("Vulkan HDR Bridge", "仅 Windows DXGI / Vulkan 互操作链路使用"),
            ("RTSS 帧率同步 / MAT 实时调优", "依赖 Windows RTSS 与内核指标接口；Linux 建议用 gamescope / MangoHud"),
            ("USB/IP 驱动与 ViGEmBus", "Linux 已通过内核 uinput / uhid 原生模拟手柄输入"),
        ):
            row = Adw.ActionRow(title=title, subtitle=sub)
            badge = Gtk.Label(label="Windows 专属")
            badge.add_css_class("status-pill-off")
            badge.set_valign(Gtk.Align.CENTER)
            row.add_suffix(badge)
            unavail_group.add(row)
        page.add(unavail_group)

        return page

    # ------------------------------------------------------------------
    # Page 4: Apps (Full CRUD)
    # ------------------------------------------------------------------
    def _build_apps_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        self.apps_group = Adw.PreferencesGroup(
            title="已配置串流应用",
            description="支持新增、编辑与删除应用，并可一键开启串流自动创建/销毁 Umbriel 虚拟屏",
        )
        add_btn = Gtk.Button(label="新增应用")
        add_btn.add_css_class("suggested-action")
        add_btn.set_valign(Gtk.Align.CENTER)
        add_btn.connect("clicked", lambda *_: self._show_app_editor(-1, None))
        self.apps_group.set_header_suffix(add_btn)

        self._app_rows: list[Gtk.Widget] = []
        placeholder = Adw.ActionRow(title="正在加载应用列表…")
        self.apps_group.add(placeholder)
        self._app_rows.append(placeholder)
        page.add(self.apps_group)
        return page

    # ------------------------------------------------------------------
    # Page 5: Logs & Diagnostics
    # ------------------------------------------------------------------
    def _build_logs_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(14)
        box.set_margin_start(16)
        box.set_margin_end(16)

        self.diag_label = Gtk.Label(label="正在检测环境…", xalign=0)
        self.diag_label.add_css_class("metric-sub")
        self.diag_label.set_wrap(True)
        box.append(self.diag_label)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.log_filter = Gtk.SearchEntry(placeholder_text="过滤日志关键词（如 nvenc / wayland / error）")
        self.log_filter.set_hexpand(True)
        self.log_filter.connect("search-changed", lambda *_: self._apply_log_filter())
        toolbar.append(self.log_filter)

        refresh_btn = Gtk.Button(label="刷新日志")
        refresh_btn.connect("clicked", lambda *_: self.refresh_logs())
        toolbar.append(refresh_btn)

        copy_btn = Gtk.Button(label="复制")
        copy_btn.connect("clicked", lambda *_: self._copy_logs())
        toolbar.append(copy_btn)
        box.append(toolbar)

        self.log_buffer = Gtk.TextBuffer()
        log_view = Gtk.TextView(buffer=self.log_buffer, editable=False, cursor_visible=False)
        log_view.add_css_class("log-view")
        log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        log_view.set_left_margin(10)
        log_view.set_right_margin(10)
        log_view.set_top_margin(8)
        log_view.set_bottom_margin(8)

        frame = Gtk.Frame()
        frame.add_css_class("card")
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_child(log_view)
        frame.set_child(scrolled)
        box.append(frame)

        return box

    # ------------------------------------------------------------------
    # Data Refresh
    # ------------------------------------------------------------------
    def refresh_all(self) -> None:
        self._run_bg(lambda: get_system_snapshot(self.port), self._on_snapshot_ready)
        self._run_bg(self.api.get_config, self._on_config_ready)
        self._run_bg(self.api.list_clients, self._on_clients_ready)
        self._run_bg(self.api.list_apps, self._on_apps_ready)
        self.refresh_umbriel_outputs()

    def refresh_umbriel_outputs(self) -> None:
        self._run_bg(umbriel.list_outputs, self._on_umbriel_outputs_ready)

    def _on_umbriel_outputs_ready(
        self, res: tuple[bool, list[umbriel.UmbrielOutput], str] | Exception
    ) -> None:
        for row in self._output_rows:
            self.outputs_group.remove(row)
        self._output_rows.clear()

        if isinstance(res, Exception) or not res[0]:
            err = str(res) if isinstance(res, Exception) else res[2]
            row = Adw.ActionRow(title="未检测到运行中的 Umbriel 合成器", subtitle=err)
            self.outputs_group.add(row)
            self._output_rows.append(row)
            return

        outputs = res[1]
        if not outputs:
            row = Adw.ActionRow(title="当前无已连接输出")
            self.outputs_group.add(row)
            self._output_rows.append(row)
            return

        for out in outputs:
            kind = "虚拟屏" if out.is_virtual else "物理屏"
            state = "已启用" if out.enabled else "已禁用"
            hdr = " · HDR" if out.hdr_active else ""
            row = Adw.ActionRow(title=out.name, subtitle=f"{kind} · {out.mode_summary} · {state}{hdr}")

            if out.is_virtual:
                badge = Gtk.Label(label="虚拟屏")
                badge.add_css_class("status-pill-accent")
                badge.set_valign(Gtk.Align.CENTER)
                row.add_suffix(badge)

            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_box.set_valign(Gtk.Align.CENTER)

            use_btn = Gtk.Button(label="设为目标")
            use_btn.set_tooltip_text("填入下方 output_name，保存配置后生效")
            use_btn.connect("clicked", lambda _b, n=out.name: self._use_output_as_target(n))
            btn_box.append(use_btn)

            toggle_btn = Gtk.Button(label="禁用" if out.enabled else "启用")
            toggle_btn.connect(
                "clicked",
                lambda _b, n=out.name, en=not out.enabled: self._on_toggle_output(n, en),
            )
            btn_box.append(toggle_btn)

            if out.is_virtual:
                del_btn = Gtk.Button(label="销毁")
                del_btn.add_css_class("destructive-action")
                del_btn.connect("clicked", lambda _b, n=out.name: self._on_destroy_virtual_output(n))
                btn_box.append(del_btn)

            row.add_suffix(btn_box)
            self.outputs_group.add(row)
            self._output_rows.append(row)

    def _on_snapshot_ready(self, snap: SystemSnapshot | Exception) -> None:
        if isinstance(snap, Exception):
            self._toast(f"系统状态检测失败：{snap}")
            return

        self.service_row.set_subtitle(
            f"状态：{snap.service.summary} · 开机自启：{snap.service.enabled_state}"
        )
        self.service_pill.set_label("运行中" if snap.service.running else "未运行")
        self.service_pill.remove_css_class("status-pill-ok")
        self.service_pill.remove_css_class("status-pill-off")
        self.service_pill.add_css_class("status-pill-ok" if snap.service.running else "status-pill-off")

        self.card_gpu[1].set_label(snap.gpu_name)
        self.card_display[1].set_label(snap.wayland_session)
        audio_text = "PipeWire 正常" if snap.pipewire_active else "PipeWire 未运行"
        avahi_text = "Avahi mDNS 正常" if snap.avahi_active else "Avahi 未运行"
        self.card_audio[1].set_label(audio_text)
        self.card_audio[2].set_label(
            f"{avahi_text} · 端口 {self.port} {'可达' if snap.webui_reachable else '未监听'}"
        )

        self.diag_label.set_label(
            f"uinput 权限：{'正常' if snap.uinput_accessible else '不可写（请检查用户组）'}  |  "
            f"PipeWire：{'正常' if snap.pipewire_active else '未运行'}  |  "
            f"Avahi：{'正常' if snap.avahi_active else '未运行'}  |  "
            f"WebUI {self.port}：{'在线' if snap.webui_reachable else '离线'}"
        )

    def _on_config_ready(self, res: ApiResult | Exception) -> None:
        if isinstance(res, Exception):
            return
        if res.auth_required:
            self.auth_banner.set_revealed(True)
            return
        if not res.ok or not isinstance(res.data, dict):
            return

        self.auth_banner.set_revealed(False)
        self._config_cache = dict(res.data)
        self.cfg_name_row.set_text(str(res.data.get("sunshine_name", "")))
        self.cfg_output_row.set_text(str(res.data.get("output_name", "")))
        self.cfg_encoder_row.set_text(str(res.data.get("encoder", "")))
        self.cfg_capture_row.set_text(str(res.data.get("capture", "")))
        self.cfg_audio_sink_row.set_text(str(res.data.get("audio_sink", "")))

        preset = _clamp_int(res.data.get("nvenc_preset", 4), 1, 7, 4)
        self.cfg_nvenc_preset_row.set_selected(preset - 1)
        self.cfg_hevc_row.set_selected(_clamp_int(res.data.get("hevc_mode", 0), 0, 3, 0))
        self.cfg_av1_row.set_selected(_clamp_int(res.data.get("av1_mode", 0), 0, 3, 0))

        mic_val = str(res.data.get("microphone_redirect_backend", "auto")).lower()
        self.cfg_mic_row.set_selected(1 if mic_val == "disabled" else 0)

        upnp_val = str(res.data.get("upnp", "disabled")).lower()
        self.cfg_upnp_row.set_active(upnp_val in ("enabled", "true", "1"))

        enc = res.data.get("encoder") or "自动 (NVENC)"
        cap = res.data.get("capture") or "自动 (Wayland)"
        out_target = res.data.get("output_name") or "默认主屏"
        self.card_gpu[2].set_label(f"编码器：{enc} · P{preset}")
        self.card_display[2].set_label(f"抓屏：{cap} · 目标：{out_target}")

    def _on_clients_ready(self, res: ApiResult | Exception) -> None:
        for row in self._client_rows:
            self.clients_group.remove(row)
        self._client_rows.clear()

        if isinstance(res, Exception) or not res.ok:
            need_auth = isinstance(res, ApiResult) and res.auth_required
            msg = "请先点击右上角「登录 API」查看已配对设备" if need_auth else "无法读取客户端列表"
            row = Adw.ActionRow(title=msg)
            self.clients_group.add(row)
            self._client_rows.append(row)
            self.card_clients[1].set_label("需要登录" if need_auth else "离线")
            return

        clients = (
            res.data
            if isinstance(res.data, list)
            else res.data.get("named_certs", [])
            if isinstance(res.data, dict)
            else []
        )
        streaming_count = sum(1 for c in clients if isinstance(c, dict) and c.get("streaming"))
        self.card_clients[1].set_label(f"{len(clients)} 台设备")
        self.card_clients[2].set_label(f"{streaming_count} 台正在串流" if streaming_count else "当前空闲")

        if not clients:
            row = Adw.ActionRow(title="暂无已配对设备", subtitle="在上方输入 Moonlight PIN 即可配对")
            self.clients_group.add(row)
            self._client_rows.append(row)
            return

        for client in clients:
            if not isinstance(client, dict):
                continue
            name = str(client.get("name") or "未命名设备")
            uuid = str(client.get("uuid") or "")
            streaming = bool(client.get("streaming"))
            sub = f"UUID: {uuid}" + (" · 正在串流" if streaming else "")
            row = Adw.ActionRow(title=name, subtitle=sub)
            if uuid:
                unpair_btn = Gtk.Button(label="取消配对")
                unpair_btn.add_css_class("destructive-action")
                unpair_btn.set_valign(Gtk.Align.CENTER)
                unpair_btn.connect("clicked", lambda _b, u=uuid, n=name: self._on_unpair_client(u, n))
                row.add_suffix(unpair_btn)
            self.clients_group.add(row)
            self._client_rows.append(row)

    def _on_apps_ready(self, res: ApiResult | Exception) -> None:
        for row in self._app_rows:
            self.apps_group.remove(row)
        self._app_rows.clear()

        if isinstance(res, Exception) or not res.ok:
            need_auth = isinstance(res, ApiResult) and res.auth_required
            msg = "请先登录 API 管理串流应用" if need_auth else "无法读取应用列表"
            row = Adw.ActionRow(title=msg)
            self.apps_group.add(row)
            self._app_rows.append(row)
            return

        raw_apps = res.data.get("apps", []) if isinstance(res.data, dict) else []
        self._apps_cache = [dict(a) for a in raw_apps if isinstance(a, dict)]

        if not self._apps_cache:
            row = Adw.ActionRow(title="暂无配置应用", subtitle="点击右上角「新增应用」添加")
            self.apps_group.add(row)
            self._app_rows.append(row)
            return

        for idx, app in enumerate(self._apps_cache):
            name = str(app.get("name") or "未命名应用")
            raw_cmd = app.get("cmd") or app.get("detached")
            if isinstance(raw_cmd, list):
                cmd = ", ".join(str(x) for x in raw_cmd if x) or "桌面直通 / 默认命令"
            else:
                cmd = str(raw_cmd) if raw_cmd else "桌面直通 / 默认命令"

            has_umbriel_prep = self._has_umbriel_prep_cmd(app)
            if has_umbriel_prep:
                cmd = f"{cmd} · 自动 Umbriel 虚拟屏"

            row = Adw.ActionRow(title=name, subtitle=cmd)
            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_box.set_valign(Gtk.Align.CENTER)

            edit_btn = Gtk.Button(label="编辑")
            edit_btn.connect("clicked", lambda _b, i=idx, a=dict(app): self._show_app_editor(i, a))
            btn_box.append(edit_btn)

            del_btn = Gtk.Button(label="删除")
            del_btn.add_css_class("destructive-action")
            del_btn.connect("clicked", lambda _b, i=idx, n=name: self._confirm_delete_app(i, n))
            btn_box.append(del_btn)

            row.add_suffix(btn_box)
            self.apps_group.add(row)
            self._app_rows.append(row)

    @staticmethod
    def _has_umbriel_prep_cmd(app: dict[str, Any]) -> bool:
        prep = app.get("prep-cmd")
        if not isinstance(prep, list):
            return False
        return any(
            isinstance(item, dict) and "umbriel output-create" in str(item.get("do", ""))
            for item in prep
        )

    # ------------------------------------------------------------------
    # Actions: Umbriel Virtual Displays
    # ------------------------------------------------------------------
    def _on_create_virtual_output(self) -> None:
        name = self.vdd_name_row.get_text().strip() or "stream"
        custom_mode = self.vdd_custom_mode_row.get_text().strip()
        preset_idx = _selected_index(self.vdd_preset_row, len(umbriel.VIRTUAL_MODE_PRESETS), 3)
        mode = custom_mode or umbriel.VIRTUAL_MODE_PRESETS[preset_idx]

        def _done(res: tuple[bool, str] | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"创建失败：{res}")
            else:
                ok, msg = res
                self._toast(msg if ok else f"创建失败：{msg}")
                if ok:
                    self.refresh_umbriel_outputs()

        self._run_bg(lambda: umbriel.create_virtual_output(name, mode), _done)

    def _on_destroy_virtual_output(self, name: str) -> None:
        def _done(res: tuple[bool, str] | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"销毁失败：{res}")
            else:
                ok, msg = res
                self._toast(msg if ok else f"销毁失败：{msg}")
                if ok:
                    self.refresh_umbriel_outputs()

        self._run_bg(lambda: umbriel.destroy_virtual_output(name), _done)

    def _on_toggle_output(self, name: str, enabled: bool) -> None:
        def _done(res: tuple[bool, str] | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"切换失败：{res}")
            else:
                ok, msg = res
                self._toast(msg if ok else f"切换失败：{msg}")
                if ok:
                    self.refresh_umbriel_outputs()

        self._run_bg(lambda: umbriel.set_output_enabled(name, enabled), _done)

    def _use_output_as_target(self, name: str) -> None:
        self.cfg_output_row.set_text(name)
        self._toast(f"已填入目标显示器：{name}，点击下方「保存配置」生效")

    # ------------------------------------------------------------------
    # Actions: Service, PIN, Config, Apps CRUD
    # ------------------------------------------------------------------
    def _on_service_action(self, action: str) -> None:
        self._toast(f"正在执行 {action}…")

        def _done(res: tuple[bool, str] | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"操作失败：{res}")
            else:
                ok, msg = res
                self._toast(msg if ok else f"操作失败：{msg}")

            timeout_holder: list[int] = []

            def _delayed_refresh() -> bool:
                if timeout_holder:
                    self._pending_timeouts.discard(timeout_holder[0])
                if not self._closed:
                    self.refresh_all()
                return GLib.SOURCE_REMOVE

            source_id = GLib.timeout_add(700, _delayed_refresh)
            timeout_holder.append(source_id)
            self._pending_timeouts.add(source_id)

        self._run_bg(lambda: control_service(action), _done)

    def _on_submit_pin(self) -> None:
        pin = self.pin_entry.get_text().strip()
        name = self.pin_name_entry.get_text().strip() or "Moonlight"
        if not (4 <= len(pin) <= 8) or not pin.isdigit():
            self._toast("请输入 4-8 位数字 PIN 码")
            return

        def _done(res: ApiResult | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"配对失败：{res}")
            elif res.auth_required:
                self._show_login_dialog()
            elif api_status_ok(res):
                self._toast(f"已提交配对：{name}")
                self.pin_entry.set_text("")
                self.refresh_all()
            else:
                err = res.data.get("error") if isinstance(res.data, dict) else None
                self._toast(f"配对失败：{err or res.error or '请确认客户端正在等待配对'}")

        self._run_bg(lambda: self.api.submit_pin(pin, name), _done)

    def _on_unpair_client(self, uuid: str, name: str) -> None:
        def _done(res: ApiResult | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"取消配对失败：{res}")
            elif res.auth_required:
                self._show_login_dialog()
            elif api_status_ok(res):
                self._toast(f"已取消配对：{name}")
                self.refresh_all()
            else:
                err = res.data.get("error") if isinstance(res.data, dict) else None
                self._toast(f"取消配对失败：{err or res.error or '未知错误'}")

        self._run_bg(lambda: self.api.unpair_client(uuid), _done)

    def _on_save_config(self) -> None:
        if not self._config_cache:
            self._toast("尚未加载到现有配置，请先登录并刷新后再保存，避免覆盖其他设置")
            return

        nvenc_idx = _selected_index(self.cfg_nvenc_preset_row, len(NVENC_PRESET_LABELS), 3)
        hevc_idx = _selected_index(self.cfg_hevc_row, len(CODEC_MODE_LABELS), 0)
        av1_idx = _selected_index(self.cfg_av1_row, len(CODEC_MODE_LABELS), 0)
        mic_idx = _selected_index(self.cfg_mic_row, len(MIC_BACKEND_VALUES), 0)
        updates = {
            "sunshine_name": self.cfg_name_row.get_text().strip(),
            "output_name": self.cfg_output_row.get_text().strip(),
            "encoder": self.cfg_encoder_row.get_text().strip(),
            "capture": self.cfg_capture_row.get_text().strip(),
            "nvenc_preset": str(nvenc_idx + 1),
            "hevc_mode": str(hevc_idx),
            "av1_mode": str(av1_idx),
            "audio_sink": self.cfg_audio_sink_row.get_text().strip(),
            "microphone_redirect_backend": MIC_BACKEND_VALUES[mic_idx],
            "upnp": "enabled" if self.cfg_upnp_row.get_active() else "disabled",
        }
        full_payload = merge_config_updates(self._config_cache, updates)

        def _done(res: ApiResult | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"保存失败：{res}")
            elif res.auth_required:
                self._show_login_dialog()
            elif api_status_ok(res):
                self._toast("配置已合并保存（部分设置重启服务后生效）")
                self.refresh_all()
            else:
                err = res.data.get("error") if isinstance(res.data, dict) else None
                self._toast(f"保存失败：{err or res.error or '未知错误'}")

        self._run_bg(lambda: self.api.save_config(full_payload), _done)

    def _show_app_editor(self, index: int, existing: dict[str, Any] | None) -> None:
        if not self.api.has_credentials and not self._apps_cache:
            self._show_login_dialog()
            return

        is_new = index < 0 or existing is None
        dialog = Adw.AlertDialog(
            heading="新增串流应用" if is_new else f"编辑应用：{existing.get('name', '')}",
            body="配置应用名称与启动命令；开启虚拟屏开关后，串流启动时将自动按客户端分辨率创建 Umbriel 虚拟屏，断开后自动销毁。",
        )
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        name_entry = Gtk.Entry(placeholder_text="应用名称（必填，如 Steam Big Picture）")
        cmd_entry = Gtk.Entry(placeholder_text="启动命令（可选，留空为桌面直通）")
        wd_entry = Gtk.Entry(placeholder_text="工作目录（可选）")
        existing_vdd_name = umbriel.extract_prep_output_name(existing.get("prep-cmd") if existing else None)
        fallback_vdd_name = (
            existing_vdd_name
            or self.cfg_output_row.get_text().strip()
            or self.vdd_name_row.get_text().strip()
            or "stream"
        )
        target_vdd_name = fallback_vdd_name if umbriel.NAME_RE.match(fallback_vdd_name) else "stream"
        vdd_check = Gtk.CheckButton(label=f"串流时自动创建/销毁 Umbriel 虚拟屏 ({target_vdd_name})")

        if existing:
            name_entry.set_text(str(existing.get("name") or ""))
            cmd_entry.set_text(str(existing.get("cmd") or ""))
            wd_entry.set_text(str(existing.get("working-dir") or ""))
            vdd_check.set_active(self._has_umbriel_prep_cmd(existing))

        for w in (name_entry, cmd_entry, wd_entry, vdd_check):
            form.append(w)
        dialog.set_extra_child(form)

        dialog.add_response("cancel", "取消")
        dialog.add_response("save", "保存")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def _on_response(_d: Adw.AlertDialog, response: str) -> None:
            if response != "save":
                return
            app_name = name_entry.get_text().strip()
            if not app_name or len(app_name.encode("utf-8")) > 256:
                self._toast("应用名称不能为空且 UTF-8 字节长度不能超过 256")
                return

            edit_app: dict[str, Any] = dict(existing) if existing else {}
            edit_app["index"] = -1 if is_new else index
            edit_app["name"] = app_name
            cmd_val = cmd_entry.get_text().strip()
            wd_val = wd_entry.get_text().strip()
            if cmd_val:
                edit_app["cmd"] = cmd_val
            else:
                edit_app.pop("cmd", None)
            if wd_val:
                edit_app["working-dir"] = wd_val
            else:
                edit_app.pop("working-dir", None)

            prep_list = [
                item
                for item in (edit_app.get("prep-cmd") or [])
                if isinstance(item, dict) and "umbriel output-create" not in str(item.get("do", ""))
            ]
            if vdd_check.get_active():
                prep_list.insert(0, umbriel.make_sunshine_prep_cmd(target_vdd_name))
            if prep_list:
                edit_app["prep-cmd"] = prep_list
            else:
                edit_app.pop("prep-cmd", None)

            def _save_with_fresh_apps() -> ApiResult:
                latest = self.api.list_apps()
                if not latest.ok:
                    return latest
                raw_latest = latest.data.get("apps", []) if isinstance(latest.data, dict) else []
                fresh_apps = [dict(a) for a in raw_latest if isinstance(a, dict)]
                if not is_new and index >= len(fresh_apps):
                    return ApiResult(ok=False, status=0, error="应用列表已变更，请刷新后重试")
                return self.api.save_app(fresh_apps, edit_app)

            def _done(res: ApiResult | Exception) -> None:
                if isinstance(res, Exception):
                    self._toast(f"保存应用失败：{res}")
                elif res.auth_required:
                    self._show_login_dialog()
                elif api_status_ok(res):
                    self._toast(f"已保存应用：{app_name}")
                    self.refresh_all()
                else:
                    err = res.data.get("error") if isinstance(res.data, dict) else None
                    self._toast(f"保存应用失败：{err or res.error or '未知错误'}")

            self._run_bg(_save_with_fresh_apps, _done)

        dialog.connect("response", _on_response)
        dialog.present(self)

    def _confirm_delete_app(self, index: int, name: str) -> None:
        dialog = Adw.AlertDialog(
            heading=f"删除应用「{name}」？",
            body="此操作会从 Sunshine 应用列表中移除该条目，不会卸载本机程序。",
        )
        dialog.add_response("cancel", "取消")
        dialog.add_response("delete", "删除")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def _on_response(_d: Adw.AlertDialog, response: str) -> None:
            if response != "delete":
                return

            def _done(res: ApiResult | Exception) -> None:
                if isinstance(res, Exception):
                    self._toast(f"删除失败：{res}")
                elif res.auth_required:
                    self._show_login_dialog()
                elif api_status_ok(res):
                    self._toast(f"已删除应用：{name}")
                    self.refresh_all()
                else:
                    err = res.data.get("error") if isinstance(res.data, dict) else None
                    self._toast(f"删除失败：{err or res.error or '未知错误'}")

            self._run_bg(lambda: self.api.delete_app(index), _done)

        dialog.connect("response", _on_response)
        dialog.present(self)

    def refresh_logs(self) -> None:
        def _done(text: str | Exception) -> None:
            self._logs_full = str(text)
            self._apply_log_filter()

        self._run_bg(lambda: read_service_logs(200), _done)

    def _apply_log_filter(self) -> None:
        needle = self.log_filter.get_text().strip().lower()
        if not needle:
            shown = self._logs_full
        else:
            shown = "\n".join(
                line for line in self._logs_full.splitlines() if needle in line.lower()
            )
        self.log_buffer.set_text(shown or "（无匹配日志）")

    def _copy_logs(self) -> None:
        start, end = self.log_buffer.get_bounds()
        text = self.log_buffer.get_text(start, end, False)
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(text)
            self._toast("已复制当前日志到剪贴板")

    # ------------------------------------------------------------------
    # Login / Logout Dialog (libsecret keyring optional)
    # ------------------------------------------------------------------
    def _on_auth_button_clicked(self) -> None:
        if not self._logged_in_user:
            self._show_login_dialog()
            return
        dialog = Adw.AlertDialog(
            heading=f"当前已登录：{self._logged_in_user}",
            body="可以选择切换账号，或退出登录并清除系统密钥环中保存的凭据。",
        )
        dialog.add_response("cancel", "取消")
        dialog.add_response("switch", "切换账号")
        dialog.add_response("logout", "退出并清除凭据")
        dialog.set_response_appearance("logout", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp == "switch":
                self._show_login_dialog()
            elif resp == "logout":
                self.api.clear_credentials()
                self._logged_in_user = ""
                self.auth_btn.set_label("登录 API")
                self._run_bg(lambda: keyring.clear_credentials(self.base_url), lambda *_: None)
                self._toast("已退出登录并清除已保存凭据")
                self.refresh_all()

        dialog.connect("response", _on_resp)
        dialog.present(self)

    def _show_login_dialog(self) -> None:
        dialog = Adw.AlertDialog(
            heading="登录 Foundation Sunshine",
            body="输入你在 WebUI (https://localhost:47990) 设置的管理员账号密码。",
        )
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        user_entry = Gtk.Entry(placeholder_text="用户名")
        if self._logged_in_user:
            user_entry.set_text(self._logged_in_user)
        pass_entry = Gtk.PasswordEntry(show_peek_icon=True)
        pass_entry.set_property("placeholder-text", "密码")
        remember_check = Gtk.CheckButton(
            label="记住密码（安全保存到系统密钥环 libsecret）"
            if keyring.SECRET_AVAILABLE
            else "当前环境未检测到 libsecret（凭据仅保存在本次运行内存中）"
        )
        remember_check.set_sensitive(keyring.SECRET_AVAILABLE)
        remember_check.set_active(keyring.SECRET_AVAILABLE)

        form.append(user_entry)
        form.append(pass_entry)
        form.append(remember_check)
        dialog.set_extra_child(form)

        dialog.add_response("cancel", "取消")
        dialog.add_response("login", "登录")
        dialog.set_response_appearance("login", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("login")
        dialog.set_close_response("cancel")

        def _on_response(_d: Adw.AlertDialog, response: str) -> None:
            if response != "login":
                return
            user = user_entry.get_text().strip()
            pwd = pass_entry.get_text()
            save_to_keyring = remember_check.get_active() and keyring.SECRET_AVAILABLE
            if not user or not pwd:
                self._toast("用户名和密码不能为空")
                return

            def _do_login() -> tuple[ApiResult, bool]:
                res = self.api.login(user, pwd)
                saved_ok = False
                if res.ok and save_to_keyring:
                    saved_ok = keyring.save_credentials(self.base_url, user, pwd)
                return res, saved_ok

            def _done(outcome: tuple[ApiResult, bool] | Exception) -> None:
                if isinstance(outcome, Exception):
                    self._toast("登录失败，请检查账号密码或先在 WebUI 完成首次初始化")
                    return
                res, saved_ok = outcome
                if not res.ok:
                    self._toast("登录失败，请检查账号密码或先在 WebUI 完成首次初始化")
                else:
                    self._logged_in_user = user
                    self.auth_btn.set_label(f"已登录 ({user})")
                    self.auth_banner.set_revealed(False)
                    if save_to_keyring and saved_ok:
                        suffix = "（已写入系统密钥环）"
                    elif save_to_keyring and not saved_ok:
                        suffix = "（密钥环不可用，仅本次运行有效）"
                    else:
                        suffix = ""
                    self._toast(f"登录成功{suffix}")
                    self.refresh_all()

            self._run_bg(_do_login, _done)

        dialog.connect("response", _on_response)
        dialog.present(self)


class FoundationPanelApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(CUSTOM_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def do_activate(self) -> None:
        win = self.props.active_window
        if win is None:
            win = FoundationPanelWindow(self)
        win.present()


def main() -> int:
    app = FoundationPanelApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
