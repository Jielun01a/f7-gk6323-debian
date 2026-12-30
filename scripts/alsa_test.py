#!/usr/bin/env python3
"""Play a short 440 Hz tone on F7 ALSA HDMI PCM using libasound via ctypes."""
import ctypes, math, struct, sys, time

lib = ctypes.CDLL("libasound.so.2")

SND_PCM_STREAM_PLAYBACK = 0
SND_PCM_FORMAT_S16_LE = 2
SND_PCM_ACCESS_RW_INTERLEAVED = 3

lib.snd_pcm_open.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
lib.snd_pcm_open.restype = ctypes.c_int
lib.snd_pcm_set_params.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
lib.snd_pcm_set_params.restype = ctypes.c_int
lib.snd_pcm_writei.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
lib.snd_pcm_writei.restype = ctypes.c_long
lib.snd_pcm_prepare.argtypes = [ctypes.c_void_p]
lib.snd_pcm_prepare.restype = ctypes.c_int
lib.snd_pcm_drain.argtypes = [ctypes.c_void_p]
lib.snd_pcm_drain.restype = ctypes.c_int
lib.snd_pcm_close.argtypes = [ctypes.c_void_p]
lib.snd_pcm_close.restype = ctypes.c_int
lib.snd_strerror.argtypes = [ctypes.c_int]
lib.snd_strerror.restype = ctypes.c_char_p

def estr(rc):
    return f"{rc} ({lib.snd_strerror(rc).decode(errors='replace')})"

device = sys.argv[1].encode() if len(sys.argv) > 1 else b"hw:0,0"
rate = 48000
frames = rate
# pre-generate 1 second 440 Hz stereo before opening PCM
raw = bytearray()
for i in range(frames):
    v = int(8000 * math.sin(2.0 * math.pi * 440.0 * i / rate))
    raw += struct.pack("<hh", v, v)
buf = (ctypes.c_char * len(raw)).from_buffer(raw)

pcm = ctypes.c_void_p()
rc = lib.snd_pcm_open(ctypes.byref(pcm), device, SND_PCM_STREAM_PLAYBACK, 0)
if rc < 0:
    print("open failed", estr(rc)); sys.exit(1)
print(f"opened {device.decode()} OK")
rc = lib.snd_pcm_set_params(pcm, SND_PCM_FORMAT_S16_LE, SND_PCM_ACCESS_RW_INTERLEAVED, 2, rate, 1, 500000)
if rc < 0:
    print("set_params failed", estr(rc)); sys.exit(1)
print("set_params OK")
rc = lib.snd_pcm_prepare(pcm)
print("prepare:", rc, estr(rc))

written = 0
chunk = 1024
retries = 0
while written < frames:
    n = lib.snd_pcm_writei(pcm, ctypes.byref(buf, written * 4), min(chunk, frames - written))
    if n < 0:
        print(f"writei at {written}: {estr(n)}")
        if n == -32 and retries < 3:  # EPIPE -> re-prepare and retry
            retries += 1
            time.sleep(0.05)
            print("recover prepare:", lib.snd_pcm_prepare(pcm))
            continue
        sys.exit(1)
    if n == 0:
        print("writei returned 0"); break
    written += n
print(f"wrote {written} frames")
rc = lib.snd_pcm_drain(pcm)
print("drain:", rc, estr(rc))
lib.snd_pcm_close(pcm)
print("done")
