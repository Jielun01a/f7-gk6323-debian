#!/bin/sh
# MT7601U（USB 148f:7601）在 rootfs 挂载前就被枚举，固件加载失败。
# 等用户态起来后再手动 bind 一次，网卡 wlan0 即可正常出现。
for e in /sys/bus/usb/devices/*/idVendor; do
    v=$(cat "$e" 2>/dev/null)
    p=$(cat "${e%idVendor}idProduct" 2>/dev/null)
    if [ "$v" = "148f" ] && [ "$p" = "7601" ]; then
        dir=$(dirname "$e")
        for i in "$dir"/*:*/; do
            [ -e "$i" ] || continue
            n=$(basename "$i")
            [ -e "/sys/bus/usb/drivers/mt7601u/$n" ] && continue
            echo -n "$n" > /sys/bus/usb/drivers/mt7601u/bind 2>/dev/null
        done
    fi
done
exit 0
