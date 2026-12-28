#!/bin/bash
# F7（GK6323V100C）Debian 一键后置安装：Wi-Fi、蓝牙、网卡固件重绑、手机管理页
# 用法（root）：
#   WIFI_SSID="你的WiFi名" WIFI_PASS="你的WiFi密码" ETH_MAC="aa:bb:cc:dd:ee:ff" bash postinstall/install.sh
# ETH_MAC 可选；不填则跳过固定有线网卡 MAC。
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo bash $0"; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
CFG="$REPO/config"

echo "[1/6] 安装依赖包 ..."
apt-get update
apt-get install -y wpasupplicant bluez rfkill systemd-timesyncd iw python3

echo "[2/6] 安装系统配置与服务 ..."
install -m 644 "$CFG/fstab" /etc/fstab
install -m 644 "$CFG/systemd/10-eth0.network" /etc/systemd/network/10-eth0.network
install -m 644 "$CFG/systemd/20-wlan0.network" /etc/systemd/network/20-wlan0.network
rm -f /etc/systemd/network/eth0.network /etc/systemd/network/99-default.link
install -m 755 "$CFG/mt7601u-rebind.sh" /usr/local/sbin/mt7601u-rebind.sh
install -m 644 "$CFG/systemd/mt7601u-rebind.service" /etc/systemd/system/mt7601u-rebind.service
install -m 644 "$CFG/systemd/bt-hci-ttyAMA1.service" /etc/systemd/system/bt-hci-ttyAMA1.service
install -m 644 "$CFG/systemd/portal.service" /etc/systemd/system/portal.service
install -d -m 755 /etc/systemd/system/systemd-networkd-wait-online.service.d
install -m 644 "$CFG/systemd/networkd-wait-online-any.conf" \
    /etc/systemd/system/systemd-networkd-wait-online.service.d/any.conf

echo "[3/6] 写入 Wi-Fi 配置 ..."
if [ -n "${WIFI_SSID:-}" ] && [ -n "${WIFI_PASS:-}" ]; then
  cat > /etc/wpa_supplicant/wpa_supplicant-wlan0.conf <<EOF
country=CN
ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev
update_config=1

network={
    ssid="$WIFI_SSID"
    psk="$WIFI_PASS"
    key_mgmt=WPA-PSK
    scan_ssid=1
}
EOF
  chmod 600 /etc/wpa_supplicant/wpa_supplicant-wlan0.conf
  echo "已写入 /etc/wpa_supplicant/wpa_supplicant-wlan0.conf"
elif [ -f /etc/wpa_supplicant/wpa_supplicant-wlan0.conf ]; then
  echo "未提供 WIFI_SSID/WIFI_PASS，保留现有 Wi-Fi 配置"
else
  install -m 600 "$CFG/wpa_supplicant-wlan0.conf.example" /etc/wpa_supplicant/wpa_supplicant-wlan0.conf
  echo "未提供 WIFI_SSID/WIFI_PASS，已放置模板，请自行编辑 /etc/wpa_supplicant/wpa_supplicant-wlan0.conf"
fi

echo "[4/6] 固定 eth0 MAC（可选） ..."
if [ -n "${ETH_MAC:-}" ]; then
  sed "s/aa:bb:cc:dd:ee:ff/$ETH_MAC/g" "$CFG/systemd/eth0-mac.service.example" \
      > /etc/systemd/system/eth0-mac.service
  systemctl enable eth0-mac.service
  echo "已生成 eth0-mac.service（MAC=$ETH_MAC）"
else
  echo "未提供 ETH_MAC，跳过"
fi

echo "[5/6] 安装手机管理页 ..."
install -d -m 755 /opt/portal
install -m 755 "$REPO/portal/server.py" /opt/portal/server.py
install -m 644 "$REPO/portal/index.html" /opt/portal/index.html
install -m 644 "$REPO/portal/detail.html" /opt/portal/detail.html

echo "[6/6] 启用并启动服务 ..."
systemctl daemon-reload
systemctl enable systemd-networkd
systemctl disable wpa_supplicant.service 2>/dev/null || true
systemctl enable wpa_supplicant@wlan0
systemctl enable bluetooth
systemctl enable bt-hci-ttyAMA1
systemctl enable mt7601u-rebind
systemctl enable portal
systemctl enable systemd-networkd-wait-online.service 2>/dev/null || true
systemctl enable systemd-timesyncd 2>/dev/null || true
systemctl restart systemd-networkd
systemctl restart wpa_supplicant@wlan0
systemctl restart bluetooth
systemctl restart bt-hci-ttyAMA1
systemctl restart mt7601u-rebind
systemctl restart portal
sleep 2

for s in systemd-networkd wpa_supplicant@wlan0 bluetooth bt-hci-ttyAMA1 mt7601u-rebind portal; do
  printf "%-26s %s\n" "$s" "$(systemctl is-active "$s" 2>/dev/null || true)"
done

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "完成。手机/电脑浏览器打开：http://${IP:-<盒子IP>}/  详细参数：http://${IP:-<盒子IP>}/detail.html"
echo "管理页无登录密码，只适合家庭局域网使用，不要映射到公网。"
