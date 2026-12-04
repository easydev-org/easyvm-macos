# macOS 14 全自动安装 —— 设计（v3：patch Recovery 引导 + HTTP share，实测通过）

## 结论

macOS 14 的无人值守安装**不点任何 GUI**：patch Recovery 镜像，让它在画菜单的位置改为执行我们的
脚本，由脚本调 Apple 自己的 `startosinstall` 抹盘+复制，并在 prepare 完成的瞬间把账号、自动登录、
首启 daemon 写进目标卷。

**已在本地 pod 实测跑通到复制完成**（磁盘从 0 涨到 28G），bootstrap → 拉脚本 → 选盘 → erase →
startosinstall 全程无 GUI。首启 payload 的两个目录/plist bug 已修（见下）。

## 机制（与 dockur/macos 同源，但通道不同）

```
patch_recovery.py 改 recovery.dmg 两块：
  rc.cdrom.sh 开头注释块  →  同步拉取 http://172.30.0.1:8080/shared/m14-launch.sh 并执行
  /usr/libexec/recoveryosd →  /private/etc/rc.cdrom.sh   （launchd 的 recoveryosd job 改为跑 rc.cdrom.sh）

m14-launch.sh（Recovery 内，同步执行）：
  1. 等 share 可达
  2. find startosinstall，检查 --agreetolicense/--pidtosignal/--rebootdelay
  3. 选盘：最大的可写物理盘 >= 16GiB（disk0 = 85.9G，排除 boot.img 268M 和恢复盘 3.2G）
  4. diskutil eraseDisk APFS "Macintosh HD" GPT /dev/diskN
  5. startosinstall --volume ... --agreetolicense --rebootdelay 300 --pidtosignal $$ &
  6. 收 SIGUSR1（prepare 完成、目标卷仍挂载）→ 写首启 payload → 回信号放行 → 重启
```

## 关键实测结论（都写进了代码注释）

1. **必须同步，不能 fork**。fork 到后台的子 shell 里 `diskutil` 报
   `DiskArbitration framework unavailable` 且 6 分钟不恢复；同一个 `rc.cdrom.sh` 里**同步**跑
   `diskutil` t=0 就正确列出三块盘。dockur 的 9p mount 天然是同步的，所以它没踩到。
   早期的"同步会卡死"是另一回事：网络在最开始几秒没起，所以 bootstrap 要**带重试**的同步。

2. **`startosinstall --usage` 里没有 `--nointeraction`**（Sonoma 实测）。dockur 传它是别的版本。
   Sonoma 的正确 flag 是 `--agreetolicense --pidtosignal --rebootdelay`（`--volume` 未列出但可用）。

3. **`/private/etc` 和 `Library/Preferences` 在刚 erase 的卷里不存在**。写 kcpassword 前必须
   `mkdir -p`，否则 curl GET 成功但写文件失败。

4. **PlistBuddy 不能编辑零字节文件**。`com.apple.loginwindow.plist` 不存在时，先写一个最小合法
   `<dict/>` plist 再 PlistBuddy 编辑，否则 `Add :autoLoginUser` 报 not a valid plist。

5. **Apple CDN 必须直连**（egress 代理每响应截断 1MiB）；token 过期后 206 返回 0 字节。

6. **agent 在 guest 里是 `-connect 172.30.0.1:47590`（reverse channel）**，不是 `-port`。
   流水线是 NAT-only，agent 主动外连 daemon 的 bridge listener；`-port` 监听模式外面连不进来。

## 通道：HTTP share，不用 9p

dockur 用 virtio-9p；这里用 daemon 的 HTTP share（`172.30.0.1:8080/shared/<name>`），和 Windows
leg 拉 agent 同一个通道。Recovery 早期网络可达（实测 patched image 启动时 POST 到了 host）。
这样不需要额外 QEMU 设备，传输层各 leg 统一。

## 首启：setup assistant 不出现 + 我们的 agent

`prepare_first_boot` 在 SIGUSR1 时写进目标卷：
- `.AppleSetupDone` / `.skipbuddy` → Setup Assistant 不启动
- dslocal 用户记录（make-account.py 在 host 生成 PBKDF2）→ 有 admin 账号
- `/etc/kcpassword` + loginwindow autoLoginUser → 自动登录
- `Library/LaunchDaemons/org.easyvm.firstboot.plist` → 首启跑 firstboot.sh

`firstboot.sh`：等 share → 拉 `easyvm-agent-macos-amd64` → 装成
`Library/LaunchDaemons/org.easyvm.agent.plist`（`-connect 172.30.0.1:47590`）→ 上报 AGENT_OK →
删除自己。之后从 daemon 用 `agent /healthz`、`agent /exec` 驱动。

## 在 GitHub Actions 上跑（正式路径）

本地 pod 只是测量台（GUI 时代需要看画面）。正式运行在 GitHub：
- `ubuntu-24.04` runner **有 `/dev/kvm` 和 `/dev/net/tun`**（本地 pod 没有 tun，只能用 user-net）。
- daemon 作为 `services:` 容器跑，带 `--device /dev/kvm --device /dev/net/tun --cap-add NET_ADMIN NET_RAW`。
- 所以 GitHub 上 tap 网络是真的，`172.30.0.1:8080` 直接可用，比本地 pod 更接近生产。
- macos-15/26 已在 GitHub 上 success（1h9m / 2h5m），证明 runner 能力足够。

**前置 tag**（14 的 leg 依赖，`artifacts-publish.yml` 产出）：
- `macos-recovery-sonoma`（从 Apple 取，`scripts/fetch-recovery.py`）
- `macos-asset-easyvm-agent`（`easyvm-agent` darwin-amd64 镜到 ghcr）
- `macos-firmware-15-{boot,rom,vars}`（已有）

## 不做什么

- 不做 GUI 点击 / OCR 页面判定
- 不用 9p
- 不改 easyvm-agent 的 Windows 服务化
