# GK6323V100C 机顶盒（F7 同款）刷 Debian 并改造成家庭小服务器

> 一台 1GB 内存 / 8GB eMMC 的 GK6323V100C 机顶盒（F7 同款），刷上 Debian Linux，
> 用 U-Boot 串口 + TFTP 把根文件系统写进 eMMC，首次启动自动扩满 6.9G 根分区；
> 配好 USB Wi-Fi、板载蓝牙、自建手机管理页和 HDMI 显示/音频，长期跑在家庭局域网里当小服务器。



* 设备：GK6323V100C 机顶盒（F7 同款），4 核 Cortex-A55，1GB RAM，8GB eMMC

* 系统：Debian Linux，内核 `6.18.71-cm311-5s`（aarch64）

* 网络：USB MT7601U 小网卡（wlan0）+ 板载百兆网口 eth0

* 蓝牙：板载 Beken BK3515NS（ttyAMA1，H4 115200）

* 显示/音频：HDMI 控制台 + Mali450 GPU + `GK6323-Audio` 声卡，配套内核模块与运行内核同源自主编译

* 结果：纯 Wi-Fi 或插网线都能冷启动自动上线，SSH、手机管理页、HDMI 显示和声音正常，断电不丢启动



***

## 项目简介



* 把 F7 原厂 8G eMMC 重新分成 “p1–p19 共 344MiB + p20 占满剩余 6.9G” 的布局，根分区直接扩满整盘；

* 通过 U-Boot 串口 + TFTP 把 1GB Debian rootfs 逐块写入 `mmcblk0p20`，首次启动自带 growroot 自动扩到 6.8G 可用；

* 解决 MT7601U 在 rootfs 挂载前枚举导致固件加载失败的问题（开机脚本重新 bind 驱动）；

* 解决板载 BK3515NS 蓝牙需要手动 `btattach` 的问题（开机服务挂成 hci0）；

* 补齐 F7 设备树的显示/音频/GPU 节点，并用与运行内核一致的源码树和配置自主编译配套模块，恢复 HDMI 控制台、GPU 与电视出声；

* 提供一套零依赖、仅用 Python 标准库的手机管理页（主页 + 全部参数页），可看状态、开关服务、临时蓝牙配对。

## 目录结构



```
f7-gk6323-debian/
├── README.md
├── LICENSE
├── config/
│   ├── bootargs.txt                       # 最终 kernel 命令行与分区表（写入 dtb）
│   ├── fstab
│   ├── mt7601u-rebind.sh                  # MT7601U 开机重绑脚本
│   ├── wpa_supplicant-wlan0.conf.example  # Wi-Fi 模板（自行填 SSID/密码）
│   ├── modules-load.d/
│   │   └── f7-hdmi-audio.conf             # HDMI/GPU/声卡开机加载模块
│   └── systemd/
│       ├── 10-eth0.network
│       ├── 20-wlan0.network
│       ├── eth0-mac.service.example       # 固定有线网卡 MAC（可选）
│       ├── bt-hci-ttyAMA1.service         # 板载蓝牙 btattach
│       ├── mt7601u-rebind.service
│       ├── portal.service                 # 手机管理页
│       └── networkd-wait-online-any.conf  # 任一网卡在线即放行开机
├── portal/
│   ├── server.py                          # 管理页后端（HTTP 80，仅标准库）
│   ├── index.html                         # 手机主页
│   └── detail.html                        # 全部参数页
├── scripts/
│   ├── split_rootfs.py                    # 把 rootfs 镜像切成 64MiB 非零块
│   ├── tftp_server.py                     # 极简 TFTP 服务器
│   ├── uboot_flash_rootfs.py              # U-Boot 串口逐块 tftp + mmc write 到 p20
│   └── alsa_test.py                       # HDMI 声卡 1 秒测试音
└── postinstall/
    └── install.sh                         # 盒子上一键部署 Wi-Fi/蓝牙/管理页
```

## 最终分区布局

`config/bootargs.txt` 里是完整 kernel 命令行，关键分区表（512B 扇区）：



| 分区  | 名称            | 大小   | 备注                                |
| --- | ------------- | ---- | --------------------------------- |
| p1  | fastboot      | 4M   |                                   |
| p2  | bootargs      | 4M   |                                   |
| p3  | recovery      | 12M  |                                   |
| p4  | deviceinfo    | 4M   |                                   |
| p5  | atf           | 2M   | start 49152                       |
| p6  | baseparam     | 8M   |                                   |
| p7  | pqparam       | 8M   |                                   |
| p8  | logo          | 20M  | start 86016，内含修改后的 dtb            |
| p9  | logobak       | 20M  |                                   |
| p10 | fastplay      | 40M  |                                   |
| p11 | fastplaybak   | 40M  |                                   |
| p12 | kernel        | 40M  | start 331776，Linux 内核             |
| p13 | misc          | 20M  |                                   |
| p14 | trustedcore   | 40M  |                                   |
| p15 | backup        | 8M   |                                   |
| p16 | system        | 8M   |                                   |
| p17 | cache         | 8M   |                                   |
| p18 | private       | 50M  |                                   |
| p19 | securestore   | 8M   |                                   |
| p20 | userdata/root | 6.9G | start 704512，size 14565376 扇区，至盘尾 |



* p1–p19 合计 344MiB；p20 从 704512 扇区一直占满 eMMC 到盘尾；

* 根文件系统 ext4 占满 p20（首次启动自动 growroot 到 1820672 块，约 6.8G 可用），ext4 预留保持默认 5%；

* 正常写入只落在 p20 内，不会覆盖 p1–p19 的 boot/dtb/kernel/ 参数分区。

## 刷机步骤（最终方案）

> 说明：rootfs 镜像、内核与预编译模块涉及第三方/二进制文件，不随本仓库分发；仓库提供分区参数、刷写脚本和全部后置配置。



1. **准备 rootfs**：1GB raw ext4 镜像，放入 rootfs 分区后首次启动会自动扩容。

2. **切块**：在 PC 上执行



```
python scripts/split_rootfs.py rootfs.img tftproot
```

生成非零的 `rpXX.bin`（每块 64MiB）和 `chunks.txt`。



1. **启动 TFTP 服务**：PC 网线接盒子，设置好同网段 IP，执行



```
python scripts/tftp_server.py --root tftproot
```



1. **U-Boot 串口刷写**：串口接盒子（115200），上电停在 `fastboot#` 提示符，执行



```
python scripts/uboot_flash_rootfs.py --port COM7 --server-ip <PC的IP> --board-ip 192.168.1.250
```

脚本逐块 `tftp 0x10000000 rpXX.bin` 到内存，再 `mmc write 0 0x10000000 <p20偏移> 0x20000` 写入 eMMC p20，完成后自动 `reset`。



1. **首次启动**：进入 Debian 后根分区自动扩满 6.9G（`df -h /` 可见约 6.8G）。

2. **后置一键安装**：把本仓库拷到盒子，root 执行



```
WIFI_SSID="你的WiFi名" WIFI_PASS="你的WiFi密码" ETH_MAC="aa:bb:cc:dd:ee:ff" bash postinstall/install.sh
```

`ETH_MAC` 可选，填盒子网口原 MAC 可让有线网 DHCP 地址固定；不填则跳过。



1. 手机 / 电脑浏览器打开 `http://<盒子IP>/`，详细参数页在 `/detail.html`。

## 系统配置说明

### 1. 网络



* `/etc/systemd/network/10-eth0.network`：eth0 使用 DHCP，ClientIdentifier=mac；

* `/etc/systemd/network/20-wlan0.network`：wlan0 使用 DHCP；

* `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf`：家庭 Wi-Fi 配置，由 `wpa_supplicant@wlan0` 管理；

* `eth0-mac.service`（可选）：开机把 eth0 MAC 设为原厂 MAC，避免每次重启 DHCP 地址变化；

* `systemd-networkd-wait-online.service.d/any.conf`：改成 `--any --timeout=15`，只插网线或只连 Wi-Fi 时开机都不会被另一个网卡卡 120 秒。

### 2. MT7601U USB 小网卡

MT7601U 在 rootfs 挂载前就被枚举，固件加载失败导致没有 wlan0。解决方式：



* `/usr/lib/firmware/mt7601u.bin` 与 `regulatory.db`；

* `mt7601u-rebind.sh` 遍历 USB 设备里 `148f:7601`，把接口手动写到 `/sys/bus/usb/drivers/mt7601u/bind`；

* `mt7601u-rebind.service` 开机执行一次，之后 `wlan0` 稳定出现并自动连 Wi-Fi。

### 3. 板载蓝牙 BK3515NS



* 挂在 `ttyAMA1`，服务 `bt-hci-ttyAMA1.service` 开机执行：

  `btattach -B /dev/ttyAMA1 -P h4 -S 115200`，并先 `rfkill unblock bluetooth`；

* 生成 `hci0` 后由 `bluetooth.service` 管理，可正常开启并临时配对。

### 4. HDMI 显示、GPU 与音频



* F7（1 GiB）设备树已启用 `vdp`、`hdmi`、`aiao`、`tianlai`、`gpu`，并定义 `simple-audio-card`（声卡名 `GK6323-Audio`，HDMI 走 `aiao 2` → `hdmi`）；编译为 dtb 后写入 p8 起始位置，写入前先备份原 p8；

* 运行内核 `6.18.71-cm311-5s` 为定制构建，直接加载同芯片官方模块会报 `module_layout` 版本不一致。配套模块使用与运行内核完全一致的源码树、`.config` 和 `aarch64-linux-gnu-gcc 11.4.0` 重新编译，共生成 292 个 `.ko`，安装到 `/lib/modules/6.18.71-cm311-5s` 后执行 `depmod -a`；

* 开机自动加载配置为 `config/modules-load.d/f7-hdmi-audio.conf`（安装到 `/etc/modules-load.d/`）：

```text
histb-hdmi-mv310
histb-vdp
lima
hi3798cv200-aiao
snd-soc-hdmi-codec
snd-soc-hi3798cv200-tianlai
snd-soc-simple-card
```

  其中 `goke,gk6323v100c-hdmi` 对应 `histb-hdmi-mv310`（不是 `histb-hdmi`），需要先于 `histb-vdp` 加载并完成绑定；安装配置：

```bash
install -D -m 644 config/modules-load.d/f7-hdmi-audio.conf /etc/modules-load.d/f7-hdmi-audio.conf
```

* 实测状态：`/dev/dri/card0`、`/dev/dri/renderD128` 正常，HDMI 连接器 `connected/enabled` 并读到电视 EDID（含 4K 模式），内核日志出现 `Console: switching to colour frame buffer device` 和 `fb0: histb-vdpdrmfb`；`/proc/asound/cards` 出现 `GK6323Audio`，`python3 scripts/alsa_test.py` 在 `hw:0,0` 播放 1 秒 440Hz 测试音（48000Hz、16bit、立体声）成功，电视实际出声。

重编模块（将 `<linux>` 换成与运行内核同源的源码树路径）：

```bash
make -C <linux> ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- modules
make -C <linux> ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- INSTALL_MOD_PATH=/tmp/modstage modules_install
```

重编前确认 `.config` 与运行内核一致，生成的 `Module.symvers` 中 `module_layout` CRC 与运行内核匹配，否则模块仍会报版本不一致。

## 手机管理页



* 后端 `portal/server.py` 仅用 Python 标准库，监听 HTTP 80，开机自启；

* 主页 `index.html`：Wi-Fi / 有线网 / 蓝牙状态，一键复制访问地址，蓝牙临时配对，服务开关，CPU 使用率 / 每核占用 / 频率 / 负载 / 进程数 / 线程数、内存、存储、温度、运行时间、耗电估算；

* 详细页 `detail.html`：系统概览、CPU 与负载（含进程 / 线程）、内存明细（Cached/Buffers/SReclaimable/Shmem/Slab/Dirty/Swap）、磁盘实时读写、网络实时网速与累计流量、蓝牙、服务状态，每 10 秒自动刷新；

* 支持 `http://<盒子IP>/?demo=1` 预览演示数据；

* 管理页无登录密码，只适合家庭局域网使用，请勿映射到公网。

## 已验证的最终状态



* 纯 Wi-Fi 冷启动：约 48 秒内 6 个服务全部 active，wlan0 自动连接，SSH 与管理页可访问，出网正常；

* 拔网线 / 插网线重启都能自动上线，不再被 `networkd-wait-online` 卡住；

* 根分区 6.8G 可用、约 5.9G 剩余；无 swap；

* `hci0` UP RUNNING，蓝牙可开关、可临时配对；

* HDMI 控制台接入电视后自动切换并显示启动日志，HDMI 连接器 `connected/enabled`，支持最高 4K 模式；

* `/dev/dri/card0`、`/dev/dri/renderD128` 与 Mali450 GPU 正常；声卡 `GK6323-Audio` 可播放 HDMI 测试音，电视实际出声；

* 显示/音频模块在重启后全部自动加载，无需手动 `modprobe`；

* p20 占满盘尾、ext4 占满 p20，无自动扩容钩子，断电不会影响启动分区。

## 致谢与说明



* 系统 rootfs 基于现成的 Debian 12 ARM64 电视盒子套件改写并适配 F7；

* 内核源码与 GK6323 设备树定义参考 [HiSilicon-Development/linux-6.18.y](https://github.com/HiSilicon-Development/linux-6.18.y)（GPL-2.0），配套模块由该源码树按当前运行内核配置自主编译；

* 项目仅供同型号设备玩家学习交流，刷机有风险，操作前请自行备份原机分区。