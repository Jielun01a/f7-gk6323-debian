#!/usr/bin/env python3
"""Mobile-friendly dashboard server for the F7 Debian box (port 80)."""
import json
import mimetypes
import os
import re
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path("/opt/portal")
HOST, PORT = "0.0.0.0", 80

SERVICES = [
    {"id": "wpa_supplicant@wlan0", "name": "Wi-Fi 连接", "desc": "小网卡自动连家里 Wi-Fi", "action": True},
    {"id": "bluetooth", "name": "蓝牙", "desc": "板载蓝牙，手机、音箱配对", "action": True},
    {"id": "ssh", "name": "SSH 远程登录", "desc": "电脑终端 / 维修通道", "action": True},
    {"id": "systemd-networkd", "name": "有线网络", "desc": "网线口自动获取 IP", "action": True},
    {"id": "bt-hci-ttyAMA1", "name": "板载蓝牙串口", "desc": "把 BK3515NS 蓝牙接到系统", "action": True},
    {"id": "mt7601u-rebind", "name": "Wi-Fi 驱动挂载", "desc": "开机给 MT7601U 小网卡加载固件", "action": True},
]
ALLOWED_SERVICES = {s["id"] for s in SERVICES if s["action"]}
ALLOWED_ACTIONS = {"start", "stop", "restart"}

# ---- 蓝牙“临时可配对”窗口 ----
BT_PAIR_DEFAULT_SECONDS = 120
BT_PAIR_MAX_SECONDS = 900
BT_PAIR = {"proc": None, "until": 0.0, "lock": threading.Lock()}


def run(cmd, timeout=4):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip()
    except Exception:
        return ""


def read_file(path, default=""):
    try:
        return Path(path).read_text()
    except Exception:
        return default


def _drain(proc):
    """Keep the interactive bluetoothctl pipe empty so it never blocks."""
    try:
        for _ in proc.stdout:
            pass
    except Exception:
        pass


def _bt_send(proc, cmd, pause=0.5):
    try:
        proc.stdin.write(cmd + "\n")
        proc.stdin.flush()
        time.sleep(pause)
        return True
    except Exception:
        return False


def bt_pair_state():
    remain = int(round(BT_PAIR["until"] - time.time()))
    return {"on": remain > 0, "remain": max(0, remain)}


def bt_pair_close():
    """Close the pairing window and turn discoverable/pairable back off."""
    with BT_PAIR["lock"]:
        proc = BT_PAIR["proc"]
        BT_PAIR["proc"] = None
        BT_PAIR["until"] = 0.0
        if proc is not None:
            for cmd in ("pairable off", "discoverable off"):
                _bt_send(proc, cmd, 0.4)
            try:
                proc.stdin.write("quit\n")
                proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass
    run("bluetoothctl pairable off", timeout=4)
    run("bluetoothctl discoverable off", timeout=4)
    return True


def bt_pair_open(seconds=BT_PAIR_DEFAULT_SECONDS):
    """Open a short window where the box is discoverable + auto-accepts pairing."""
    seconds = max(30, min(int(seconds), BT_PAIR_MAX_SECONDS))
    bt_pair_close()
    if "Powered: yes" not in run("bluetoothctl show", timeout=3):
        run("systemctl start bluetooth", timeout=20)
        run("bluetoothctl power on", timeout=10)
    try:
        proc = subprocess.Popen(
            ["bluetoothctl"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except Exception as e:
        return False, "无法启动蓝牙控制进程：%s" % e
    threading.Thread(target=_drain, args=(proc,), daemon=True).start()
    _bt_send(proc, "power on", 0.6)
    _bt_send(proc, "agent NoInputNoOutput", 0.4)
    _bt_send(proc, "default-agent", 0.4)
    _bt_send(proc, "discoverable on", 0.8)
    _bt_send(proc, "pairable on", 0.8)
    with BT_PAIR["lock"]:
        BT_PAIR["proc"] = proc
        BT_PAIR["until"] = time.time() + seconds
    show = run("bluetoothctl show", timeout=4)
    ok = "Discoverable: yes" in show
    return ok, show


def bt_pair_watchdog():
    while True:
        time.sleep(1)
        try:
            if BT_PAIR["until"] and time.time() >= BT_PAIR["until"]:
                bt_pair_close()
        except Exception:
            pass


# ---- 状态采集 ----
def svc_active(name):
    out = run("systemctl is-active %s" % name, timeout=2)
    return out.splitlines()[0].strip() if out else "unknown"


def _iface_ips(iface):
    ips = []
    out = run("ip -4 -o addr show dev %s" % iface, timeout=2)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4:
            ips.append(parts[3].split("/")[0])
    return ips


def _iface_mac(iface):
    return read_file("/sys/class/net/%s/address" % iface).strip()


def _iface_state(iface):
    return read_file("/sys/class/net/%s/operstate" % iface, "unknown").strip()


def _iface_speed(iface):
    v = read_file("/sys/class/net/%s/speed" % iface).strip()
    return v if v and v != "-1" else ""


def wifi_info():
    info = {
        "iface": "wlan0", "present": os.path.isdir("/sys/class/net/wlan0"),
        "connected": False, "ssid": "", "bssid": "", "freq": "", "signal_dbm": None,
        "signal_pct": 0, "bitrate": "", "operstate": "down", "ip": [], "mac": "",
    }
    if not info["present"]:
        return info
    info["operstate"] = _iface_state("wlan0")
    info["mac"] = _iface_mac("wlan0")
    info["ip"] = _iface_ips("wlan0")

    link = run("iw dev wlan0 link", timeout=3)
    if link and "Not connected" not in link:
        for raw in link.splitlines():
            line = raw.strip()
            m = re.match(r"Connected to ([0-9a-fA-F:]{17})", line)
            if m:
                info["connected"] = True
                info["bssid"] = m.group(1)
            elif line.startswith("SSID:"):
                info["ssid"] = line.split(":", 1)[1].strip()
            elif line.startswith("freq:"):
                info["freq"] = line.split(":", 1)[1].strip().split()[0]
            elif line.startswith("signal:"):
                m2 = re.match(r"signal:\s*(-?\d+(?:\.\d+)?)\s*dBm", line)
                if m2:
                    dbm = float(m2.group(1))
                    info["signal_dbm"] = round(dbm, 1)
                    info["signal_pct"] = int(max(0, min(100, round(2 * (dbm + 100)))))
            elif line.startswith("tx bitrate:"):
                info["bitrate"] = line.split(":", 1)[1].strip()
        # fallback: if SSID missing but we are associated, ask wpa_cli
        if info["connected"] and not info["ssid"]:
            for line in run("wpa_cli -i wlan0 status", timeout=2).splitlines():
                if line.startswith("ssid="):
                    info["ssid"] = line.split("=", 1)[1].strip()
    return info


def eth_info():
    info = {
        "iface": "eth0", "present": os.path.isdir("/sys/class/net/eth0"),
        "connected": False, "operstate": "down", "speed": "", "ip": [], "mac": "",
    }
    if not info["present"]:
        return info
    info["operstate"] = _iface_state("eth0")
    info["connected"] = info["operstate"] == "up"
    info["speed"] = _iface_speed("eth0")
    info["mac"] = _iface_mac("eth0")
    info["ip"] = _iface_ips("eth0")
    return info


def bluetooth_info():
    info = {"present": False, "powered": False, "name": "", "address": "",
            "discoverable": False, "pairable": False, "devices": []}
    show = run("bluetoothctl show", timeout=3)
    if show:
        info["present"] = True
        for raw in show.splitlines():
            line = raw.strip()
            m = re.match(r"Controller\s+([0-9A-Fa-f:]{17})", line)
            if m:
                info["address"] = m.group(1)
                info["present"] = True
            elif line.startswith("Name:"):
                info["name"] = line.split(":", 1)[1].strip()
            elif line.startswith("Powered:"):
                info["powered"] = line.split(":", 1)[1].strip().lower() == "yes"
            elif line.startswith("Discoverable:"):
                info["discoverable"] = line.split(":", 1)[1].strip().lower() == "yes"
            elif line.startswith("Pairable:"):
                info["pairable"] = line.split(":", 1)[1].strip().lower() == "yes"
    if not info["address"]:
        # bluetoothd may be unavailable; fall back to the HCI device state.
        hci = run("hciconfig hci0", timeout=2)
        if hci:
            info["present"] = True
            m = re.search(r"BD Address:\s*([0-9A-Fa-f:]{17})", hci)
            if m:
                info["address"] = m.group(1)
            info["powered"] = "UP RUNNING" in hci
            m = re.search(r"Name:\s*'?([^'\n]+)'?", hci)
            if m and not info["name"]:
                info["name"] = m.group(1).strip()
    devs = []
    for raw in run("bluetoothctl devices", timeout=3).splitlines():
        line = raw.strip()
        m = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s*(.*)$", line)
        if m:
            devs.append({"mac": m.group(1), "name": m.group(2).strip() or m.group(1)})
    for d in devs[:8]:
        detail = run("bluetoothctl info %s" % d["mac"], timeout=2)
        d["connected"] = "Connected: yes" in detail
    info["devices"] = devs
    return info


def pretty_uptime(seconds):
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    parts = []
    if days:
        parts.append("%d天" % days)
    if hours:
        parts.append("%d小时" % hours)
    if minutes or not parts:
        parts.append("%d分" % minutes)
    return "".join(parts)


# ---- CPU 使用率 / 网速 采样 ----
_CPU_LOCK = threading.Lock()
_CPU_PREV = None
_NET_LOCK = threading.Lock()
_NET_PREV = None


def _read_cpu_stat():
    total = None
    cores = []
    for line in read_file("/proc/stat").splitlines():
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        nums = [int(x) for x in parts[1:] if x.isdigit()]
        if len(nums) < 4:
            continue
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        tot = sum(nums)
        if parts[0] == "cpu":
            total = (tot, idle)
        else:
            cores.append((tot, idle))
    return total, cores


def cpu_info():
    global _CPU_PREV
    with _CPU_LOCK:
        if _CPU_PREV is None:
            a_t, a_c = _read_cpu_stat()
            time.sleep(0.2)
            b_t, b_c = _read_cpu_stat()
        else:
            a_t, a_c = _CPU_PREV
            b_t, b_c = _read_cpu_stat()
        _CPU_PREV = (b_t, b_c)

    def pct(x, y):
        dt = y[0] - x[0]
        di = y[1] - x[1]
        if dt <= 0:
            return 0.0
        v = (dt - di) * 100.0 / dt
        return round(max(0.0, min(100.0, v)), 1)

    cores_usage = []
    for i in range(min(len(a_c), len(b_c))):
        cores_usage.append(pct(a_c[i], b_c[i]))
    usage = pct(a_t, b_t) if a_t and b_t else None

    freq = freq_max = None
    governor = ""
    base = "/sys/devices/system/cpu/cpufreq/policy0/"
    try:
        cur = read_file(base + "scaling_cur_freq").strip()
        mx = read_file(base + "scaling_max_freq").strip()
        if cur:
            freq = int(cur) // 1000
        if mx:
            freq_max = int(mx) // 1000
        governor = read_file(base + "scaling_governor").strip()
    except Exception:
        pass

    model = ""
    m = re.search(r"CPU part\s*:\s*(0x[0-9a-fA-F]+)", read_file("/proc/cpuinfo"))
    if m:
        model = {"0xd05": "Cortex-A55", "0xd03": "Cortex-A53", "0xd0b": "Cortex-A76"}.get(
            m.group(1).lower(), m.group(1))

    return {
        "usage": usage,
        "cores": cores_usage,
        "count": len(cores_usage) or (os.cpu_count() or 0),
        "model": model,
        "freq_mhz": freq,
        "freq_max_mhz": freq_max,
        "governor": governor,
    }


def _read_net_counters():
    res = {}
    for line in read_file("/proc/net/dev").splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        f = rest.split()
        if len(f) >= 9:
            try:
                res[name.strip()] = (int(f[0]), int(f[8]))
            except Exception:
                pass
    return res


def net_rates():
    global _NET_PREV
    now = time.time()
    cur = _read_net_counters()
    with _NET_LOCK:
        prev = _NET_PREV
        _NET_PREV = (now, cur)
    rates = {}
    if prev and now > prev[0]:
        dt = now - prev[0]
        for name, (rx, tx) in cur.items():
            if name in prev[1]:
                prx, ptx = prev[1][name]
                rates[name] = {
                    "rx": round(max(0.0, (rx - prx) / dt)),
                    "tx": round(max(0.0, (tx - ptx) / dt)),
                }
    return rates


_DISK_LOCK = threading.Lock()
_DISK_PREV = None


def disk_io_rates():
    global _DISK_PREV
    now = time.time()
    cur = None
    for line in read_file("/proc/diskstats").splitlines():
        f = line.split()
        if len(f) >= 10 and re.match(r"^(mmcblk\d+|sd[a-z])$", f[2]):
            try:
                cur = (int(f[5]), int(f[9]))  # 扇区读 / 扇区写
            except Exception:
                cur = None
            break
    with _DISK_LOCK:
        prev = _DISK_PREV
        _DISK_PREV = (now, cur)
    if prev and prev[1] and cur and now > prev[0]:
        dt = now - prev[0]
        return {
            "read": round(max(0.0, (cur[0] - prev[1][0]) * 512 / dt)),
            "write": round(max(0.0, (cur[1] - prev[1][1]) * 512 / dt)),
        }
    return {"read": None, "write": None}


def proc_info():
    running = total = 0
    try:
        parts = read_file("/proc/loadavg").split()
        if len(parts) >= 4 and "/" in parts[3]:
            running, total = [int(x) for x in parts[3].split("/", 1)]
    except Exception:
        pass
    processes = 0
    threads = 0
    try:
        for n in os.listdir("/proc"):
            if n.isdigit():
                processes += 1
                try:
                    threads += len(os.listdir("/proc/%s/task" % n))
                except Exception:
                    pass
    except Exception:
        pass
    return {"processes": processes, "threads": threads or total, "running": running}


def memory_detail(meminfo, mem_total, mem_used, mem_avail):
    def g(k):
        return meminfo.get(k, 0)
    return {
        "total": mem_total, "used": mem_used, "available": mem_avail,
        "free": g("MemFree"), "buffers": g("Buffers"), "cached": g("Cached"),
        "sreclaimable": g("SReclaimable"), "shmem": g("Shmem"), "slab": g("Slab"),
        "dirty": g("Dirty"), "swap_total": g("SwapTotal"), "swap_free": g("SwapFree"),
    }


def boot_time_text():
    try:
        btime = int(read_file("/proc/stat").split("btime ")[1].split()[0])
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(btime + 8 * 3600))
    except Exception:
        return ""


def get_status():
    meminfo = {}
    for line in read_file("/proc/meminfo").splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            meminfo[m.group(1)] = int(m.group(2)) * 1024
    mem_total = meminfo.get("MemTotal", 0)
    mem_avail = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
    mem_used = max(mem_total - mem_avail, 0)

    try:
        st = os.statvfs("/")
        disk_total = st.f_blocks * st.f_frsize
        disk_free = st.f_bavail * st.f_frsize
        disk_used = disk_total - disk_free
    except Exception:
        disk_total = disk_free = disk_used = 0

    try:
        uptime_sec = float(read_file("/proc/uptime", "0").split()[0])
    except Exception:
        uptime_sec = 0

    try:
        load1, load5, load15 = os.getloadavg()
    except Exception:
        load1 = load5 = load15 = 0.0

    temp_c = None
    try:
        for p in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
            raw = int(read_file(str(p), "0").strip() or 0)
            if raw > 0:
                temp_c = round(raw / 1000.0, 1)
                break
    except Exception:
        pass

    wifi = wifi_info()
    eth = eth_info()
    bt = bluetooth_info()
    cpu = cpu_info()
    rates = net_rates()
    counters = _read_net_counters()
    for name, obj in (("wlan0", wifi), ("eth0", eth)):
        r = rates.get(name)
        if r:
            obj["rx_rate"] = r["rx"]
            obj["tx_rate"] = r["tx"]
        else:
            obj["rx_rate"] = None
            obj["tx_rate"] = None
        c = counters.get(name)
        if c:
            obj["rx_total"] = c[0]
            obj["tx_total"] = c[1]
    procs = proc_info()
    mem_detail = memory_detail(meminfo, mem_total, mem_used, mem_avail)
    disk_io = disk_io_rates()

    ips = {}
    for line in run("ip -4 -o addr show", timeout=2).splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1] != "lo":
            addr = parts[3].split("/")[0]
            ips.setdefault(parts[1], []).append(addr)

    services = []
    for s in SERVICES:
        desc = s["desc"]
        if s["id"] == "bluetooth":
            st = "active" if bt["powered"] else "inactive"
            if bt["present"]:
                desc = "当前名称：%s · %s" % (bt["name"] or socket.gethostname(), bt["address"] or "--")
        else:
            st = svc_active(s["id"])
        services.append({
            "id": s["id"], "name": s["name"], "desc": desc,
            "action": s["action"], "state": st, "active": st == "active",
        })

    return {
        "ok": True,
        "time": int(time.time()),
        "hostname": socket.gethostname(),
        "kernel": os.uname().release,
        "cpu_count": os.cpu_count() or 0,
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "temp_c": temp_c,
        "uptime": pretty_uptime(uptime_sec),
        "uptime_sec": int(uptime_sec),
        "memory": {"total": mem_total, "used": mem_used, "available": mem_avail,
                   "percent": round(mem_used * 100 / mem_total, 1) if mem_total else 0},
        "disk": {"total": disk_total, "used": disk_used, "free": disk_free,
                 "percent": round(disk_used * 100 / disk_total, 1) if disk_total else 0},
        "ips": ips,
        "services": services,
        "cpu": cpu,
        "procs": procs,
        "mem_detail": mem_detail,
        "disk_io": disk_io,
        "boot_time": boot_time_text(),
        "arch": os.uname().machine,
        "wifi": wifi,
        "eth": eth,
        "bt": bt,
        "bt_name": bt["name"] or socket.gethostname(),
        "bt_pair": bt_pair_state(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "F7Portal/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/status":
            try:
                self.send_json(get_status())
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, 500)
            return

        if path == "/":
            path = "/index.html"
        elif path == "/detail":
            path = "/detail.html"
        rel = path.lstrip("/")
        target = (ROOT / rel).resolve()
        try:
            target.relative_to(ROOT.resolve())
        except ValueError:
            self.send_error(403)
            return
        if not target.is_file():
            self.send_error(404)
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/bt-pair":
            self.do_POST_bt_pair()
            return
        if path == "/api/action":
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(min(length, 4096)).decode("utf-8") if length else "{}"
                data = json.loads(body or "{}")
                svc = data.get("service", "")
                action = data.get("action", "restart")
            except Exception:
                self.send_json({"ok": False, "message": "请求格式错误"}, 400)
                return

            if svc not in ALLOWED_SERVICES:
                self.send_json({"ok": False, "message": "不支持的服务"}, 400)
                return
            if action not in ALLOWED_ACTIONS:
                self.send_json({"ok": False, "message": "不支持的操作"}, 400)
                return

            if svc == "bluetooth":
                try:
                    if action == "start":
                        subprocess.run(["systemctl", "start", "bluetooth"], capture_output=True, timeout=20)
                        p = subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, text=True, timeout=15)
                    elif action == "stop":
                        bt_pair_close()
                        p = subprocess.run(["bluetoothctl", "power", "off"], capture_output=True, text=True, timeout=15)
                    else:
                        bt_pair_close()
                        subprocess.run(["bluetoothctl", "power", "off"], capture_output=True, text=True, timeout=15)
                        time.sleep(0.5)
                        p = subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, text=True, timeout=15)
                    rc, out = p.returncode, (p.stderr or p.stdout).strip()
                except Exception as e:
                    rc, out = 1, str(e)
                verbs = {"start": "已开启", "stop": "已关闭", "restart": "已重新开启"}
                if rc == 0:
                    self.send_json({"ok": True, "message": "蓝牙" + verbs[action]})
                else:
                    self.send_json({"ok": False, "message": out[:200] or ("蓝牙%s失败" % verbs[action])}, 500)
                return

            rc, out = 0, ""
            try:
                p = subprocess.run(["systemctl", action, svc], capture_output=True, text=True, timeout=40)
                rc, out = p.returncode, (p.stderr or p.stdout).strip()
            except Exception as e:
                rc, out = 1, str(e)

            verbs = {"start": "已启动", "stop": "已停止", "restart": "已重启"}
            if rc == 0:
                self.send_json({"ok": True, "message": "%s %s" % (svc, verbs[action])})
            else:
                self.send_json({"ok": False, "message": out[:200] or (verbs[action] + "失败")}, 500)
            return

        self.send_error(404)

    def do_POST_bt_pair(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(min(length, 4096)).decode("utf-8") if length else "{}"
            data = json.loads(body or "{}")
        except Exception:
            self.send_json({"ok": False, "message": "请求格式错误"}, 400)
            return

        action = str(data.get("action", "") or "").strip()
        if action == "open":
            try:
                seconds = int(data.get("seconds") or BT_PAIR_DEFAULT_SECONDS)
            except Exception:
                seconds = BT_PAIR_DEFAULT_SECONDS
            ok, detail = bt_pair_open(seconds)
            st = bt_pair_state()
            if ok:
                self.send_json({"ok": True, "message": "已开启临时配对，%d 秒内可被手机搜索" % st["remain"],
                                "bt_pair": st})
            else:
                self.send_json({"ok": False, "message": "开启失败，请确认蓝牙已开启"}, 500)
            return

        if action == "close":
            bt_pair_close()
            self.send_json({"ok": True, "message": "已关闭临时配对", "bt_pair": bt_pair_state()})
            return

        self.send_json({"ok": False, "message": "不支持的操作"}, 400)


if __name__ == "__main__":
    ThreadingHTTPServer.allow_reuse_address = True
    bt_pair_close()  # 开机/重启后默认不可配对
    threading.Thread(target=bt_pair_watchdog, daemon=True).start()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print("portal listening on %s:%d" % (HOST, PORT), flush=True)
    httpd.serve_forever()
