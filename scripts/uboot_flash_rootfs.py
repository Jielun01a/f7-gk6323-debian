#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""F7 U-Boot 串口批量写入 rootfs 到 eMMC p20。

前置：
  1) 先在 PC 上运行 tftp_server.py（默认目录 tftproot，里面有 rpXX.bin 和 chunks.txt）
  2) 盒子串口接 PC（115200），上电停在 U-Boot 命令行（提示符 fastboot#）
  3) 盒子网线和 PC 直连或同网段

用法：
  python uboot_flash_rootfs.py --port COM7 --server-ip 192.168.1.2 --board-ip 192.168.1.250
"""
import argparse
import os
import sys
import time

import serial

BASE_BLK = 0xAC000          # p20 起始扇区（512B）
CH_BLKS = 0x20000           # 64MiB = 0x20000 扇区
LOAD_ADDR = 0x10000000      # tftp 到内存的地址
CHUNK_BYTES = 64 * 1024 * 1024


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM7", help="U-Boot 串口号，如 COM7")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--board-ip", default="192.168.1.250")
    ap.add_argument("--server-ip", default="192.168.1.2", help="PC 的 IP")
    ap.add_argument("--netmask", default="255.255.255.0")
    ap.add_argument("--chunks-file", default=None, help="默认取 tftp_server.py --root 下的 chunks.txt")
    ap.add_argument("--tftp-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tftproot"))
    ap.add_argument("--retries", type=int, default=4)
    args = ap.parse_args()

    chunks_file = args.chunks_file or os.path.join(args.tftp_dir, "chunks.txt")
    with open(chunks_file, "r", encoding="utf-8") as f:
        chunks = [int(x.strip()) for x in f if x.strip().isdigit()]
    if not chunks:
        print("chunks.txt 为空，先运行 split_rootfs.py"); sys.exit(1)

    ser = serial.Serial(args.port, args.baud, timeout=0.1)

    def read_until(tok, timeout):
        buf = b""
        t = time.time()
        while time.time() - t < timeout:
            d = ser.read(8192)
            if d:
                buf += d
                if tok in buf:
                    break
        return buf

    def cmd(text, timeout=10):
        ser.write(text.encode() + b"\r")
        return read_until(b"fastboot#", timeout)

    ser.write(b"\r")
    time.sleep(0.5)
    if b"fastboot#" not in ser.read(65536):
        print("串口里没看到 fastboot# 提示符，先让盒子停在 U-Boot 命令行"); sys.exit(2)

    cmd("setenv ipaddr %s" % args.board_ip)
    cmd("setenv netmask %s" % args.netmask)
    cmd("setenv serverip %s" % args.server_ip)

    for i in chunks:
        ok = False
        out = b""
        for attempt in range(args.retries):
            t = time.time()
            ser.write(("tftp 0x%08x rp%02d.bin" % (LOAD_ADDR, i)).encode() + b"\r")
            out = read_until(b"fastboot#", 280)
            ok = ("Bytes transferred = %d" % CHUNK_BYTES).encode() in out
            print("chunk %02d tftp try %d ok=%s %.1fs" % (i, attempt + 1, ok, time.time() - t), flush=True)
            if ok:
                break
        if not ok:
            print("TFTP 失败：chunk %d" % i); sys.exit(3)

        out = cmd("mmc write 0 0x%08x 0x%x 0x%x" % (LOAD_ADDR, BASE_BLK + i * CH_BLKS, CH_BLKS), 60)
        if b"blocks written: OK" not in out:
            print("mmc write 失败：chunk %d" % i); sys.exit(4)
        print("chunk %02d written" % i, flush=True)

    ser.write(b"reset\r")
    print("全部写入完成，已发送 reset 重启", flush=True)


if __name__ == "__main__":
    main()
