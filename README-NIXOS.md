# Foundation Sunshine — NixOS + Umbriel (Wayland) + NVIDIA

本分支（`nixos-wayland`）基于社区 Linux 移植分支 `QiE2035/foundation-sunshine` (`linux-migration`, `16a99c5`)，补充了 NixOS Flake、NixOS 系统模块、轻量 Chrome 独立窗口 WebUI 启动器与 Linux/NVIDIA 关键修复补丁。

## 已包含的修复与特性

1. **纯净 Flake 接入与彻底解耦的构建缓存**：
   - 将 Linux 构建所需的 10 个子模块固定为 `flake.nix` 的 `inputs` 并在 `postUnpack` 注入，消费者直接写 `github:purilin/foundation-sunshine/nixos-wayland` 即可（无需 `?submodules=1`）。
   - `nix/ui.nix` 使用 `pkgs.importNpmLock` + `importNpmLock.buildNodeModules` 直接从补齐 `resolved`/`integrity` 的 `nix/ui-package-lock.json` 解析前端依赖，**无需手工算 Hash**。
   - **C++/CUDA 与前端彻底解耦**：`nix/package.nix` 将重型编译拆为 `foundation-sunshine-unwrapped`（零前端依赖），通过 `nix/patches/linux-web-dir-env.patch` 支持 `SUNSHINE_WEB_DIR` 运行时目录，并由轻量 `stdenvNoCC` 包装层拼装前端；配合 `flake.nix` 的 `lib.fileset` 隔离，**后续修改 WebUI 补丁、模块、启动器或文档均不会触发 C++/CUDA 重编**。
2. **轻量 Chrome 独立窗口 WebUI 启动器 (`nix/webui-launcher.nix`)**：
   - 默认随模块安装（`enableWebUILauncher = true`），提供 **Foundation Sunshine 控制台** `.desktop` 入口与图标，零 GTK/Python 额外闭包。
   - 点击自动确保 `foundation-sunshine.service` 已启动并等待端口就绪，再以 Chrome `--app=https://localhost:47990 --ozone-platform-hint=auto` 独立窗口打开（原生 Wayland 渲染，复用日常 Chrome Profile Cookie 与内置 30 天 Remember-Me 会话，勾一次「记住我」即可长期免登录）。
   - 右键应用图标支持一键「重启 Sunshine 服务」或「在默认浏览器中打开」。
3. **WebUI Linux 适配、自动虚拟屏与类 Windows 布局编排 (`nix/patches/webui-linux-unavailable.patch`, `nix/patches/linux-display-layout-api.patch`)**：
   - 向 Linux 开放 **显示器卡片 (`DisplayOutput`)** 与 **基地虚拟显示器 (`DisplayVirtual`)** 真实控制面板，提供「**客户端连接时自动创建虚拟显示器**」开关（设置 `output_name = ZakoHDR` 并保持 `resolution_change`/`refresh_rate_change = automatic`，自动按 Moonlight 客户端请求的分辨率与刷新率动态生成虚拟屏）。
   - 在 `DisplayVirtual` 内置 **类 Windows 拖拽式多屏布局编辑器**（支持边缘磁吸、一键上下左右对齐、缩放 `Scale 0.5x–4x` 与旋转 `0°/90°/180°/270°`），通过 `GET/POST /api/display/layout` 实时调用 `wlr-randr`（先 `--dryrun` 校验再应用）并将虚拟屏位置/缩放/方向持久化到 `vdd_layout.json`，下次客户端连接自动套用（按相对方位自动适配物理屏分辨率变化）。
   - 在 `Display.vue` 中对 Windows 专属的 `DisplayHdr` 与 `DisplayQuality`（RTX HDR / DLSS NR）保留静态占位横幅，避免触发 Windows 接口报错。
   - 在 `DisplayAdvanced.vue` 中屏蔽 Linux 下无意义的 `MatLiveSettings`（每 3s 轮询 `/api/mat/status`）与 `NvidiaVsyncCard`。
4. **NixOS + NVIDIA C++ 兼容性补丁**：
   - `nix/patches/nvenc-linux-version-check.patch`：修复上游 `nvenc_cuda.cpp` 误把 `NvEncodeAPIGetMaxSupportedVersion()` 返回的 `(major<<4)|minor` 当作 `NVENCAPI_VERSION` 比较导致 Linux NVENC 必败并退回花屏 `av1_vulkan` 的严重 Bug。
   - `nix/patches/linux-web-dir-env.patch`：支持通过 `SUNSHINE_WEB_DIR` 运行时指定前端静态目录，解耦 C++ 与 WebUI 构建缓存。
   - `nix/patches/linux-path-lookup.patch`：修复 `wlr_randr.cpp` 与 `compositor_output.cpp` 硬编码 `/usr/bin` 导致 NixOS 上永远检测不到合成器工具的问题。
   - `nix/patches/cuda-cstdint.patch`：为 `cuda.cu` 补齐 `<cstdint>` 头文件（GCC 13/14 兼容），并在 `nix/package.nix` 中兼容系统 Boost 下的 `Boost::asio`/`Boost::beast` header-only 目标。
   - `nix/patches/linux-backend-fixes.patch`：修复 Linux PulseAudio 默认输出查询空指针崩溃与瞬态恢复丢失归属问题、补齐 `/dev/uinput` 可写性预检日志与 `libcap` CMake 警告。
5. **NixOS + Umbriel + NVIDIA 模块 (`nix/module.nix`)**：
   - 通过 `overlays.default` 复用宿主 `nixpkgs`，避免双份闭包。
   - 使用 `autoAddDriverRunpath` 将 `/run/opengl-driver/lib` 写入 ELF `DT_RUNPATH`（兼容 `AT_SECURE=1` 且不污染子进程 `LD_LIBRARY_PATH`）。
   - 默认开启 `capSysAdmin = true` 与 `enableVirtualDisplay = true`，通过 `security.wrappers` 向真实 ELF（`unwrapped/bin/sunshine`）授予 `cap_sys_admin,cap_dac_read_search,cap_dac_override,cap_sys_ptrace+p`，同时支持 Umbriel KMS 抓屏与 Linux 原生虚拟显示器（VDD）；systemd 注入 `SUNSHINE_WEB_DIR` 并在 `path` 中暴露 `wlr-randr` 与 `xdg-utils`，等待 `pipewire-pulse.service` 启动。
   - 自动启用 `services.avahi`（Moonlight mDNS 发现）、`hardware.uinput.enable` 与 `uhid` 规则，在 `services.sunshine` 端口冲突时通过断言拦截，并在缺少 `services.pipewire.pulse.enable` 时发出警告。

## 直接试构建

```bash
# 构建主程序（含 CUDA/NVENC）
nix build github:purilin/foundation-sunshine/nixos-wayland

# 单独试跑 Chrome WebUI 独立窗口启动器
nix run github:purilin/foundation-sunshine/nixos-wayland#foundation-sunshine-webui
```

## 直接接入 `/etc/nixos/flake.nix`

```nix
inputs = {
  foundation-sunshine.url = "github:purilin/foundation-sunshine/nixos-wayland";
};
```

```nix
{ inputs, ... }:
{
  imports = [ inputs.foundation-sunshine.nixosModules.default ];
  nixpkgs.overlays = [ inputs.foundation-sunshine.overlays.default ];

  services.foundation-sunshine = {
    enable = true;
    enableWebUILauncher = true;  # 默认 true，安装 Chrome 独立窗口 .desktop 入口
    autoStart = true;
    capSysAdmin = true;          # 默认 true，Umbriel 走 KMS 抓屏必需
    enableVirtualDisplay = true; # 默认 true，授予 Linux 原生 VDD 所需内核权限
    # cudaArchitectures = [ "89" ]; # 可选：填本机显卡 SM 架构（30系=86 / 40系=89 / 50系=120）大幅缩短编译时间
    openFirewall = true;
    openWebUI = false;           # 默认仅本机访问 https://localhost:47990
    users = [ "purilin" ];
  };
}
```

> 在应用启动器中搜索 **Foundation Sunshine 控制台** 即可直接以 Chrome 独立窗口打开；首次登录时勾选「记住我」即可持久化会话（服务重启不掉登录）。

## 常见排查与进阶配置

- **Linux 原生虚拟显示器（对齐手机/平板分辨率）**：
  - 模块默认开启 `enableVirtualDisplay = true`，Sunshine 会自动挑选显卡上一个**未接线的空闲 DP/HDMI 接口**，通过内核 `debugfs` `edid_override` 动态注入客户端请求的分辨率和刷新率并点亮虚拟屏。
  - 在 WebUI → **显示 → 基地虚拟显示器** 中打开「**客户端连接时自动创建虚拟显示器**」，即可在 Moonlight 连接时按客户端请求的分辨率与刷新率自动创建虚拟屏、断开自动清理；同页可直接拖拽调整虚拟屏与物理屏的相对位置、缩放（Scale）与旋转方向，保存后每次连接自动生效。
  - 若显卡所有物理接口都已插满，则无空闲接口可供 VDD 使用，可改用 HDMI/DP 欺骗器或留空 `output_name` 串流当前物理显示器。
  - 注意：内核 `debugfs`（`/sys/kernel/debug/dri`）写入在开启 Secure Boot / Kernel Lockdown 时可能被内核拦截；如遇虚拟屏创建失败可先检查内核 lockdown 状态。
- **音频串流与虚拟麦克风**：Linux 音频采集和虚拟麦克风通过 `libpulse` 实现。如果主机使用 PipeWire，请确保 NixOS 配置中已启用 `services.pipewire.pulse.enable = true;`（否则构建时会收到警告），并在 WebUI → **音频** 中确认未关闭串流音频。
- **AI 密钥安全存储（`org.freedesktop.secrets`）**：如果在日志中看到 `Reading the LLM credential from the keyring: The name is not activatable`，说明当前 Wayland 会话没有运行 Secret Service 守护进程。若需在 WebUI 保存 AI/LLM 凭据，可在 NixOS 中启用 `services.gnome.gnome-keyring.enable = true;`（并按登录管理器配置对应 PAM `enableGnomeKeyring = true` 自动解锁），或启用 KeePassXC 的 Secret Service 集成。
- **缩短编译时间**：默认构建会同时编译多代 NVIDIA CUDA 架构（SM 75/80/86/89/90）。在模块中设置 `cudaArchitectures = [ "89" ];`（按显卡填单个架构：RTX 30 系 `"86"`、40 系 `"89"`、50 系 `"120"`）可显著缩短首次编译时间。
