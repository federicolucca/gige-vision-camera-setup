"""
GigE Vision — Hardware Trigger Acquisition
==========================================
Configures the camera to accept an external electrical signal on Line 0
(rising edge, 3.3V or 5V TTL from PLC / encoder / relay).
Each pulse captures exactly one frame with microsecond-precision timing.

Typical wiring:
    PLC output  →  Camera Line 0 (green wire, Hirose HR10)
    PLC GND     →  Camera GND (black wire)

GPIO voltage: check your camera datasheet (typically 3.3–24V opto-isolated)

Usage:
    python 05_hardware_trigger.py
    python 05_hardware_trigger.py --line 1 --edge falling

Requirements:
    pip install numpy opencv-python
    MvCameraControl.py in same directory
"""

import argparse
import ctypes
import os
import sys
import time

import numpy as np
import cv2

try:
    import MvCameraControl as mvcam
except ImportError:
    print("[ERROR] MvCameraControl.py not found.")
    sys.exit(1)


# Trigger source → integer value mapping
TRIGGER_SOURCES = {
    "line0": 0, "line1": 1, "line2": 2, "line3": 3,
    "counter": 4, "software": 7, "any": 8,
}
TRIGGER_EDGES = {
    "rising": 0, "falling": 1, "any": 2, "level_high": 8, "level_low": 9,
}


def check(ret, msg):
    if ret != 0:
        raise RuntimeError(f"{msg}: 0x{ret:08X}")


def open_camera(index=0):
    dl = mvcam.MV_CC_DEVICE_INFO_LIST()
    check(mvcam.MvCamera.MV_CC_EnumDevices(
        mvcam.MV_GIGE_DEVICE | mvcam.MV_USB_DEVICE, dl), "Enum")
    if dl.nDeviceNum == 0:
        raise RuntimeError("No cameras found")
    cam = mvcam.MvCamera()
    check(cam.MV_CC_CreateHandle(dl.pDeviceInfo[index]), "CreateHandle")
    check(cam.MV_CC_OpenDevice(mvcam.MV_ACCESS_Exclusive, 0), "OpenDevice")
    return cam


def setup_hardware_trigger(cam, line="line0", edge="rising",
                            exposure_us=5_000.0, delay_us=0.0):
    """
    Configure hardware trigger on specified line.
    
    Args:
        line:        'line0' … 'line3'
        edge:        'rising' | 'falling' | 'any'
        exposure_us: Exposure time in microseconds
        delay_us:    Trigger delay — fires exposure N µs after edge
    """
    src  = TRIGGER_SOURCES.get(line, 0)
    act  = TRIGGER_EDGES.get(edge, 0)

    # Order: source → activation → (optional delay) → enable
    check(cam.MV_CC_SetEnumValue("TriggerSource",     src),  "TriggerSource")
    check(cam.MV_CC_SetEnumValue("TriggerActivation", act),  "TriggerActivation")

    if delay_us > 0:
        cam.MV_CC_SetFloatValue("TriggerDelay", delay_us)   # ignore if unsupported

    cam.MV_CC_SetEnumValue("GainAuto", 0)
    check(cam.MV_CC_SetFloatValue("ExposureTime", exposure_us), "ExposureTime")
    check(cam.MV_CC_SetEnumValue("TriggerMode", 1), "TriggerMode=On")

    print(f"  Hardware trigger: source={line}  edge={edge}  "
          f"exposure={exposure_us:.0f} µs  delay={delay_us:.0f} µs")


def print_gpio_info(cam):
    """Read and print available GPIO lines from the camera."""
    print("\n  GPIO / Line selector info:")
    for line_name in ["Line0", "Line1", "Line2", "Line3"]:
        try:
            cam.MV_CC_SetEnumValue("LineSelector",
                                   {"Line0":0,"Line1":1,"Line2":2,"Line3":3}[line_name])
            mode_val = ctypes.c_int(0)
            cam.MV_CC_GetEnumValue("LineMode", mode_val)
            status_val = ctypes.c_bool(False)
            cam.MV_CC_GetBoolValue("LineStatus", status_val)
            mode_map = {0:"Input", 1:"Output", 2:"Strobe"}
            mode_str = mode_map.get(mode_val.value, f"?({mode_val.value})")
            level = "HIGH" if status_val.value else "LOW"
            print(f"    {line_name}: mode={mode_str}  current={level}")
        except Exception:
            print(f"    {line_name}: (not available)")


def wait_for_frames(cam, n_frames=10, timeout_ms=5000,
                    output_dir="hw_trigger_frames"):
    """
    Block waiting for hardware-triggered frames.
    Each call to GetImageBuffer blocks until the external signal arrives
    (or timeout_ms elapses).
    """
    os.makedirs(output_dir, exist_ok=True)
    check(cam.MV_CC_StartGrabbing(), "StartGrabbing")
    print(f"\n  Waiting for {n_frames} hardware triggers (timeout {timeout_ms} ms each)…")
    print("  Connect PLC / signal generator to Line 0 now.\n")

    latencies = []
    for idx in range(n_frames):
        stOut = mvcam.MV_FRAME_OUT()
        t0 = time.perf_counter()
        ret = cam.MV_CC_GetImageBuffer(stOut, timeout_ms)
        dt_ms = (time.perf_counter() - t0) * 1000

        if ret != 0:
            print(f"  [{idx:3d}] TIMEOUT (no trigger received in {timeout_ms} ms)")
            continue

        latencies.append(dt_ms)
        try:
            n = stOut.stFrameInfo.nFrameLen
            w = stOut.stFrameInfo.nWidth
            h = stOut.stFrameInfo.nHeight
            ts_ns = stOut.stFrameInfo.nDevTimeStampHigh << 32 | \
                    stOut.stFrameInfo.nDevTimeStampLow
            raw = (ctypes.c_ubyte * n)()
            ctypes.memmove(raw, stOut.pBufAddr, n)
            arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w)
            img = cv2.cvtColor(arr, cv2.COLOR_BayerBG2BGR)

            path = os.path.join(output_dir, f"hw_{idx:04d}.png")
            cv2.imwrite(path, img)
            print(f"  [{idx:3d}] {w}x{h}  mean={img.mean():.1f}"
                  f"  cam_ts={ts_ns}  wait={dt_ms:.0f} ms → {path}")
        finally:
            cam.MV_CC_FreeImageBuffer(stOut)

    cam.MV_CC_StopGrabbing()

    if latencies:
        arr = np.array(latencies)
        print(f"\n  Wait stats: min={arr.min():.0f} ms  "
              f"avg={arr.mean():.0f} ms  max={arr.max():.0f} ms")


def main():
    parser = argparse.ArgumentParser(description="Hardware trigger acquisition")
    parser.add_argument("--index",    type=int,   default=0)
    parser.add_argument("--line",     default="line0",
                        choices=list(TRIGGER_SOURCES.keys()))
    parser.add_argument("--edge",     default="rising",
                        choices=list(TRIGGER_EDGES.keys()))
    parser.add_argument("--exposure", type=float, default=5000,
                        help="Exposure µs (keep short for motion freeze)")
    parser.add_argument("--delay",    type=float, default=0.0,
                        help="Trigger delay µs")
    parser.add_argument("--frames",   type=int,   default=10)
    parser.add_argument("--timeout",  type=int,   default=5000,
                        help="Wait timeout per frame in ms")
    parser.add_argument("--output",   default="hw_trigger_frames")
    parser.add_argument("--gpio-info", action="store_true",
                        help="Print GPIO line info and exit")
    args = parser.parse_args()

    print("\n╔══════════════════════════════════════════╗")
    print("║  GigE Vision — Hardware Trigger           ║")
    print("╚══════════════════════════════════════════╝")

    cam = open_camera(args.index)
    try:
        if args.gpio_info:
            print_gpio_info(cam)
            return
        setup_hardware_trigger(cam, args.line, args.edge,
                               args.exposure, args.delay)
        wait_for_frames(cam, args.frames, args.timeout, args.output)
    finally:
        cam.MV_CC_CloseDevice()
        cam.MV_CC_DestroyHandle()
        print("\n  Camera closed.")


if __name__ == "__main__":
    main()
