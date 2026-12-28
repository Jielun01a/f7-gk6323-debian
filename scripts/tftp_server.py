#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简只读 TFTP 服务器（RRQ），给 U-Boot 的 tftp 命令提供 rpXX.bin。"""
import argparse
import os
import socket
import struct
import threading
import time


def serve(root, filename, addr, opts):
    path = os.path.join(root, os.path.basename(filename))
    if not os.path.isfile(path):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(b"\x00\x05\x00\x01File not found\x00", addr)
        s.close()
        return
    data = open(path, "rb").read()
    blksize = 512
    if "blksize" in opts:
        blksize = max(8, min(int(opts["blksize"]), 65464))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", 0))
    s.settimeout(1.0)
    if opts:
        oack = b"\x00\x06"
        if "blksize" in opts:
            oack += b"blksize\x00" + str(blksize).encode() + b"\x00"
        if "tsize" in opts:
            oack += b"tsize\x00" + str(len(data)).encode() + b"\x00"
        s.sendto(oack, addr)
        try:
            s.recvfrom(1024)
        except socket.timeout:
            s.close()
            return
    off, blk = 0, 1
    while True:
        chunk = data[off:off + blksize]
        pkt = b"\x00\x03" + struct.pack("!H", blk & 0xFFFF) + chunk
        for _ in range(60):
            s.sendto(pkt, addr)
            try:
                r, _a = s.recvfrom(1024)
                if r[:2] == b"\x00\x04" and struct.unpack("!H", r[2:4])[0] == (blk & 0xFFFF):
                    break
                if r[:2] == b"\x00\x05":
                    s.close()
                    return
            except socket.timeout:
                continue
        else:
            s.close()
            return
        off += len(chunk)
        blk += 1
        if len(chunk) < blksize:
            break
    s.close()


def main():
    ap = argparse.ArgumentParser(description="Minimal TFTP server for U-Boot tftp")
    ap.add_argument("--root", default="./tftproot", help="directory containing rpXX.bin")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=69)
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind((args.host, args.port))
    print("TFTP listening on %s:%d root=%s" % (args.host, args.port, args.root), flush=True)
    while True:
        data, addr = srv.recvfrom(2048)
        if len(data) < 4 or data[:2] != b"\x00\x01":
            continue
        parts = data[2:].split(b"\x00")
        filename = parts[0].decode("utf-8", "replace")
        opts = {}
        rest = parts[2:]
        for i in range(0, len(rest) - 1, 2):
            if rest[i]:
                opts[rest[i].decode().lower()] = rest[i + 1].decode()
        print("RRQ %s from %s" % (filename, addr), flush=True)
        threading.Thread(target=serve, args=(args.root, filename, addr, opts), daemon=True).start()


if __name__ == "__main__":
    main()
