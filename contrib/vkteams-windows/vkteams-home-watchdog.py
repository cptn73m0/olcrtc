#!/usr/bin/env python3
"""Watchdog for the home-hosted VK Teams olcrtc server and its ssh -D tunnel to the VPS.

Runs from cron every minute (and @reboot). Starts what is missing; restarts the
server when /stats says the room link is down, or when it stays connecting for
over 120 s, or when /stats does not answer.
"""
import json
import os
import signal
import socket
import subprocess
import time
import urllib.request

D = "/home/denuwa/vkteams-server"
LOG = os.path.join(D, "watchdog.log")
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
    logf = open(os.path.join(D, "server.err.log"), "ab")
    subprocess.Popen([SERVER, CONFIG], cwd=D, stdin=subprocess.DEVNULL,
                     stdout=logf, stderr=logf, start_new_session=True, close_fds=True)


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
        return
    age = proc_age(pid)
    if state == "connecting" and age < 120:
        return
    log("unhealthy state=%s age=%ds -> restart" % (state, age))
    for p in servers:
        try:
            os.kill(p, signal.SIGKILL)
        except Exception:
            pass
    time.sleep(2)
    start_server()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("watchdog error: %r" % (e,))
