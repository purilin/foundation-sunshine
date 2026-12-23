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


class FoundationPanelWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="Foundation Sunshine 控制面板")
        self.set_default_size(1020, 680)
        self.set_size_request(760, 520)

        self.base_url = DEFAULT_URL
        self.port = _parse_port(self.base_url)
        self.api = SunshineApiClient(self.base_url)
        self._config_cache: dict[str, Any] = {}
        self._logs_full: str = ""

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
        self.refresh_all()

    def _toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(3)
        self.toast_overlay.add_toast(toast)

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
            ("streaming", "串流与设备", "video-display-symbolic"),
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
        self.auth_btn.set_tooltip_text("登录 Sunshine 管理账号以读写配对、配置与应用")
        self.auth_btn.connect("clicked", lambda *_: self._show_login_dialog())
        header.pack_end(self.auth_btn)

        content_toolbar.add_top_bar(header)

        self.auth_banner = Adw.Banner(title="Sunshine API 需要身份验证才能读取配对设备与配置")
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
            "streaming": "串流与设备",
            "apps": "应用列表",
            "logs": "日志与诊断",
        }
        self.content_title.set_title(titles.get(page_id, "控制面板"))
        self.stack.set_visible_child_name(page_id)
        if page_id == "logs" and not self._logs_full:
            self.refresh_logs()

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
        self.card_display = self._make_metric_card("合成器 / 显示", "检测中…", "Wayland 抓屏")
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

        webui_row = Adw.ActionRow(
            title="在浏览器中打开完整 WebUI",
            subtitle=f"{self.base_url}（包含高级编码参数与全部配置项）",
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
    # Page 3: Streaming & Devices
    # ------------------------------------------------------------------
    def _build_streaming_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        cfg_group = Adw.PreferencesGroup(
            title="核心串流配置",
            description="基于当前完整配置合并保存，不会覆盖其他高级参数（部分选项需重启服务生效）",
        )
        self.cfg_name_row = Adw.EntryRow(title="主机名称 (sunshine_name)")
        self.cfg_encoder_row = Adw.EntryRow(title="编码器 (encoder，留空自动 / nvenc)")
        self.cfg_capture_row = Adw.EntryRow(title="抓屏后端 (capture，留空自动 / wlr / portal)")
        self.cfg_upnp_row = Adw.SwitchRow(title="启用 UPnP 自动端口映射")

        save_row = Adw.ActionRow(title="保存配置", subtitle="合并写入 Sunshine /api/config")
        save_btn = Gtk.Button(label="保存")
        save_btn.add_css_class("suggested-action")
        save_btn.set_valign(Gtk.Align.CENTER)
        save_btn.connect("clicked", lambda *_: self._on_save_config())
        save_row.add_suffix(save_btn)

        cfg_group.add(self.cfg_name_row)
        cfg_group.add(self.cfg_encoder_row)
        cfg_group.add(self.cfg_capture_row)
        cfg_group.add(self.cfg_upnp_row)
        cfg_group.add(save_row)
        page.add(cfg_group)

        unavail_group = Adw.PreferencesGroup(
            title="Windows 专属组件（Linux 暂不可用）",
            description="以下 Foundation Panel 功能依赖 Windows 内核驱动或 Win32 API，当前以占位提示方式保留",
        )
        for title, sub in (
            ("基地虚拟显示器 (ZakoVDD)", "Linux / Umbriel 请使用合成器原生虚拟输出替代"),
            ("Vulkan HDR Bridge", "当前仅支持 Windows DXGI / Vulkan 互操作链路"),
            ("RTSS 帧率同步 / MAT 实时调优", "依赖 Windows RTSS 与内核指标接口"),
            ("USB/IP 驱动与 ViGEmBus", "Linux 已通过内核 uinput / uhid 原生模拟手柄输入"),
        ):
            row = Adw.ActionRow(title=title, subtitle=sub)
            badge = Gtk.Label(label="Linux 暂不支持")
            badge.add_css_class("status-pill-off")
            badge.set_valign(Gtk.Align.CENTER)
            row.add_suffix(badge)
            unavail_group.add(row)
        page.add(unavail_group)

        return page

    # ------------------------------------------------------------------
    # Page 4: Apps
    # ------------------------------------------------------------------
    def _build_apps_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        self.apps_group = Adw.PreferencesGroup(
            title="已配置串流应用",
            description="来自 Sunshine GET /api/apps；新增或编辑复杂启动命令可点击左下角打开完整 WebUI",
        )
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
    # Data Refresh & Actions
    # ------------------------------------------------------------------
    def refresh_all(self) -> None:
        _run_async(lambda: get_system_snapshot(self.port), self._on_snapshot_ready)
        _run_async(self.api.get_config, self._on_config_ready)
        _run_async(self.api.list_clients, self._on_clients_ready)
        _run_async(self.api.list_apps, self._on_apps_ready)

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
        self.cfg_encoder_row.set_text(str(res.data.get("encoder", "")))
        self.cfg_capture_row.set_text(str(res.data.get("capture", "")))
        upnp_val = str(res.data.get("upnp", "disabled")).lower()
        self.cfg_upnp_row.set_active(upnp_val in ("enabled", "true", "1"))

        enc = res.data.get("encoder") or "自动 (NVENC)"
        cap = res.data.get("capture") or "自动 (Wayland)"
        self.card_gpu[2].set_label(f"编码器：{enc}")
        self.card_display[2].set_label(f"抓屏后端：{cap}")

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
            msg = "请先登录 API 查看串流应用" if need_auth else "无法读取应用列表"
            row = Adw.ActionRow(title=msg)
            self.apps_group.add(row)
            self._app_rows.append(row)
            return

        apps = res.data.get("apps", []) if isinstance(res.data, dict) else []
        if not apps:
            row = Adw.ActionRow(title="暂无配置应用")
            self.apps_group.add(row)
            self._app_rows.append(row)
            return

        for app in apps:
            if not isinstance(app, dict):
                continue
            name = str(app.get("name") or "未命名应用")
            raw_cmd = app.get("cmd") or app.get("detached")
            if isinstance(raw_cmd, list):
                cmd = ", ".join(str(x) for x in raw_cmd if x) or "桌面直通 / 默认命令"
            else:
                cmd = str(raw_cmd) if raw_cmd else "桌面直通 / 默认命令"
            row = Adw.ActionRow(title=name, subtitle=cmd)
            self.apps_group.add(row)
            self._app_rows.append(row)

    def _on_service_action(self, action: str) -> None:
        self._toast(f"正在执行 {action}…")

        def _done(res: tuple[bool, str] | Exception) -> None:
            if isinstance(res, Exception):
                self._toast(f"操作失败：{res}")
            else:
                ok, msg = res
                self._toast(msg if ok else f"操作失败：{msg}")

            def _delayed_refresh() -> bool:
                self.refresh_all()
                return GLib.SOURCE_REMOVE

            GLib.timeout_add(700, _delayed_refresh)

        _run_async(lambda: control_service(action), _done)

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

        _run_async(lambda: self.api.submit_pin(pin, name), _done)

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

        _run_async(lambda: self.api.unpair_client(uuid), _done)

    def _on_save_config(self) -> None:
        if not self._config_cache:
            self._toast("尚未加载到现有配置，请先登录并刷新后再保存，避免覆盖其他设置")
            return

        updates = {
            "sunshine_name": self.cfg_name_row.get_text().strip(),
            "encoder": self.cfg_encoder_row.get_text().strip(),
            "capture": self.cfg_capture_row.get_text().strip(),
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

        _run_async(lambda: self.api.save_config(full_payload), _done)

    def refresh_logs(self) -> None:
        def _done(text: str | Exception) -> None:
            self._logs_full = str(text)
            self._apply_log_filter()

        _run_async(lambda: read_service_logs(200), _done)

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
    # Login Dialog (in-memory only, never persisted in plaintext)
    # ------------------------------------------------------------------
    def _show_login_dialog(self) -> None:
        dialog = Adw.AlertDialog(
            heading="登录 Foundation Sunshine",
            body="输入你在 WebUI (https://localhost:47990) 设置的管理员账号密码，仅保存在当前进程内存中。",
        )
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        user_entry = Gtk.Entry(placeholder_text="用户名")
        pass_entry = Gtk.PasswordEntry(show_peek_icon=True)
        pass_entry.set_property("placeholder-text", "密码")
        form.append(user_entry)
        form.append(pass_entry)
        dialog.set_extra_child(form)

        dialog.add_response("cancel", "取消")
        dialog.add_response("login", "登录")
        dialog.set_response_appearance("login", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("login")

        def _on_response(_d: Adw.AlertDialog, response: str) -> None:
            if response != "login":
                return
            user = user_entry.get_text().strip()
            pwd = pass_entry.get_text()
            if not user or not pwd:
                self._toast("用户名和密码不能为空")
                return

            def _done(res: ApiResult | Exception) -> None:
                if isinstance(res, Exception) or not res.ok:
                    self._toast("登录失败，请检查账号密码或先在 WebUI 完成首次初始化")
                else:
                    self.auth_btn.set_label(f"已登录 ({user})")
                    self.auth_banner.set_revealed(False)
                    self._toast("登录成功")
                    self.refresh_all()

            _run_async(lambda: self.api.login(user, pwd), _done)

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
