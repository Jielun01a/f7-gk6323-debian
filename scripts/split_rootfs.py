#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 1GB 的 raw ext4 rootfs 镜像切成 64MiB 块，只保留非零块，供 U-Boot TFTP 逐块写入 p20。"""
import argparse
import os

BLOCK = 64 * 1024 * 1024


def main():
    ap = argparse.ArgumentParser(description="Split raw rootfs image into 64MiB chunks (skip zero blocks)")
    ap.add_argument("image", help="rootfs raw ext4 image (e.g. 1GB debian rootfs.img)")
    ap.add_argument("outdir", help="output directory, e.g. tftproot")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    data = open(args.image, "rb").read()
    total = (len(data) + BLOCK - 1) // BLOCK
    chunks = []
    for i in range(total):
        blk = data[i * BLOCK:(i + 1) * BLOCK]
        if not any(blk):
            continue
        blk = blk.ljust(BLOCK, b"\0")
        name = "rp%02d.bin" % i
        with open(os.path.join(args.outdir, name), "wb") as f:
            f.write(blk)
        chunks.append(i)
        print("write %s (64MiB)" % name)

    with open(os.path.join(args.outdir, "chunks.txt"), "w", encoding="utf-8") as f:
        for i in chunks:
            f.write("%d\n" % i)
    print("done: %d/%d non-zero blocks -> %s" % (len(chunks), total, args.outdir))


if __name__ == "__main__":
    main()
