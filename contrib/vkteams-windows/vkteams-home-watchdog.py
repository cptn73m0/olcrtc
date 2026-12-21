#!/usr/bin/env python3
"""Watchdog for the home-hosted VK Teams olcrtc server and its ssh -D tunnel to the VPS.

Runs from cron every minute (and @reboot). Starts what is missing; restarts the
server when /stats says the room link is down, or when it stays connecting for
over 120 s, or when /stats does not answer.

It also restarts the room when the last peer session was closed by the server's
liveness check (control pings unanswered) and no peer came back within 180 s:
in that state /stats still says link=up, but the client sits without a session
and does not always reconnect by itself. The normal "reason=left" disconnect
does not trigger this.
"""
import json
import os
import re
import signal
import socket
import subprocess
import time
import urllib.request

D = "/home/denuwa/vkteams-server"
LOG = os.path.join(D, "watchdog.log")
STATE = os.path.join(D, "watchdog-state.json")
SERVER_LOG = os.path.join(D, "server.err.log")
SSH = "/usr/bin/ssh"
SSH_ARGS = [
    SSH, "-i", "/home/denuwa/.ssh/vkteams_vps_ed25519",
    "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
    "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
    "-o", "StrictHostKeyChecking=accept-new",
    "-o", "UserKnownHostsFile=/home/denuwa/.ssh/vkteams_known_hosts",
    "-N", "-D", "127.0.0.1:17891",
    "root@2a01:ecc0:5000:6ed::2",
]
SERVER = os.path.join(D, "olcrtc-vkteams-linux-amd64")
CONFIG = os.path.join(D, "server.yaml")
LIVENESS_NO_PEER_SECONDS = 180


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def procs_containing(needle):
    out = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % p, "rb") as f:
                c = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except Exception:
            continue
        if needle in c:
            out.append((int(p), c))
    return out


def start_tunnel():
    logf = open(os.path.join(D, "ssh-tunnel.log"), "ab")
    subprocess.Popen(SSH_ARGS, stdin=subprocess.DEVNULL, stdout=logf,
                     stderr=logf, start_new_session=True, close_fds=True)


def start_server():
    logf = open(SERVER_LOG, "ab")
    subprocess.Popen([SERVER, CONFIG], cwd=D, stdin=subprocess.DEVNULL,
                     stdout=logf, stderr=logf, start_new_session=True, close_fds=True)


def kill_servers(servers):
    for p in servers:
        try:
            os.kill(p, signal.SIGKILL)
        except Exception:
            pass


def port_open(port):
    s = socket.socket()
    s.settimeout(1.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except Exception:
        return False
    finally:
        s.close()


def link_state():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9464/stats", timeout=3) as r:
            return json.load(r).get("link")
    except Exception:
        return None


def proc_age(pid):
    try:
        st = open("/proc/%d/stat" % pid).read()
        rest = st.rsplit(")", 1)[1].split()
        start_ticks = int(rest[19])  # field 22, starttime
        hz = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
        uptime = float(open("/proc/uptime").read().split()[0])
        return uptime - start_ticks / float(hz)
    except Exception:
        return 9999


def log_tail(path, limit=16 * 1024 * 1024):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - limit))
            return f.read().decode("utf-8", "replace")
    except Exception:
        return ""


def parse_ts(line):
    try:
        return time.mktime(time.strptime(line[:19], "%Y/%m/%d %H:%M:%S"))
    except Exception:
        return None


def unrecovered_liveness_close(text):
    """Epoch of the last liveness close if no peer connected after it.

    None when there was no liveness close, when a peer count > 0 appears later
    (the client came back), or when the newest peers-count line is not zero.
    """
    lines = text.splitlines()
    close_idx = -1
    close_ts = None
    for i, l in enumerate(lines):
        if "session closed:" in l and "reason=liveness" in l:
            close_idx = i
            close_ts = parse_ts(l)
    if close_idx < 0 or close_ts is None:
        return None
    for l in lines[close_idx + 1:]:
        m = re.search(r"Current peers count: (\d+)", l)
        if m and int(m.group(1)) > 0:
            return None
    count = None
    for l in reversed(lines):
        m = re.search(r"Current peers count: (\d+)", l)
        if m:
            count = int(m.group(1))
            break
    if count != 0:
        return None
    return close_ts


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st):
    try:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception:
        pass


def restart_server(servers, reason):
    log(reason)
    kill_servers(servers)
    time.sleep(2)
    start_server()


def check_liveness_no_peers(servers):
    close_ts = unrecovered_liveness_close(log_tail(SERVER_LOG))
    if close_ts is None:
        return
    age = time.time() - close_ts
    if age < LIVENESS_NO_PEER_SECONDS:
        return
    st = load_state()
    if st.get("liveness_restart_for") == close_ts:
        return
    st["liveness_restart_for"] = close_ts
    save_state(st)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(close_ts))
    restart_server(servers, "no peers after liveness close %s for %ds -> restart" % (stamp, age))


def main():
    tunnels = [p for p, c in procs_containing("vkteams_vps_ed25519") if "-D" in c]
    if not tunnels or not port_open(17891):
        for p in tunnels:
            try:
                os.kill(p, signal.SIGKILL)
            except Exception:
                pass
        log("ssh tunnel missing or port 17891 closed -> starting")
        start_tunnel()
        time.sleep(3)

    servers = [p for p, c in procs_containing("olcrtc-vkteams-linux-amd64") if "server.yaml" in c]
    if not servers:
        log("server not running -> starting")
        start_server()
        return

    pid = servers[0]
    state = link_state()
    if state == "up":
        try:
            check_liveness_no_peers(servers)
        except Exception as e:
            log("peer check error: %r" % (e,))
        return
    age = proc_age(pid)
    if state == "connecting" and age < 120:
        return
    restart_server(servers, "unhealthy state=%s age=%ds -> restart" % (state, age))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("watchdog error: %r" % (e,))
