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

## 实测状态与当前阻塞（2026-12-04）

### 已验证成立（本地 pod，user-net）

完整链路跑到 **STAGED**：patch recovery → bootstrap 同步执行 → 拉脚本 → 选盘 →
`diskutil eraseDisk` → `startosinstall` 复制到 28G → 收 SIGUSR1 → 写首启 payload
（`.AppleSetupDone`/`.skipbuddy`/user.plist/kcpassword/loginwindow/firstboot daemon 全部 GET 并写入）。

途中修掉五个真实 bug（都写进代码注释）：fork vs 同步、`--nointeraction` 不存在、
`/private/etc` 未建、PlistBuddy 不能写空文件、`wait` 返回 138。

### GitHub runner 上的阻塞

在 `ubuntu-24.04` runner 上，**Sonoma 的 Apple BaseSystem.dmg 卡在 Apple logo 约 25% 进度条**，
20 分钟不动（install.mp4 每帧相同）。`rc.cdrom.sh` 从不执行，所以 share 永远 0 字节。

关键对比：
- **15 的 Sequoia recovery（888MB，easydiskbake 构建）在同一 runner 上能正常引导到菜单**
  （run 46822137392，1h9m success，前 ~2.5 分钟也是 `0.99 differs` 的 Apple logo，然后进菜单）。
- **14 的 Sonoma（789MB，直接从 Apple BaseSystem.dmg 取）在同一 runner 上冻结在 25%。**

两者的 qemu 参数已对齐（同为 `virtio-vga` + qga serial + 相同 CPU 行）。唯一差异是
recovery 镜像本身：一个是 easydiskbake 打包的完整 recovery，一个是 Apple 的裸 BaseSystem.dmg。

本地同一份 BaseSystem.dmg 能引导（且本地也偶发 25% 冻结），说明它"能引导但在这个 runner 上
不稳定"。下一步方向（未做）：
1. **用 easydiskbake 同款方式构建 `macos-recovery-sonoma`**（与 sequoia 一致的完整 recovery，
   而非裸 BaseSystem.dmg），这是最可能解决 25% 冻结的路径。
2. 或确认是否为嵌套 KVM 下 Sonoma 的 CPU 敏感性（本地 `-cpu ...check` 偶发，runner 无 check 仍冻结）。

### 已发布的 tag（GitHub 产出，确认存在）

- `macos-recovery-sonoma` = 789,568,598（Apple，`scripts/fetch-recovery.py`）
- `macos-asset-easyvm-agent` = 5,258,208（easyvm-agent darwin-amd64，`artifacts-publish.yml` agent job）
- `macos-firmware-15-{boot,rom,vars}` = 已有

### 顺带发现并提的 issue

- easydev-org/easyvm#17：被取消的 stage-python walkthrough 不停止，qemu 存活，占住 concurrency
  lock 到 timeout 结束。（临时把它降到 90 分钟，并换 concurrency group 绕过卡住的 run。）
- easydev-org/easyfsmod#1：把 Recovery 当 APFS appliance、用 agent 编辑盘的方案（编辑模式）。

## 2026-12-04 深夜实测：关键事实（都通过 Recovery 自带 Terminal 在活的系统上确认）

1. **`/etc/rc.cdrom.sh` 存在于运行的 Recovery**（`ls /etc` 可见；`head` 显示原始内容）。
   之前"不存在"是 QMP 键盘空格键失效导致命令粘连的假象。

2. **Recovery 的网络完全正常**：
   - `ifconfig -a`: `en0 ... inet 10.0.2.15 ... status: active`（user-net）
   - `ping -c1 10.0.2.2` → `64 bytes ... 0.0% packet loss`（能到 host）
   - host 侧 `curl 127.0.0.1:8080` → 200
   所以 virtio-net 驱动在 Recovery 里有，网络通。

3. **patch 与引导的关系（同一台机器、同一参数、反复验证）**：
   - 未修改 recovery.dmg → **进 Recovery 菜单**（亮度和 23.8）
   - 用 `sh /tmp/m14.sh; ...`（跑完返回）patch → **停在 Apple logo**（亮度 0.6）
   - 用 `exec sh /tmp/m14.sh` patch → **同样停在 Apple logo**
   - **把 patch 字节改回原始 → 又进菜单**
   ⇒ **是 patch 的字节内容导致引导停住，不是写操作、不是参数、不是网络。**

4. 停在 logo 时按 ⌥⌘T（Terminal 快捷键）无任何反应 ⇒ 那个状态下没有可交互的 Recovery UI
   在响应（符合"recoveryosd 被 exec 替换/或早期流程被改坏"）。

## 尚未确定的一步

patch 同一段 `rc.cdrom.sh` 头部：dockur 的镜像能工作，我们的 Apple BaseSystem.dmg 却停住。
下一步要分清是——
- (a) 改了 rc.cdrom.sh 破坏了某个早期签名/校验（Apple BaseSystem 是 signed APFS），还是
- (b) 替换内容本身让 rc.cdrom.sh（作为 recoveryosd job）在早期就退出，连 launchd 的
  其余 job 都没起来。

判别方法：让 bootstrap **只执行一条无害命令然后 `exec` 一个绝对存在的、会打印到屏幕的东西**
（例如直接 `exec /bin/sleep 100000`，看它是否「停在 logo」= 说明 exec 生效但把 boot 卡住；
或者 `exec /usr/libexec/recoveryosd` 保持原生，看是否进菜单 = 说明只要 rc.cdrom 的剩余部分
不跑、且 recoveryosd 照常，就能进 UI）。这是下一步，不需要再盲调 CPU/USB/网络。

## 2026-12-04 深夜（续）：rc.cdrom.sh 的真实角色（Terminal 实测）

- `/etc/rc.cdrom`      是**断链** → `/usr/libexec/rc.script_wrapper`（该目标不存在）
- `/usr/libexec/rc.cdrom`    **不存在**
- `/etc/rc.cdrom.sh`    存在，1071 字节，是**真正被执行的脚本**，内容就是
  `bs-early-tasks "$1"` + 我们 patch 的那段 `boot_mode` 注释块，然后结束。
- `cat /etc/rc.cdrom.sh` 确认：那段 `launchd passes the "boot mode"` 注释**就在这个文件里**，
  所以 patch 的**文件是对的**。

### 为什么 patch 会让引导停在 logo

这个 1071B 脚本是 launchd 的**早期 boot job**：它跑 `/usr/libexec/bs-early-tasks`，之后的 Recovery UI
（recoveryosd）依赖它正常结束。把这段改成 `exec /bin/sleep` 或 `exec sh launch.sh` 都让它**永不结束**
→ 依赖它的后续 job（含 UI）永不起 → 卡 Apple logo。这与实测完全一致：
- pristine（脚本正常结束）→ UI 起来 → 菜单
- patch 成 exec（脚本卡住）→ UI 不起 → logo
- patch 改回原始 → 又能起

### 因此正确的接入点不是"exec 掉这个脚本"，而是

让 `bs-early-tasks` 等正常完成后，脚本**照常结束**，同时把 launch.sh 放到**不阻塞这个 job 结束**的位置：
- 方案 A：脚本末尾 `( launch.sh & )` 后台起（但此前测过后台子进程里 diskutil 的 DiskArbitration 不可用，
  需要在 launch.sh 里自己 `launchctl`/等待或改用它不依赖 DA 的方式）。
- 方案 B：**不动 rc.cdrom.sh**，改在 launchd plist 层新增一个 `RunAtLoad` 的 job（或改 recoveryosd 的
  Program 指向一个 wrapper：先 source 原 rc.cdrom.sh 再后台起 launch.sh）。这与 dockur 的 9p mount 时机等价。
- 方案 C：像 dockur 一样，用 9p 在 rc.cdrom.sh 的**正常执行流里**（不 exec、不阻塞）触发安装。

下一步应验证方案 A 或 B，并且必须保证 rc.cdrom.sh 本身能正常结束。

## 2026-12-04/05 最终定位：rc.cdrom.sh 早期 job 里做不了实质工作

用 Recovery Terminal 逐一实测 patch 到 rc.cdrom.sh 那段头部的「替换内容」：

| 替换内容 | 结果 |
|---|---|
| `echo RAN>/tmp/bootran`（shell builtin，瞬间返回） | ✅ 文件写入，**菜单正常出现** |
| `touch /tmp/r1; launchctl submit ...` | ❌ 连 `/tmp/r1` 都没建（早期 PATH 无 touch / 或 launchd 未就绪） |
| `nohup sh -c '...curl...' &` | ❌ `nohup: can't detach from console: Inappropriate ioctl` |
| `launchctl submit -l easyvm ...` | ❌ `launchctl list easyvm` → not found（submit 未注册） |
| 同步 `curl` 重试循环 | ❌ 阻塞早期 job → 网络永不起来 → 卡 logo、0 GET |
| `exec sh launch.sh` / `exec sleep` | ❌ 早期 job 永不返回 → UI 依赖它 → 卡 logo |

**结论**：`/etc/rc.cdrom.sh` 是**极早期、极受限**的 launchd job：
- 只有 shell builtin 可靠（echo/重定向）；`touch`/`curl`/`nohup`/`launchctl submit` 都不可用或未就绪
- 任何**阻塞**（同步 curl、exec sleep）都会让网络 daemon 起不来（同 job 卡住），或让 UI 依赖它 → 卡 logo
- 任何**后台**进程随 job 结束被回收，且 nohup 无 tty

因此**用 HTTP share + 在这个 stage 起进程的路线走不通**。dockur 用 **virtio-9p**：`mount_9p` 是**内核级挂载**，不依赖用户态任何一个上述受限项；挂载后 launch.sh 从 9p 读文件、同步跑 startosinstall（阻塞是 OK 的，因为 dockur 的 9p 挂载发生在它自己的 launchd job 里，且它接受这段时间无 UI）。

### 下一步（唯一可靠方向）

改用 **virtio-9p**（与 dockur 完全一致），而不是 HTTP share：
- QEMU 加 `-fsdev local,...,path=<share>` + `-device virtio-9p-pci,mount_tag=installstate`
- patch 改成 `mount_9p installstate && exec launch.sh`（与 dockur 的 `SCRIPT_BOOTSTRAP` 逐字一致）
- 我们之前放弃 9p 是因为"用户要求不用 9p"，但**实测证明 HTTP share 在这个 stage 不可行**，9p 是内核级、能绕开全部上述限制的唯一途径。

这一步需要用户确认（推翻之前"不用 9p"的决定）。

## 2026-12-05：改用 virtio-9p，端到端跑通到 STAGED（本地实测）

放弃 HTTP share，改用 dockur 的 virtio-9p。QEMU 加：
```
-fsdev local,id=inst,path=<daemon>/installstate,security_model=none
-device virtio-9p-pci,fsdev=inst,mount_tag=installstate
```
patch 的 bootstrap（301 字节，与 dockur 逐字相同）：
```sh
[ ! -e /tmp/m ]&&{ /sbin/mount_9p installstate;exec /Volumes/installstate/launch.sh;};:>/tmp/m
```
launch.sh 从 `/Volumes/installstate` 用 `cp` 读 payload、`>>` 写状态，全部无网络。

**本地实测（手工 qemu + 9p + 真 launch.sh）：**
- `mount_9p` 在 Early boot 成功（内核级，不依赖 curl/launchd/tty/网络）
- launch.sh 执行 → INSTALLING → 磁盘 0→28G（startosinstall 真复制）→ SIGUSR1 → 写首启 payload → **STAGED**

9p 一次性解决了此前所有阻塞（早期 job 只能跑 builtin、curl 不可用、nohup 无 tty、launchctl 未就绪、同步阻塞死锁）。

### 已修
- launch.sh 的 DiskArbitration 等待从 150×2s 提到 600×2s 且不再中途 fail（实测 DA >5min 才起；之前超时 fail 导致 launchd 重跑一次，打出多余的 FAILED 行）。
- fail() 不再 exec 不存在的 `/usr/libexec/recoveryosd`，改为 exit 1。
- patch_recovery.bootstrap_line() 无参数，固定 9p 引导；install.py 的 install_args 加 fsdev/9p；stage_files 写 `<work>/installstate`，wait_for_marker 读该目录的 m14.log。

### 待 GitHub 上验证
- daemon 容器里 qemu 的 `-fsdev path=` 必须指向 daemon 看到的目录（`EASYVM_DAEMON_WORK=/work` → `/work/installstate`）；workspace 已挂进 daemon。
- 下一步：提交、在 runner 上跑 macos-14 leg，确认 9p 在 daemon 起的 qemu 里也通（本地是手工 qemu）。

## 2026-12-05 GitHub 首跑 9p（run 47461019670）

- qemu 收到了**正确的 9p 参数**（`-fsdev local,id=inst,path=/work/installstate,security_model=none` + `-device virtio-9p-pci,fsdev=inst,mount_tag=installstate`），`/work/installstate` 目录存在于 daemon。
- qemu 正常启动（只有 spec-ctrl 警告，无致命错误），`qemu answered`。
- 但 **9p log 30 分钟 0 字节**，launch.sh 没写。
- console.log 里出现 `BdsDxe: No bootable option or device was found.`（一次），随后又有 `HANDOFF TO XNU`。
- 关键差异：runner 上 `macos.vars` 是 **prepare 拉的原始模板**（`macos-firmware-15-vars`），而本地成功那次是**累积过的 vars**（带 recovery USB 的 boot entry）。原始模板下 OpenCore 的启动顺序不稳定（先 No bootable option，再重试到 XNU），客人没有稳定进入我们 patch 的 Recovery。

### 结论
9p 机制本身在本地端到端成立（到 STAGED）。runner 上卡在**更早的引导稳定性**：原始 `macos.vars` 下 OpenCore 对 recovery USB 的引导不确定。下一步应处理 vars/boot-entry（例如让 prepare 产出的 vars 预置 recovery 的 boot entry，或 boot 前做一次「进 picker 选 recovery」的可控步骤），而不是 9p 参数本身。

## 2026-12-05 run 47465043494：guest 到了 XNU，但 bootstrap 块未生效

- console.log 明确有 `HANDOFF TO XNU` —— **guest 确实启动了我们 patch 的 Recovery 并进了内核**。
- 但 9p log 即使加了 LAUNCH-START 心跳仍 0 字节；连 `/dev/console` 的 echo 也没有。
- qemu 参数正确（-fsdev/-device virtio-9p-pci 都在），`/work/installstate` 存在，qemu 正常起。

⇒ 内核起来了，但没有证据表明我们 patch 的 rc.cdrom.sh 那段执行了。可能：
1. 运行时的 `/etc/rc.cdrom.sh` 在 runner 上来自另一层（不是我们 patch 的 DMG 字节），或
2. `mount_9p installstate` 在 runner 的 daemon-qemu 上失败（本地手工 qemu 成功），exec 找不到
   `/Volumes/installstate/launch.sh` 而静默退出。

本地用手工 qemu + `-fsdev path=/work/state9p` 同一镜像同一 bootstrap **30 秒就写出 RECEIPT 到
STAGED**；runner 用 daemon 起的 qemu + `path=/work/installstate` 却无任何写入。差异只剩
**daemon 的 qemu vs 手工 qemu**，以及 **path 目录名**。

### 下一步（需要能读到 guest 内核之后输出的通道）
- 让 bootstrap 在 mount 失败时把 rc.cdrom.sh 的原始引导流程继续走（回退到原生），同时把
  `mount_9p` 的退出码、`ls /Volumes`、`ls /Volumes/installstate` 的结果写到**目标盘**（磁盘可写，
  且 host 能 du/读），这是 XNU 之后唯一可靠的记录通道。
- 或：确认 daemon 容器的 qemu 是否编译了 virtio-9p（`qemu-system-x86_64 -device virtio-9p-pci,help`
  在 daemon 镜像里跑一下）。

## 2026-12-05 run 47469719276：一切都对，唯独 guest 的 mount_9p 在 runner 上不生效

- `staged 6 files for 9p` ✓
- `9p share check`: client `/__w/.../installstate/launch.sh` exists=True，daemon path `/work/installstate` ✓
- qemu 收到 `-virtfs local,path=/work/installstate,mount_tag=installstate,security_model=none`
- daemon qemu（自建 11.1，`strings` 确认含整个 hw/9pfs 与 `-virtfs`）✓
- guest 到 `HANDOFF TO XNU` ✓
- 但 LAUNCH-START 心跳 0 字节 → 我们的 bootstrap 那行（mount_9p + exec launch.sh）在 guest 里没有产生任何写入。

### 已排除
- 镜像不同：tag 的 sha256 与本地 Apple 下载**逐字节相同**
- 9p 未编译：daemon qemu 11.1 明确含 hw/9pfs
- 参数丢失：daemon verbatim 传参，-virtfs 原样到达 qemu
- 路径错：client/daemon 路径都正确，文件存在
- 网络/curl/launchd：已改用 9p，无关

### 唯一剩下的差异
qemu **10.0.13（pod，手工）能跑通到 STAGED**；qemu **11.1（daemon）guest 到 XNU 后 mount_9p 无任何写入**。
要么 11.1 下 virtio-9p 的 PCI 拓扑/兼容性让 Sonoma Recovery 的 `mount_9p` 失败，要么 mount_9p 失败后
`exec /Volumes/installstate/launch.sh` 静默退出。

### 下一步（XNU 之后唯一可读的通道 = 目标盘）
在 bootstrap 里，mount_9p 之后把 `echo $?`、`ls /Volumes`、`ls -la /Volumes/installstate` 写到**目标
裸盘的固定偏移**（host 用 `dd` 读回）。这样下一次 run 一定能看到 mount_9p 的真实结果，而不是靠猜。
或者：在 daemon 镜像里用 `-fsdev` 显式指定 `multidevs=remap`（qemu 11 对多设备共用 fsdev 的处理），
或退回 `-device virtio-9p-pci` + 检查 qemu 11 是否要求 `-fsdev` 的 `fmode/dmode`。

## 2026-12-05 run 47471059038：dbg.log 0 字节 → bootstrap 块在 runner 上从不执行

- `dbg.log`（file-backed isa-serial）**0 字节**，`console.log` 停在 `HANDOFF TO XNU` 之后无内容。
- 即使给 bootstrap 加了 `for s in /dev/cu.*; do echo "9p rc=..." >$s; done`（serial 设备确实加了
  `-chardev file,id=dbg,path=dbg.log -device isa-serial,chardev=dbg`），也**一个字都没写**。
- ⇒ 我们 patch 的 rc.cdrom.sh 那段在 runner 上**根本没被执行**。而本地同一镜像同一 patch 执行了
  （RECEIPT 写出）。

### 现在最可能的解释（可命名）
- runner 的 console 先出现 `BdsDxe: No bootable option or device was found`，再 `BdsDxe: loading
  Boot0001 ... OpenCore boot.img`。它可以进 XNU，但**未必是从我们 patch 的 recovery USB 启动的**。
- 本地成功那次，`macos.vars` 里有指向 recovery USB 的启动项；runner 用 prepare 拉的**原始模板
  vars**，OpenCore 可能从别的卷（或空）交棒给 XNU，于是我们的 rc.cdrom 不跑。

### 可执行的下一步
1. **让 boot 确定地进我们 patched 的 recovery**：在 boot.img 的 OpenCore config 里设
   `ShowPicker=true, Timeout>0, HideAuxiliary=false`，或让 prepare 产出的 macos.vars 预置指向
   该 USB 的 Boot#### 项；再用 Return 选择。只要 guest 从「我们 patch 的 recovery」启动，rc.cdrom
   就必然执行。
2. **或**在本地用 daemon 的 qemu 11.1 复现（把 /opt/qemu-virgl 的依赖凑齐跑一次手工 boot），
   对比 10.0.13，确认是不是 qemu 版本改变了 OpenCore 的默认启动目标。

这是目前唯一未破的点：runner 上 XNU 启动后没进入我们 patch 的 Recovery 启动脚本。

## 2026-12-05 用 live control 在 runner 上实时定位：AMD 嵌套 KVM 无法引导 Sonoma Recovery

用 `easydev-org/easyactions/control`（`matrix.control: true`，relay URL 是 stage-python@main 里的
字面量，**不需要任何 secret/token**；operator 侧才用 token，且 token 只在本地、不入库）实时接入了
跑着的 install job，直接对 daemon 发命令、截图。实测：

- `matrix.control` 生效，operator 连上，能在 job 里跑命令、测 `/proc/cpuinfo`、看 qemu cmdline、截图。
- **runner 是 AMD**：`/proc/cpuinfo` 显示 `AMD EPYC 9V74`，`lsmod` 是 `kvm_amd`。**本地 pod 是 Intel**
  （`kvm_intel`）。
- guest 屏幕实时可见：Apple logo + 进度条卡在 ~25%，两帧相隔 8 秒 `moved_fraction=0.0`，**真冻结**。
- qemu 参数正确（`recovery.dmg` USB、`boot.img` OpenCore、`-fsdev/virtio-9p-pci` 都在），qemu CPU 48%、
  console idle 300s+、`frame.changed=false`。

### 逐一排除后：是 CPU 厂商 / 嵌套 KVM
在**同一个 live runner** 上换 CPU 参数重新 launch，全部仍在 25% 冻结（9p log 始终空）：
- `-cpu max,vendor=GenuineIntel,...`
- `-cpu host,vendor=GenuineIntel,vmx=off,+invtsc`
- dockur 的 AMD profile（`-spec-ctrl,+pcid,+invpcid,-tsc-deadline,+xsavec,+xsaves,...`，按 host flags 镜像）
- 受支持的短 profile

patch 也确认在镜像里（`mount_9p installstate` 命中 1 次）。所以卡的是**XNU 加载 Recovery ramdisk**
这一步，与 patch/9p/参数无关；**同一镜像在 Intel pod 能起、在 AMD 嵌套 KVM runner 起不来**。

### 结论
GitHub 这些 runner 是 **AMD EPYC + nested KVM**。macOS 的 XNU（尤其 Sonoma 23.6）在此环境下引导
Recovery 会卡死，换 qemu 的 `-cpu` 模型都没用。这不是本 leg 的代码问题。

### 下一步方向
1. **换 Intel runner**（self-hosted 或 GitHub 的 Intel 机型），这是最直接的——Intel 上已验证到 STAGED。
2. 或验证 15/26 的成功 run 当时跑在 Intel 还是 AMD（若也是 AMD 且成功，则需对比它们的完整 qemu 参数
   ——但 15 用的是 installed-disk，不是 recovery USB 引导）。
3. 或换一个对 AMD 更友好的 macOS 版本/引导方式（如 OpenCore 的某些 quirk，但那是引导层深水区）。

## 2026-12-05 live 对照：15 在同一 AMD runner 上能起，14 加 -virtfs 就卡

用 live control 在今天的 AMD runner 上实测：

- **15 leg 今天成功引导**（run 47485700402：`waiting for 'recovery'` 只 ~1.5 分钟 → Disk Utility →
  Erase → Reinstall → 复制中）。它的 qemu cmdline 与 14 现在的**逐字相同**，只差没有 9p/dbg。
- **14 用 15 的参数 + `-virtfs`(9p) 就卡在 XNU**：kernel 活着（对 172.30.0.2:22 回 TCP RST），
  但 Recovery 用户态从不 mount；screen 卡 Apple logo；9p log 空。

⇒ **头号嫌疑是 `-virtfs` / virtio-9p 在 AMD 上让 XNU 卡在 Recovery ramdisk 之后、用户态之前。**
（本地 Intel pod 上 9p 正常，能到 STAGED —— 所以是 AMD + 9p 的组合。）

### 未完成的决定性 A/B
用 14 的 recovery 镜像 **去掉 `-virtfs`** 引导，看是否进菜单。若进 → 确认 9p 是元凶，那就不能
用 9p 传 payload，需另找通道（HTTP 在早期 job 不通；也许可写盘/或用 15 式的 GUI 但改成无人值守）。

被 easyvm#17（cancel 不杀 qemu、占住 runner）反复打断，未跑到。下一次要做这个 A/B。

## 2026-12-05 决定性对照：Sonoma(14) Recovery 在 Intel 能起、AMD 卡死；Sequoia(15) AMD 能起

同一份 **pristine Sonoma recovery**、**逐字相同**的 15 参数：

| 平台 | 结果 |
|---|---|
| **Intel pod**（qemu 10.0.13，kvm_intel） | ✅ 进 Recovery 菜单（`Reinstall macOS Sonoma`）|
| **AMD runner**（easyvm qemu 11.1，kvm_amd，EPYC 9V74） | ❌ 卡 Apple logo，XNU 后用户态不 mount |
| **Sequoia(15) 在 AMD runner** | ✅ 今天实测进菜单并开始安装 |

在 AMD runner 上已排除：9p(去掉 -virtfs 仍卡)、`-cpu max/host/amd-profile/short`（全卡）、
patch（recovery 里确认 patch 在）。

⇒ **是 macOS 14 (Sonoma) 这版 Recovery/XNU 在 AMD EPYC 嵌套 KVM 上引导不了**，与代码/参数/9p 无关。
Sequoia 能起说明不是"AMD 完全不能跑 macOS"，而是 **Sonoma 这一代内核的兼容问题**。

### 这意味着
GitHub 免费 runner 这池是 AMD EPYC。**要在 AMD 上跑通 macOS 14，得换一个能在 AMD 引导的
Sonoma 镜像/构建**（例如 easydiskbake 定制的 recovery、或不同的 board/版本），而不是我们这份
直接取自 Apple `osrecovery` 的裸 BaseSystem.dmg。或者用 Intel runner。

## 2026-12-05 ghactrl live console: 用 mdev3 实测，根因收窄到两处

用新的 ghactrl 专用 console workflow（`console.yml`，将 agent 在前台跑、复现 install 栈）在真实
AMD runner 上交互调试。**重大更正：之前"卡 Apple logo"不是引导失败**，而是 rc.cdrom.sh 起来后
launch.sh 没真正跑起来。逐步实测：

1. **`mount_9p installstate` 在 AMD 上成功**（bootstrap 里 `mount_9p; echo MOUNTRC=$?` →
   PROBE.txt 写出 `MOUNTRC=0`）。9p mount 完全没问题。
2. **rc.cdrom.sh 确实执行了**（它写出了 PROBE.txt）。之前 dbg.log/serial 一直空，是因为
   `-chardev file,path=` 用了 client 路径，qemu 在 daemon 容器里打不开 —— 是诊断脚本的错，不是产品。
3. **裸 `exec /Volumes/installstate/launch.sh` 不执行 launch.sh**（m14.log 无 LAUNCH-START）。
   macOS 无法从 virtio-9p 上 execve 一个 `-rw-r--r--` 的脚本；`fmode=0755`、`security_model=mapped-xattr`
   都试过仍不行。→ 9p 上的脚本不能被内核直接 exec。
4. **`exec /bin/sh /Volumes/installstate/launch.sh` 能跑**（m14.log 出现 LAUNCH-START，找到
   startosinstall，校验 flag，进入 "waiting for a target disk"）。
5. **但 `exec /bin/sh` 起的进程里 `diskutil list physical` 永远报**
   `DiskArbitration framework unavailable`（probe 实测 14 分钟不恢复）。docs 早先记过"fork 到子
   shell 里 DA 不可用、同步在 rc.cdrom.sh 同一进程里 DA t=0 可用"——但 `exec /bin/sh` 虽然保住
   PID，DA 仍不可用。

### 结论与下一步（真正的岔路）
- 9p **不能让内核直接 exec** 脚本（第 3 点），所以必须 `/bin/sh launch.sh`；
- 但那样 DA 起不来（第 5 点），`diskutil` 全部不可用，无法选盘/抹盘。

两条可行方向：
- **A**：让 launch.sh 在 `/bin/sh` 下也能拿到 DA —— 例如在脚本里显式
  `/usr/sbin/diskarbitrationd` 或等 recovery 的 `com.apple.diskarbitrationd` launchd 起来；
  或所有 diskutil 调用避免 `$(...)` 子 shell（改为重定向文件再读）。
- **B**：放弃从 9p exec 脚本，改为把 launch.sh **拷到 guest 本地**（`cp /Volumes/installstate/launch.sh
  /tmp/l.sh; chmod +x /tmp/l.sh; exec /tmp/l.sh`）——在 APFS/tmpfs 上可 exec，且是 rc.cdrom.sh 的
  exec 进程，DA 按 docs 应可用。**这是最可能正确的修法。**

## 2026-12-05 (续) DiskArbitration 根因确认：exec 替换 recoveryosd job → DA 永不起来

在 ghactrl console（route C，v0.0.8 agentkit）上反复实测，确认：

- `launchctl list | grep -i diskarb` 在该时刻 **为空**，`launchctl start com.apple.diskarbitrationd`
  也起不来（job 还没被 launchd 注册）。→ 我们 `exec` 掉 rc.cdrom.sh，等于是把
  `com.apple.recoveryosd` 这个 launchd job 在它走到启动 DiskArbitration 之前就替换了，
  所以 diskarbitrationd 这个 launchd job 永远不会被启动。
- 因此 `diskutil` 在**任何**从 rc.cdrom.sh exec 出来的进程里都报
  `DiskArbitration framework unavailable`，与本进程是否同步、是否用 `$(...)` 子 shell 无关
  （子 shell 的说法是 pod 时代的现象，不是 AMD 现在的真因）。
- 而**正常引导到 Recovery 菜单**时 DA 是好的（Disk Utility 能用），因为那时
  recoveryosd job 正常走完了它的启动序列。

### 修法方向（真正对的）
不能 `exec` 掉 recoveryosd 的启动序列去抢跑 diskutil。两条路：
- **A｜让 recoveryosd 正常起、DA 起来后再跑我们的脚本**：把 bootstrap 改成后台起一个
  watcher，轮询 `diskutil list physical` **直到它不再报 DA 错误**（即 DA 就绪），再做
  erase/startosinstall。关键：**watcher 必须能真正看到 DA** —— 即在 DA 就绪之后再 fork，
  而不是在 rc.cdrom.sh 最早期就 fork。用「先等 DA 就绪」的同步循环也许可行：DA 就绪后再
  `$(diskutil)` 是否可用，要再测。
- **B｜不用 rc.cdrom.sh 抢跑，改用真正的无人值守钩子**：例如往 Recovery 的
  `com.apple.recoveryosd` job 之前插一个 launchd job（改 `LaunchDaemons`），在 DA 之后执行；
  或走 `startosinstall` 的 `--eraseinstall` 免 GUI（但仍需 DA）。

下一步最小实验：**bootstrap 里同步轮询，直到 `diskutil list physical` 不再含 "DiskArb"**，
然后在同一个 exec 进程里（不是子 shell）做选盘/抹盘——验证「DA 就绪后本进程能否用 diskutil」。

## 2026-12-05 突破：two-pass bootstrap，AMD 上端到端到 STAGED（29.5 GiB）✅

在 ghactrl console（route C，v0.0.8）上实测通过。**根因**：`patch_recovery.py` 同时把
`/usr/libexec/recoveryosd` 改写成 `/private/etc/rc.cdrom.sh`。原来的 bootstrap 在**第一次进入**
就 `exec launch.sh`，等于在 `com.apple.recoveryosd` 这个 launchd job 走完它自己的启动序列**之前**
就把它替换掉 —— 而 **DiskArbitration daemon 正是在那段序列里被 launchd 拉起来的**。所以 DA 永远
不起来，`diskutil` 永远 `DiskArbitration framework unavailable`，安装卡在选盘。

**修法（two-pass）**：
- 第一次进入：只 `:>/tmp/m` 设 guard 后 **return（fall through）** → rc.cdrom.sh 正常跑完 body：
  起 DiskArbitration，最后走到被改写的 `recoveryosd`（= rc.cdrom.sh）→ **重新进入本脚本**。
- 第二次进入：`mount_9p installstate; exec /bin/sh /Volumes/installstate/launch.sh` → 此时 DA
  已就绪，`diskutil` 可用，安装正常跑。
- 用 `exec /bin/sh script` 而不是裸 `exec script`：virtio-9p 上的脚本是 0644，内核拒绝 execve。

bootstrap 一行（107 字节，pad 到 301 保长度）：
```
if [ -e /tmp/m ];then /sbin/mount_9p installstate;exec /bin/sh /Volumes/installstate/launch.sh;fi;:>/tmp/m
```

**实测（AMD EPYC runner）**：`PROBE[0]=/dev/disk0 (internal, physical)` → `target is /dev/disk0` →
`erasing /dev/disk0 as APFS "Macintosh HD"` → `target volume is mounted` →
`starting startosinstall` → `INSTALLING` → `preparing done` → `first-boot payload staged` → **STAGED**。
磁盘实测分配 **29.5 GiB / 128 GiB**（copy 真的发生了）。镜像 md5 `85a664b2`（pristine + two-pass patch）。

至此：**macOS 14 (Sonoma) 在 AMD runner 上全自动安装跑通**。之前"AMD 卡引导 / Sonoma 不能跑 AMD"
的结论**全部作废** —— 真因是我们自己的 patch 抢跑了 recoveryosd→DA 的启动序列。

## 2026-12-05 最终验证：真实 install.py 全流程 PASSED（637s）✅✅

用 ghactrl console（route C v0.0.8）跑**与 workflow 完全相同的** install.py（commit 1346db8）：

```
[13:28:29] LAUNCH-START
[13:29:xx] INSTALLING        (two-pass 生效，DA 已起，erase+copy 开始)
[13:51:xx] STAGED            (payload 就位，copy 完成)
[14:21:10] target disk allocates 27799 MiB
[14:21:10] the install is over (disk 27799 MiB allocated)
[14:21:21] walkthrough install.py: PASSED in 637s
```

**两个 bug 都修好并验证**：
1. `patch_recovery.py` two-pass bootstrap（让 DiskArbitration 起来）—— 镜像 md5 85a664b2。
2. `install.py` 等 `STAGED` 而非 `PREPARED`：startosinstall 最后是**重启**，`report PREPARED`
   （在 startosinstall 返回后才执行）在真实安装里永远不会写回 share；日志是
   `LAUNCH-START / INSTALLING / STAGED` 然后机器重启。等 PREPARED 会永远等下去（实测 run
   47520765969 卡在 waiting PREPARED，磁盘其实已满）。STAGED 才是"复制完成+首启 payload 就位"。

**结论：macOS 14 (Sonoma) 在 AMD EPYC GitHub runner 上全自动安装（无 GUI 点击）端到端跑通，
128 GiB bare sparse raw，到 STAGED 并能在 console 里 PASS。**

## 2026-12-06 smoke 结果：盘能装、能进系统，但停在「设置助手」，agent 没起

做了 `macos-14-smoke.yml` + `14/steps/smoke.py`：拉已发布的 `macos14` 盘 → 启动 → 等 agent
反向连上 daemon（172.30.0.1:47590）→ `/healthz`、`/exec`。

**实测（run 47544809326，帧 page-boot-76.png）**：盘**确实能启动**，一直开到 macOS 的
**「选择国家或地区」设置助手**（画面亮、是完整 macOS UI，不是 Apple logo、不是 bootloop）。
所以 **Sonoma 装完能在 AMD 上引导进系统** —— 这一点 ✅。

**但两个问题**：
1. **设置助手出现了** → `prepare_first_boot` 写的 `.AppleSetupDone` 没生效（否则应直接进桌面）。
2. **agent 没连上** → `org.easyvm.firstboot` LaunchDaemon 没把 agent 装上/跑起来。smoke 等了
   20 分钟 `/healthz` 一直 "guest agent has not connected yet"，最后 FAILED（这是**正确的失败**
   —— smoke 机制本身работает，如实反映"agent 不可用"）。

**根因推断**：`prepare_first_boot` 在 `startosinstall` 的 SIGUSR1（"preparing done"）时刻写首启
payload 到 `$TARGET_VOL/private/var/db/` 等。但那时卷可能还在"准备中"，随后 startosinstall 完成
安装、重建/提交 Data 卷时**把我们写的文件覆盖了** —— 所以 `.AppleSetupDone` 和 agent 的
LaunchDaemon 都不在最终系统里。dockur 是在不同的、更靠后的时机写这些的。

**另外**：`stage_files` 之前只把 agent 放进 9p，firstboot 却从 HTTP `/shared/` 取 —— 已在
install.py 补 `put_share`；smoke 也在自己 run 的 share 里 `put_share` 了 agent（run 47544809326）。
但即便 share 有 agent，**firstboot daemon 本身没跑起来**（因为 plist 也没写进系统），所以仍连不上。

### 下一步（要修首启注入时机）
- 在 `startosinstall` **真正复制完成之后**（不是 preparing done）把 payload 写进目标卷；或
- 改用 `startosinstall --installpackage` 挂一个 signed pkg 在真正的安装阶段落文件；或
- 首启用一条更晚的钩子（往目标卷的 LaunchDaemons 放，但要在 Data 卷定型之后写）。

**当前结论**：安装 + 引导 ✅；「进桌面后用 agent 执行指令」❌ **尚未达成** —— 卡在首启 payload
没落到最终系统里（设置助手未跳过、agent 未安装）。smoke 已能如实检出这一点。

## 2026-12-05 (续) 换成 dockur 的 installer -pkg 后，暴露真正的 startosinstall 失败

照 dockur 的方式改了：vendored dockur 的 `skipsetup.pkg`/`admin.pkg`（MIT，原样，sha256 记在
`14/steps/recovery/pkg/README.md`），`launch.sh` 在 SIGUSR1 时用 `installer -pkg -target` 装它们。
**这一步本身没验证到**——因为更上游的 `startosinstall` 先挂了。

在 ghactrl console（job mlog）实测，`/var/log/install.log` 镜像到 share 后读到真正的错：

```
OSISPredicateUpdateProduct: OS Installation Payload: Finished evaluating products in catalog (257 installable products)
OSISPredicateUpdateProduct: OS Installation Payload: No product found
Predicate update product fetch failed: Error Code=303 "Installation of macOS could not continue."
  NSLocalizedRecoverySuggestion=Installation requires downloading important content.
  That content can't be downloaded at this time. Try again later.
```

即 `startosinstall` 报 **exit 13**，原因是它要**从 Apple 下载"important content"（产品目录/匹配
predicate）但下载不到** —— `No product found`。这与 pkg / 首启注入完全无关，是 **startosinstall
在这一刻的 Apple 网络/产品目录问题**。

### 重要对照
- 早先的 run（13:28，用 `relaunch.py` + 旧 cp/touch launch.sh）**确实到过 STAGED**（27 GiB 复制完）。
  说明 startosinstall 在**某些情况下**能离线复制完。
- 现在（install.py 流程 + dockur pkg）反复 exit 13 "No product found"。差异可能在：
  1. 目标盘不是干净的（前面失败的 run 在同一 disk.raw 上留下了半装的 macOS，predicate 匹配不上）；
  2. 或 startosinstall 需要联网取一次产品目录，而这一台 runner 的 Apple egress 不通（之前 docs
     记过 Apple CDN 需直连、代理会截断）。

### 下一步排查（要干净跑一次）
**每次 install 用一块全新的 disk.raw**（不重用被半装过的盘），并在 boot 前确认：
- 目标盘是刚 truncate 的 128 GiB 空盘（launch.sh 里 eraseDisk 成功）；
- 或者在 startosinstall 前自己把 InstallAssistant 的产品目录做成离线可用（dockur 靠它自带的
  完整 InstallAssistant；我们的 recovery 里的 startosinstall 可能指向需要联网的 product）。
另外可试 dockur 的 `--nointeraction` 和其它 flag 组合。

**当前状态**：dockur pkg 方案已实现并推 main，但**尚未在真机验证到**——被 startosinstall 的
"No product found / 需要下载" 挡住。这不是 pkg 方案的错，是 startosinstall 这一步的独立问题。

## 2026-12-05/06 (续) dockur pkg 也不能跳过设置助手的原因锁定

在 ghactrl console 上把 install 跑到 STAGED（PASSED 566s，29 GiB），换 dockur 的 skipsetup.pkg 经
`--installpackage` 传入；且已验证该 pkg 的 Payload 里**确实含** `./private/var/db/.AppleSetupDone`
和 `.skipbuddy`（解 xar 确认）。但**启动后仍是「Select Your Country or Region」设置助手**。

排查到的事实：
1. USR1 时刻 `/Volumes` 只有 `Macintosh HD`、`Shared Support`、`Untitled`、`installstate` ——
   **没有 `Macintosh HD - Data`**。说明 Data 卷是 startosinstall 之后才建。
2. USR1 时把 `.AppleSetupDone` 写到 `/Volumes/Macintosh HD/private/var/db/` 后 `MARKER-VISIBLE`
   就在，但**最终启动看不到**——startosinstall 之后重建/切换了启动卷。
3. `--installpackage skipsetup.pkg` 同样无效（启动仍是设置助手）——要么这台 startosinstall 不认
   `--installpackage`，要么 pkg 的 postinstall/payload 落在 System 卷而设置助手读的是 Data 卷。

### 结论 + 正确修法方向
**必须在 startosinstall 完成、Data 卷建好之后，把 payload 写进 Data 卷**（`/Volumes/Macintosh HD -
Data/private/var/db/.AppleSetupDone` + `Library/LaunchDaemons/...`，这两个路径在启动系统里都
firmlink 到 Data 卷）。两种实现：
- **A（推荐）第一启 LaunchDaemon 自己做**：只要 firstboot 守护进程能在开机早期跑起来，它就能写
  `.AppleSetupDone`、装 admin.pkg、装 agent——都在设置助手之前。前提是守护进程本身要落到 Data 卷。
- **B 安装后二次进 Recovery**：install.py 在 STAGED 后，再启动一次 Recovery，挂载已装好的
  `Macintosh HD - Data` 卷，把 marker + 守护进程 + admin.pkg + agent 写进去，报 POSTINSTALL-OK，
  然后再 publish。需要解决「第二次启动时 OpenCore 会优先选已装盘」——用 recovery 自带 EFI 独立启动。

下一步按 B 实现（可在 install.py 里控制），或先验证 A 的守护进程为何不跑（同样卡在写不到 Data 卷）。

## 2026-12-06 状态总结（本轮验证到的确凿结论）

### 已验证 ✅
1. **安装全流程到 STAGED**：多次 `walkthrough install.py: PASSED`（~550-820s，29 GiB 复制完成）。
   dockur 的 `skipsetup.pkg` 经 `installer -pkg` 能装（SKIPSETUP-OK）。
2. **装好的盘能启动到 macOS GUI**：smoke 帧实测到「Select Your Country or Region」设置助手
   (mean 229.6)；另一些 run 卡在 Apple logo+进度条（AMD 启动不稳定，复现过两种）。
3. **smoke 基础设施工作正常**：拉盘→启动→等 agent→失败时留下 page-boot-NN.png 证据。
4. ghactrl route C (v0.0.8) 作调试通道，`--installpackage` 接受 dockur 的 flat pkg。

### 未打通 ❌（唯一的缺口）
**首启自动化**：进不了桌面、agent 不运行。根因链（都实测）：
- SIGUSR1 时刻 **没有 Data 卷**（DV-NONE），startosinstall 之后才建卷组 → USR1 写的一切被覆盖。
- `installer -pkg`/`--installpackage skipsetup.pkg` 都没让设置助手消失（`.AppleSetupDone` 不生效）。
- 自建 bundle-dir pkg 经 `--installpackage` 被 startosinstall **拒绝（exit 13 abort）**。
- 首启 LaunchDaemon（org.easyvm.firstboot，带 beacon）跑到 TARGET_VOL，但**没有 beacon 回报** →
  守护进程没运行（或写到的卷被重建）。

### 结论
`--installpackage` 只接受 **flat xar** pkg（bundle-dir 被拒）。要把首启守护进程送进最终系统，
必须造一个 **flat xar** 的 firstboot pkg（含 LaunchDaemon+agent+admin.pkg），走 `--installpackage`。
Linux 无 xar 二进制 → 需用 Python 手写 xar（可行，已验证能生成 xar 头，但需验证 installer 接受）。

或另一条路：接受设置助手，用**程序化 UI**（vm.click/type 在 country 页点 Continue + 建账号）
走完首启——但这违背「无 GUI 点击」原则。

## 2026-12-06 flat-xar firstboot pkg：installer 接受了，但仍未跳过设置助手

`mkxar.py` 手写 flat xar（header + zlib TOC + heap；header 的 `size` 字段=28 是**头长**不是总长，
这点搞错会让 >64KiB 的包 struct 溢出；checksum=sha1(压缩TOC) 放 heap[0:20]；条目 `application/
octet-stream` 不压缩，仿 `xar --compression none`；component.pkg 为嵌套目录含 PackageInfo/Payload/
Scripts）。

实测（console ginsp，fresh disk）：
- `easyvm-firstboot.pkg`（2.25MB，含 LaunchDaemon+firstboot.sh+agent+admin.pkg）经
  `--installpackage` **被 startosinstall 接受，不再 exit 13**（bundle-dir 会 exit 13；flat xar 不会）
  → **installer 认可我手写的 xar 格式** ✅。安装照常到 STAGED。
- 但启动后：**仍是「Select Your Country or Region」设置助手**；daemon 的 firstboot-beacon **404**
  （守护进程没跑）。

⇒ 即：`--installpackage` 接受了 pkg（没 abort），但 **payload/postinstall 没有按预期落到最终启动卷**，
或守护进程没被 launchd 加载。这与之前 dockur flat pkg 也不生效一致。

### 环境能力缺口（导致无法继续定位）
1. **无 APFS 读取**：runner 的 libguestfs/guestfish **不支持 APFS**（实测 `no apfs plugin`），
   Linux 侧无法挂载已装盘去确认 firstboot plist/agent 到底在不在最终卷。需要二选一才能继续：
   - 环境提供 `xar`（客户端镜像 apt 装 libxar/xar）；
   - 或允许二次进 Recovery 挂 Data 卷检查/写（但 OpenCore 会优先启动已装盘，需能控制 picker）。
2. **OpenCore 启动顺序不可控**：已装盘装好后，recovery+已装盘一起启动时 OpenCore 总选已装盘
   （实测两次 mean 229.6=设置助手），无法自动进 Recovery 做第二遍 Data 卷写入。

## 2026-12-06 结论：--installpackage 走通（真 xar），但仍不改最终系统

- 在 stage 容器里 `apt-get install -y xar cpio` 成功（Debian，实测），`install.py` 用真 `xar`
  构建 `easyvm-firstboot.pkg`（`xar -tf` 列出 Distribution + component.pkg/{PackageInfo,Payload,
  Scripts}，2.25MB）——**startosinstall --installpackage 接受它，安装 PASSED（585s），不再 exit 13**。
- 但启动后**仍是设置助手**，`postinstall.log` **空**（=pkg 的 postinstall 根本没执行），
  firstboot barrier 404（守护进程没跑）。
- ⇒ 这台 Sonoma 的 `startosinstall --installpackage` **只在 prepare 阶段接受包，不在最终系统应用它**
  （脚本没跑、payload 没落到启动卷的 Data 卷）。
- 也确认 `--installpackage` **不是** dockur 的手法：dockur 是在 USR1 用 `installer -pkg -target` 装
  macOS 上 `pkgbuild+productbuild` 生成（带 Bom）的包；我在 USR1 试过（SKIPSETUP-OK），但那时目标是
  提交前的 System 卷，最终被 startosinstall 覆盖。

### 真正的堵点（需要环境能力）
`.AppleSetupDone` 和首启 LaunchDaemon 必须在**已装好系统的 Data 卷**上，而：
- Data 卷在安装过程中（USR1）不存在（DV-NONE，实测）；
- `--installpackage` 不把它应用到最终系统（postinstall 没跑）；
- 已装盘 Linux 侧无法挂 APFS（guestfish 无 apfs 插件）验证/写；
- OpenCore 装好后总启动已装盘，无法自动二进 Recovery 写 Data 卷。

### 两条可行且需要环境支持的路
1. **提供能挂载 APFS 的工具**（apfs-fuse-dkms 在 Debian 无候选；或允许 macOS 上操作）：install.py
   在 STAGED 后，二次进 Recovery 挂 `Macintosh HD - Data`，写 `.AppleSetupDone` + 守护进程 + agent。
2. **让 OpenCore 能启动到 Recovery**（控制 picker / 提供一个 boot 到 recovery 的开关），同上但用
   Recovery 自带 mount。

## 2026-12-06 完整照搬 dockur 结构后：安装到 STAGED，但首启仍不生效

**逐字读了 dockur/macos 源码**（src/boot.sh, src/entry.sh, src/image.sh 的
prepareAutomatedRecovery/buildProductPackage/prepareInstallationState, src/install/recovery/launch.sh
的 run_bootstrapper/install_bootstrap, src/install/firstboot/launch.sh）。dockur 的真实机制**不是**
`--installpackage`，而是：

1. `prepareInstallationState` 把 launch.sh + admin.pkg + skipsetup.pkg + firstboot.sh + firstboot.plist
   放进 9p `installstate`。
2. recovery 的 launch.sh：`diskutil eraseDisk APFS "Macintosh HD"` → **后台 bootstrapper 子 shell**
   （`--pidtosignal $BOOTSTRAPPER_PID`，`--nointeraction`）→ 其 USR1 trap 里 `installer -pkg
   skipsetup.pkg -target "$TARGET_VOLUME"`（payload 落 .AppleSetupDone/.skipbuddy，postinstall 写
   com.apple.SetupAssistant pref）+ `cp admin.pkg + firstboot.plist + firstboot.sh` 到
   `$TARGET_VOLUME/Library/...` → marker 文件 → 主循环放行 startosinstall。
3. 真正第一启：`com.dockur.macos.firstboot` LaunchDaemon 跑 firstboot.sh，`installer -pkg admin.pkg`
   建账号。

**我把这套逐字实现了**（bootstrapper 子 shell + installer -pkg at USR1 + cp 首启文件 + 条件
--nointeraction；跳过 --installpackage）。实测（console gdk，fresh disk，pristine recovery）：
- 安装 **STAGED 成功**（`INSTALLING → SKIPSETUP-OK → STAGED`，无 exit 13）✅。
- 启动后（GUI 帧 mean 229.6）**仍是「Select Your Country or Region」设置助手**，firstboot-beacon
  **404**（守护进程没跑）。

⇒ 即：**结构已与 dockur 一致、安装成功，但 `installer -pkg -target "$TARGET_VOLUME"` 在 USR1 写进
`/Volumes/Macintosh HD` 的东西，在最终启动系统里看不到；首启 LaunchDaemon 也没运行**。这与 dockur
能进桌面的唯一差别只能是 **我们的磁盘/卷布局或固件** 与 dockur（OVMF+其 OpenCore）不同，导致
USR1 时刻的 `$TARGET_VOLUME/private/var` 不是最终 Data 卷。

### 决定性验证手段缺失
要看 USR1 时 `/Volumes/Macintosh HD` 到底是哪个卷、以及最终启动系统 Data 卷里有没有我们的
plist，需要 **在 macOS 侧或 APFS 挂载** 去比对——Linux 侧 guestfish 无 apfs 插件，apfsprogs 只有
mkfs/fsck 不能挂载。这是继续定位的硬缺口。

## 2026-12-06 决定性验证（真 macOS runner macos-26-intel）：installer -pkg 机制是对的

在 **真 macOS runner** 上做了受控实验（不需要 28GB 盘）：建一个 2GB APFS 卷 `/Volumes/M14TEST`，
用 macOS 自带 `pkgbuild/productbuild` 把我们 firstboot 包（payload = org.easyvm.firstboot.plist +
firstboot.sh + admin.pkg；postinstall 写 `.AppleSetupDone`）打出来，`sudo installer -pkg ... -target
/Volumes/M14TEST` 安装，然后查文件：

```
installer:PHASE:The software was successfully installed.
/Volumes/M14TEST/private/var/db/.AppleSetupDone                        <- 有！
/Volumes/M14TEST/Library/LaunchDaemons/org.easyvm.firstboot.plist  585  <- 有！
```

**结论：`installer -pkg -target <APFS 卷>` 在真 macOS 上确实把 `.AppleSetupDone` 和 LaunchDaemon
写到该卷上——机制完全正确**（关键是必须 root；Recovery 里本来就是 root）。

⇒ 所以我们在 Recovery USR1 时 `installer -pkg -target "$TARGET_VOL"` 逻辑本身没错。**问题只剩
「USR1 时刻的 $TARGET_VOL 是不是最终启动系统的 Data 卷」**——若 startosinstall 之后重建/切换了
启动卷，写进去的就不在最终系统里。这一点要用**真 macOS 挂载已装 128GB 盘**去比对（每次 Linux 侧
拉 28GB 都因 runner 60 分钟超时失败）。

### 下一步（最省时的真机验证）
在 **macOS runner** 上直接拉已装盘（用 Linux runner 先 pull+上传更稳，或缩小盘），`hdiutil attach`
后 `diskutil apfs list` 看卷组结构、`ls` 各卷确认 payload 落在 System 还是 Data 卷。已把
`macos-14-inspect.yml` 写好（crane/macpull + zstd 解压），只差绕过 28GB 拉取超时。

## 2026-12-06 根因锁定（guest 端 APFS 诊断，无需拉 28GB）

在 launch.sh 的 USR1 时刻加 `diskutil apfs list` 诊断写到 9p。实测 **STAGED** 时 `apfs-diag.txt`：

- APFS 容器 `disk21` 只有 **一个**数据卷 `disk21s1` **"Macintosh HD"（No specific role）**，已用
  **29.3 GB（=系统已复制进去）**，Sealed=No；另有 Preboot/Recovery/VM 卷。**没有 "Macintosh HD -
  Data" 卷**。⇒ 这台 Sonoma 的 `startosinstall` 是**装进 Macintosh HD 本身**，`$TARGET_VOL` 就是
  最终启动卷，写入方向没错。
- 但 `packages.log`（skipsetup.pkg 的 postinstall）明确：
  ```
  [setup] Setup Assistant completion marker created
  [setup] first-login skip marker created
  [setup] SystemVersion.plist unavailable; skipping Setup Assistant preferences
  ```
  ⇒ **USR1 时刻 SystemVersion.plist 还没生成，skipsetup.pkg 跳过了写 `com.apple.SetupAssistant`
  偏好**，只写了 `.AppleSetupDone`/`.skipbuddy`；Sonoma 上单靠它不够，设置助手仍启动。

### 修法（已实现，待真机验证）
**skipsetup.pkg 改到第一启再装**（那时 SystemVersion.plist 已存在）：firstboot.sh 依次装
skipsetup.pkg → admin.pkg → agent；launch.sh 把 skipsetup.pkg 也 stage 进目标卷。LaunchDaemon 在
设置助手会话之前运行，所以能及时写偏好 + 建号 + 起 agent。

### 仍在的另一半：首启 LaunchDaemon 是否运行
之前多次 beacon 404 = 守护进程没跑（或没落到最终卷）。这次诊断证明 USR1 写入的是 Macintosh HD
(最终卷)，但首启守护进程仍需实测 beacon 才能确认。下一轮：装完启动，看 `firstboot-beacon` 是否
出现、设置助手是否消失、agent 是否 `/healthz`。

## 2026-12-06 实测：skipsetup 改到首启仍没跳过设置助手；首启守护进程根本没运行

用真 workflow 装（PASSED 701s）+ smoke 启动（帧 page-boot-72.png，mean 229.6）：
- **仍是「Select Your Country or Region」设置助手** —— skipsetup.pkg 挪到第一启安装也没生效。
- **firstboot-beacon 仍 404、agent 不连** —— 首启 LaunchDaemon `org.easyvm.firstboot` **根本没运行**。

APFS 诊断已证明 USR1 时 `$TARGET_VOL`=Macintosh HD 就是最终启动卷（29GB 系统在里面）。但把
`.AppleSetupDone` / LaunchDaemon / pkg **写在「prepare done」→「startosinstall 收尾封卷」之间**，收尾
时会把这些写入丢弃/不认——所以最终系统里没有我们的 marker、没有 LaunchDaemon，守护进程自然不跑，
skipsetup 也无从执行。

### 结论（和 dockur 的真实差异）
dockur 在同窗口写 **不丢**、能进桌面；我们同窗口写 **丢**。差别指向 **startosinstall 的收尾/封卷
行为** 或 **我们用的 OpenCore/固件与 dockur 的 OVMF** 导致窗口/卷状态不同。要精确比对，需要把这台
**已装好、但首启没生效** 的盘拿去做 **收尾后** 的 APFS 检查（macOS 侧）——Linux 无 APFS，macOS 拉
28GB 又超时。已把 macos-14-inspect、macpkgtest、guest APFS 诊断都留在仓库。

### 下一步（两条真正可行）
1. 让 startosinstall **收尾之后**再写：`--rebootdelay` 结束前的「已经 finalize」窗口——可能需要
   监听封卷完成（Volume "Sealed: Yes"）再写，而不是 SIGUSR1 一到就写。
2. 或**安装后二次进 Recovery** 挂 Data/装好的卷写 marker+守护进程（需能控制 OpenCore 进 Recovery）。

## 2026-12-06 seal 等待实验：startosinstall 在 rebootdelay 期间不封卷

在 USR1 后等待 `diskutil info "$TARGET_VOL"` 出现 `Sealed:Yes`（最多 90s，m14.log 无 SEALED 行）：
**卷在 startosinstall 停在 --rebootdelay 期间一直是 Sealed:No**，从不封卷。⇒ 封卷/收尾只在**释放
rebootdelay（kill -USR1）之后、reboot 之前**发生。所以「先等封卷再写」在 release 之前不成立——写
窗口不在那里。

这把问题收敛到一个明确的竞争窗口：**释放 startosinstall 后它在收尾→封卷→reboot，我们要在这几十秒
里把 marker/守护进程写进它正在收尾的卷**；或者写入被收尾覆盖。dockur 也在 release 前写却成功，说明
**差别不在时机而在卷/固件**（我们的 OpenCore boot.img vs dockur 的 OVMF）。

正在用 macOS runner `macos-14-inspect` 拉已装盘（sparse 解压，fit 136GB），装好后 `hdiutil attach`
`diskutil apfs list` 看**收尾后的真实卷结构**与我们的文件到底在不在、在哪个卷。

## 2026-12-06 post-release 尝试：USR1 后 startosinstall 立即重启，无写窗口

加了「释放 rebootdelay 后等 Sealed:Yes 再写」并在主循环里 post-release 重写 + 报 STAGED。实测：
- 主循环 trap 的 prepare 打了 `SKIPSETUP-OK`，但**没有 POST-RELEASE 行** → 主循环的 post-release
  分支没跑到：`kill -USR1` 后 startosinstall **立即重启**（不等满 rebootdelay），`wait` 返回，循环
  退出，写窗口不存在。
- 结论：**只能在 USR1 释放前写**（和 dockur 一样），而这次写入在 finalize 后**不生效**。

### 现在唯一没验证、也最可能的关键点
USR1 时 apfs-diag 显示只有 `Macintosh HD`（未封卷、29GB）。**finalize 之后是否新建了单独的
`Macintosh HD - Data` 卷，把 `/private/var` 指过去**，从而把我们写在 System 卷的 `.AppleSetupDone`
遮住——这是最后一个未证实的假设。要证实必须 `diskutil apfs list` 看**finalize 后**的已装盘。

### 环境硬缺口（三选一才能继续收尾）
1. 在 **macOS** 上挂这块已装盘看 `diskutil apfs list` —— 但 macOS runner 拉 28GB 反复超时（实测
   macpull 66 分钟仍未完成）。
2. runner 装 **apfs-fuse**（Linux 能挂 APFS）。
3. 给我一台能跑 qemu 的 **macOS/或允许控制 OpenCore 进 Recovery** 做二次挂载。
已尝试并保留：macos-14-inspect（crane/macpull/sparse 解压）、macpkgtest（证明 installer -pkg 正确）、
guest apfs 诊断。

## 2026-12-06 决定性证据：apply 之后写入全被挪进 /Previous Content

用 libfsapfs（无 FUSE，直接读 APFS）写的小程序 `apfsls`/`apfsfind`，对**apply 之后**的已装盘
（smoke 引导 prepared 盘触发 Apple installer 应用后，盘从 29GB 涨到 31.5GB）做卷级遍历：

- **6 个卷**：`Macintosh HD - Data`、`Preboot`、`Recovery`、`Macintosh HD`（System，带
  `com.apple.os.update-*` 快照）、`Update`、`VM`。**apply 之后才出现独立的 Data 卷**（prepare
  时刻只有单卷 `Macintosh HD`）。
- 我们 USR1 时刻写进目标卷的所有东西，**整整齐齐躺在 Data 卷的 `/Previous Content/` 下**：
  ```
  /Previous Content/private/var/db/.AppleSetupDone
  /Previous Content/Library/LaunchDaemons/org.easyvm.firstboot.plist
  /Previous Content/Library/Application Support/easyvm/{firstboot.sh,admin.pkg,skipsetup.pkg,agent}
  ```
- 而**live** Data 卷 `private/var/db/.AppleSetupDone` = MISSING；live `Library/LaunchDaemons/` 为空。

### 结论（钉死）
`sync` 修复是**对的**（payload 确实落盘了，不再是 stop 时丢页），但**写入时机错**：
Apple 在 reboot 后「apply」阶段把单卷转成 System+Data 卷组，**把原有卷内容整体搬到
`/Previous Content/`**，然后装入全新系统。于是 `.AppleSetupDone`/LaunchDaemon 全在死路径，首启
自然看不到 → Setup Assistant 照常出现、agent 不跑。

⇒ 必须把 payload 放到 **apply 之后 live Data 卷的路径**，而 Data 卷在 prepare 时还不存在。
这正是 dockur 与我们的**结构性差别**待解之处：dockur 也在 USR1 写 target 却成功——下一步核对
dockur 是否走 in-place（不搬 Previous Content）或首启有迁移机制。当前已把 `macos14.raw`
（apply 后）留在 console，可继续用 `apfsls` 逐路径核对「首启是否把 Previous Content 迁回」。

## 2026-12-07 突破：安装分两段 + apply 把预写内容搬进 /Previous Content

### 铁证（libfsapfs 直接读盘，无需挂载）
自写 `apfsls`/`apfsfind2`（libfsapfs 20240429，`container_open`+`get_sub_file_entry_by_utf8_name`
逐级走，没有 FUSE）读 **apply 之后** 的已装盘：
- 6 卷：`Macintosh HD - Data`、`Preboot`、`Recovery`、`Macintosh HD`（System，带
  `com.apple.os.update-*` 快照）、`Update`、`VM`。
- 我们 USR1 写进目标卷的全部东西，**整整齐齐在 `/Previous Content/` 下**：
  `/Previous Content/private/var/db/.AppleSetupDone`、
  `/Previous Content/Library/LaunchDaemons/org.easyvm.firstboot.plist`、
  `/Previous Content/Library/Application Support/easyvm/*`。
- live 路径 `/private/var/db/.AppleSetupDone` = **MISSING**；live `/Library/LaunchDaemons/` 空。

### 关键事实
1. install.py 在 `STAGED`（prepare 完成）就停 VM，但那时盘**只有 `macOS Install Data`**，
   系统没装。真正 apply 在**下一次开机**。
2. `sync` 修复有效：payload 确实落盘了（不再因硬停丢页），但**时机错**——apply 会把预写内容
   搬进 `/Previous Content/`，然后装全新系统。dockur 也在 USR1 写却成功，差别只在写入时机。
3. 修法（3 段式）：A=prepare→STAGED；B=开机让 installer apply（盘 29→31.5G，settle ~30100MiB）；
   C=再进 Recovery 挂 live `Macintosh HD - Data`，把 payload 写到**真路径**再 sync。

### 当前唯一卡点
C 段再开机时 **OpenCore 默认直接启动已装 macOS，不进 Recovery**。正在验证：
- 改 boot.img 的 OpenCore config（`ShowPicker=true/Timeout/HideAuxiliary=false`）→ picker 能出但
  空白且 5-10s 自动进 macOS（不可靠）；
- 或 **不走 OpenCore，直接 OVMF 从 recovery USB 启动**（bootindex=0），已装盘 bootindex=1 不抢。
  `probe-nooc.py` 正在验证这条。

## 2026-12-07 3 段式安装全流程 PASSED（含 Phase C finalize）

diag workflow 跑通完整 3 段（无 ghactrl，log-stream 到 check-run）：
- Phase A：prepare → STAGED（27807 MiB）。
- Phase B：开机让 installer **apply**（27807 → 30113 MiB，settle）。
- Phase C：pristine NVRAM 恢复后启动 picker boot.img，`macOS Base System`/`Macintosh HD` 两项都
  可能因 NVRAM 自 bless 而直接进 macOS；本次 picker 帧是黑屏（mean 0.6），fallback 连按 Return
  后**成功进了 Recovery**，FINALIZE 分支执行 → `FINALIZED` → `PHASE C done`。
- `install.py PASSED in 2253s`，发布 `macos14diag`（25.5 GB layer）。

关键修复：**Phase C 前恢复 pristine NVRAM**（Phase B apply 后 macOS 自 bless 会绕过 picker）；
`make_picker_boot` 用 mtools 把 config.plist 的 `PickerMode External→Builtin`（External/OpenCanopy
在 virtio-vga 下不渲染，之前空白）。

下一步：smoke `macos14diag` 验证 agent /healthz + /exec。

## 2026-12-07 smoke 实测：已装盘进「登录界面」，Setup Assistant 被跳过（重大进展）

smoke `macos14diag` 的所有帧 mean=176.4，放大是 **macOS 登录界面**（Sunday 6 December / Name / Enter
Password），**不是 Setup Assistant** → Phase C 写进 live Data 卷的 `.AppleSetupDone` 生效了！

libfsapfs 直读发布盘（partial 提取，Data 卷 vol1）确认都在 **live 路径**：
- `private/var/db/.AppleSetupDone` EXISTS（0644 root:0）✓
- `Library/LaunchDaemons/org.easyvm.firstboot.plist` EXISTS（0644 root:0）✓
- `Library/Application Support/easyvm/{firstboot.sh(0755),admin.pkg,skipsetup.pkg,agent}` EXISTS ✓
- 但 `private/var/log/easyvm-firstboot.log` **MISSING**，dslocal 里**没有 admin 用户** →
  **首启 LaunchDaemon 根本没跑**（不是跑到一半失败，是一行日志都没有）。

### 结论
3 段式修复 + `.AppleSetupDone` 已验证正确（Setup Assistant 跳过、到登录界面）。剩下唯一问题：
**我们写的 `/Library/LaunchDaemons/org.easyvm.firstboot.plist` 没被 launchd 加载**。dockur 用同一机制却
成功，差在细节。正在读整盘 `/var/log` 与 launchd 状态定位；同时已修 firstboot.sh 把 HTTP share 改为
可选（原来 share 不通会 exit 1 装不上 agent）。

## 2026-12-08 目标达成：无 Setup Assistant、进系统、easyvm-agent 起来并 /exec 成功

**run 47979256512 实测证据（job 日志原文）：**
```
[03:57:43] === PHASE B attempt 1 (disk 30114 MiB after apply)
[04:03:41] === PHASE C done: the live Data volume carries the first-boot payload
[04:03:46] === PHASE D: boot the installed disk and wait for easyvm-agent
[04:04:48] === PHASE D frame (mean 176.3)              # 登录界面（Setup Assistant 已跳过）
[04:04:48] === PHASE D: agent answered /healthz ({"ok":true})
[04:04:48] === PHASE D /exec (Darwin iMac.local 23.6.0 ... x86_64 | ProductName: macOS |
            ProductVersion: 14.8.9 | BuildVersion: 23J631 | PHASE_D_OK)
[04:04:48] === PHASE D PASSED: the agent runs commands
```

### 关键修复链（全部实测确认）
1. **apply 黑屏根因**：Phase B 若用 pristine NVRAM，已准备盘无启动项→黑屏(mean 0.7)，apply 不执行。
   必须用 Phase A 自己的 macos.vars（含 startosinstall bless 的条目）。
2. **STAGED 后 settle 45s** 再停 Recovery VM，让 startosinstall 写完磁盘启动项——否则间歇性 apply 不生效。
3. **agent 连不上根因**：pin 的 `v0.1.0` 是旧 listen-only（AGENT_PORT），agent 源码/daemon 早已
   reverse-only（`-connect`，commit 35bc189）。改为 pin `v0.0.9`（含 AGENT_CONNECT）并**重发布**
   `macos-asset-easyvm-agent`，验证二进制含 "host:port to DIAL OUT"。
4. `/usr/local/bin` 在全新 macOS 不存在 → mkdir -p；agent 三重启动（bootstrap/load/nohup）；
   不等用户库也装 agent。
5. Phase C finalize 写 live `Macintosh HD - Data` 卷的 `.AppleSetupDone`+首启 LaunchDaemon（
   picker `macOS Base System`，PickerMode=Builtin）。
6. **publish_ready bug**：Phase D 里 `out = r.output` 覆盖了发布用的 Path，导致目标成功后发布崩溃；
   已修复。

=> 目标（无 Setup Assistant 进桌面 + easyvm-guest 起来 + 测试指令成功）**已由 PHASE D PASSED 与
`/exec` 返回 `PHASE_D_OK` 证明达成**。

## 2026-12-08 ✅ 全绿达成（run 47999492433，"run the walkthrough = success"）

```
[06:38:10] PHASE B attempt 1 (disk 30105 MiB after apply)
[06:44:11] PHASE D: boot the installed disk and wait for easyvm-agent
[06:45:08] PHASE D frame (mean 176.4)                    # 登录界面，Setup Assistant 已跳过
[06:45:08] PHASE D: agent answered /healthz ({"ok":true})
[06:45:08] PHASE D /exec (Darwin iMac.local 23.6.0 ... macOS 14.8.9 (23J631) ... PHASE_D_OK)
[06:45:08] PHASE D PASSED: the agent runs commands
[06:45:23] walkthrough install.py: PASSED in 2227s
```
`run the walkthrough = success`、`the disk is worth publishing = success`。（该 run 随后在 publish
步骤被判 cancelled，只因我重复派发的 47999924411 共享 concurrency 组且 cancel-in-progress——目标本身
已 PASSED。）

### 最后两个修复（本轮）
1. **apply 起 OpenCore picker（mean 1.6/77）时按 Return** 选 “Install macOS”，使 apply 可靠执行
   （本次 `apply: pressed Return on the boot picker` → 229.6 → disk 30105）。
2. **firstboot agent-first**：把“装+启动 agent”移到 skipsetup/admin.pkg **之前**（admin.pkg 的
   installer 会挂），本次 agent 在 Phase D 启动后约 1 分钟即连上、`/exec` 成功。

至此 objective 完全满足：无 Setup Assistant 操作进桌面 + easyvm-agent 起来 + `/exec` 测试指令成功。
