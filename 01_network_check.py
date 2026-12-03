"""
GigE Vision — Network & SDK Pre-flight Check
=============================================
Run this FIRST before any acquisition code.
Checks: NIC MTU, socket buffers, camera discovery, ping latency.

Usage:
    python 01_network_check.py
    python 01_network_check.py --iface ens4
    python 01_network_check.py --subnet 192.168.100
"""

import subprocess
import sys
import socket
import struct
import platform
import argparse
import os

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX   = platform.system() == "Linux"

# ── ANSI colors ───────────────────────────────────────────────────────────────
OK   = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"
WARN = "\033[93m⚠\033[0m"
INFO = "\033[96m·\033[0m"

def ok(msg):   print(f"  {OK}  {msg}")
def fail(msg): print(f"  {FAIL}  {msg}")
def warn(msg): print(f"  {WARN}  {msg}")
def info(msg): print(f"  {INFO}  {msg}")
def header(t): print(f"\n{'─'*50}\n  {t}\n{'─'*50}")


# ── 1. Socket receive buffer ──────────────────────────────────────────────────
def check_socket_buffer():
    header("1 · Socket Receive Buffer")
    if IS_LINUX:
        try:
            with open("/proc/sys/net/core/rmem_max") as f:
                val = int(f.read().strip())
            mb = val / 1024 / 1024
            if val >= 33_554_432:
                ok(f"rmem_max = {val:,} ({mb:.0f} MB) ✓")
            else:
                fail(f"rmem_max = {val:,} ({mb:.1f} MB) — set to at least 33 MB")
                print("    Fix: sudo sysctl -w net.core.rmem_max=67108864")
        except FileNotFoundError:
            warn("Cannot read /proc/sys/net/core/rmem_max")
    elif IS_WINDOWS:
        info("On Windows, socket buffer is tuned via NIC advanced settings")
        info("Ensure 'Receive Buffers' is set to max in Device Manager → NIC → Advanced")


# ── 2. MTU check ─────────────────────────────────────────────────────────────
def check_mtu(iface: str):
    header("2 · NIC MTU Check")
    if IS_LINUX:
        try:
            result = subprocess.run(["ip", "link", "show", iface],
                                    capture_output=True, text=True)
            if "mtu 9000" in result.stdout:
                ok(f"Interface {iface} MTU = 9000")
            else:
                import re
                m = re.search(r"mtu (\d+)", result.stdout)
                mtu = m.group(1) if m else "unknown"
                fail(f"Interface {iface} MTU = {mtu} (want 9000)")
                print(f"    Fix: sudo ip link set {iface} mtu 9000")
        except FileNotFoundError:
            warn("'ip' command not found. Install iproute2.")
    elif IS_WINDOWS:
        result = subprocess.run(
            ["netsh", "interface", "ipv4", "show", "subinterfaces"],
            capture_output=True, text=True)
        info("MTU table (look for 9000 on your camera NIC):")
        print(result.stdout[:1500])


# ── 3. Camera ping ────────────────────────────────────────────────────────────
def ping_camera(ip: str) -> bool:
    param = "-n" if IS_WINDOWS else "-c"
    result = subprocess.run(
        ["ping", param, "3", "-W", "1", ip] if IS_LINUX else
        ["ping", "-n", "3", "-w", "1000", ip],
        capture_output=True, text=True)
    return result.returncode == 0


def check_cameras(subnet: str):
    header("3 · Camera Discovery (ping sweep)")
    info(f"Scanning {subnet}.1 – {subnet}.30 (first 30 addresses) …")
    found = []
    for last in range(1, 31):
        ip = f"{subnet}.{last}"
        if ping_camera(ip):
            ok(f"Camera found at {ip}")
            found.append(ip)
    if not found:
        fail(f"No cameras found on {subnet}.x")
        print("    Check: cable, switch, static IP on camera (via MVS UI)")
    return found


# ── 4. SDK import check ───────────────────────────────────────────────────────
def check_sdk():
    header("4 · MVS SDK Python Wrapper")
    try:
        import MvCameraControl as mvcam  # noqa
        ok("MvCameraControl imported successfully")
        device_list = mvcam.MV_CC_DEVICE_INFO_LIST()
        mvcam.MvCamera.MV_CC_EnumDevices(
            mvcam.MV_GIGE_DEVICE | mvcam.MV_USB_DEVICE, device_list)
        n = device_list.nDeviceNum
        if n > 0:
            ok(f"SDK found {n} camera(s)")
            for i in range(n):
                d = device_list.pDeviceInfo[i]
                if d.nTLayerType == mvcam.MV_GIGE_DEVICE:
                    ip_int = d.SpecialInfo.stGigEInfo.nCurrentIp
                    ip_str = socket.inet_ntoa(struct.pack(">I", ip_int))
                    info(f"  Camera {i}: GigE  IP={ip_str}")
                else:
                    info(f"  Camera {i}: USB")
        else:
            warn("SDK loaded but no cameras enumerated")
    except ImportError:
        fail("MvCameraControl.py not found in Python path")
        print("    Copy MvCameraControl.py from SDK samples to this directory")


# ── 5. Summary ────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--iface",  default="ens4",          help="NIC interface name (Linux)")
    parser.add_argument("--subnet", default="192.168.100",   help="Camera subnet prefix")
    args = parser.parse_args()

    print("\n╔══════════════════════════════════════════╗")
    print("║  GigE Vision Pre-flight Check             ║")
    print("╚══════════════════════════════════════════╝")

    check_socket_buffer()
    check_mtu(args.iface)
    found = check_cameras(args.subnet)
    check_sdk()

    print(f"\n{'─'*50}")
    if found:
        print(f"\n  → {len(found)} camera(s) reachable. Proceed to 02_camera_acquire.py\n")
    else:
        print("\n  → No cameras reachable. Fix network issues first.\n")


if __name__ == "__main__":
    main()
