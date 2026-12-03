"""
GigE Vision — Software Trigger Acquisition
===========================================
Grabs exactly one frame per explicit trigger command.
Useful when acquisition must be synchronized to a process event
(conveyor position, PLC signal, user button).

Usage:
    python 03_trigger_acquire.py
    python 03_trigger_acquire.py --interactive     # Press Enter to trigger
    python 03_trigger_acquire.py --interval 0.5    # Auto-trigger every 500ms

Requirements:
    pip install numpy opencv-python
    MvCameraControl.py in same directory
"""

import argparse
import ctypes
import os
import sys
import time
import threading

import numpy as np
import cv2

try:
    import MvCameraControl as mvcam
except ImportError:
    print("[ERROR] MvCameraControl.py not found.")
    sys.exit(1)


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


def setup_software_trigger(cam, exposure_us=20_000.0):
    """Configure camera for software trigger mode."""
    # IMPORTANT: order matters — set trigger source BEFORE enabling trigger mode
    check(cam.MV_CC_SetEnumValue("TriggerSource", 7), "TriggerSource=Software")
    check(cam.MV_CC_SetEnumValue("TriggerMode",   1), "TriggerMode=On")
    cam.MV_CC_SetEnumValue("GainAuto", 0)
    check(cam.MV_CC_SetFloatValue("ExposureTime", exposure_us), "ExposureTime")
    print(f"  Software trigger configured. Exposure={exposure_us:.0f} µs")


def fire_and_grab(cam, timeout_ms=2000) -> np.ndarray | None:
    """
    Fire software trigger and wait for exactly one frame.
    Returns BGR numpy array, or None on timeout/error.
    """
    # Fire trigger
    ret = cam.MV_CC_SetCommandValue("TriggerSoftware")
    if ret != 0:
        print(f"  [WARN] TriggerSoftware failed: 0x{ret:08X}")
        return None

    # Wait for frame
    stOut = mvcam.MV_FRAME_OUT()
    ret = cam.MV_CC_GetImageBuffer(stOut, timeout_ms)
    if ret != 0:
        print(f"  [WARN] GetImageBuffer timeout: 0x{ret:08X}")
        return None

    try:
        n = stOut.stFrameInfo.nFrameLen
        w = stOut.stFrameInfo.nWidth
        h = stOut.stFrameInfo.nHeight
        raw = (ctypes.c_ubyte * n)()
        ctypes.memmove(raw, stOut.pBufAddr, n)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w)
        return cv2.cvtColor(arr, cv2.COLOR_BayerBG2BGR)
    finally:
        cam.MV_CC_FreeImageBuffer(stOut)


def run_interactive(cam, output_dir="triggered_frames"):
    """Press Enter to fire one trigger. 'q' + Enter to quit."""
    os.makedirs(output_dir, exist_ok=True)
    idx = 0
    print("\n  Press [Enter] to grab a frame. Type 'q' [Enter] to quit.\n")
    check(cam.MV_CC_StartGrabbing(), "StartGrabbing")
    try:
        while True:
            key = input("  > Trigger? ")
            if key.strip().lower() == "q":
                break
            t0 = time.perf_counter()
            img = fire_and_grab(cam)
            dt = (time.perf_counter() - t0) * 1000
            if img is None:
                print("  No frame received.")
                continue
            mean = float(img.mean())
            path = os.path.join(output_dir, f"trig_{idx:04d}.png")
            cv2.imwrite(path, img)
            print(f"  Frame {idx:3d}  {img.shape[1]}x{img.shape[0]}"
                  f"  mean={mean:.1f}  latency={dt:.0f} ms  → {path}")
            idx += 1
    finally:
        cam.MV_CC_StopGrabbing()


def run_interval(cam, interval_s=0.5, n_frames=20, output_dir="triggered_frames"):
    """Auto-fire trigger every interval_s seconds."""
    os.makedirs(output_dir, exist_ok=True)
    check(cam.MV_CC_StartGrabbing(), "StartGrabbing")
    print(f"\n  Auto-trigger every {interval_s*1000:.0f} ms  ×  {n_frames} frames\n")
    latencies = []
    try:
        for idx in range(n_frames):
            t0 = time.perf_counter()
            img = fire_and_grab(cam)
            dt_ms = (time.perf_counter() - t0) * 1000
            latencies.append(dt_ms)
            if img is not None:
                path = os.path.join(output_dir, f"trig_{idx:04d}.png")
                cv2.imwrite(path, img)
                print(f"  [{idx:3d}] {img.shape[1]}x{img.shape[0]}"
                      f"  mean={img.mean():.1f}  {dt_ms:.0f} ms → {path}")
            else:
                print(f"  [{idx:3d}] MISSED")
            # Sleep remainder of interval
            elapsed = time.perf_counter() - t0
            remaining = interval_s - elapsed
            if remaining > 0:
                time.sleep(remaining)
    finally:
        cam.MV_CC_StopGrabbing()

    if latencies:
        arr = np.array(latencies)
        print(f"\n  Latency stats: min={arr.min():.0f} ms  "
              f"avg={arr.mean():.0f} ms  max={arr.max():.0f} ms")


def main():
    parser = argparse.ArgumentParser(description="Software trigger acquisition")
    parser.add_argument("--index",       type=int,   default=0)
    parser.add_argument("--exposure",    type=float, default=20000)
    parser.add_argument("--interactive", action="store_true",
                        help="Press Enter to trigger")
    parser.add_argument("--interval",    type=float, default=0.5,
                        help="Auto-trigger interval in seconds")
    parser.add_argument("--frames",      type=int,   default=20)
    parser.add_argument("--output",      default="triggered_frames")
    args = parser.parse_args()

    print("\n╔══════════════════════════════════════════╗")
    print("║  GigE Vision — Software Trigger           ║")
    print("╚══════════════════════════════════════════╝")

    cam = open_camera(args.index)
    try:
        setup_software_trigger(cam, args.exposure)
        if args.interactive:
            run_interactive(cam, args.output)
        else:
            run_interval(cam, args.interval, args.frames, args.output)
    finally:
        cam.MV_CC_CloseDevice()
        cam.MV_CC_DestroyHandle()
        print("\n  Camera closed.")


if __name__ == "__main__":
    main()
