"""
GigE Vision — Basic Camera Acquisition
=======================================
Opens the first detected camera, configures basic parameters,
grabs N frames, and saves them as PNG.

Usage:
    python 02_camera_acquire.py
    python 02_camera_acquire.py --index 0 --frames 5 --exposure 20000
    python 02_camera_acquire.py --list

Requirements:
    pip install numpy opencv-python
    MvCameraControl.py in same directory (from MVS SDK)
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
    print("[ERROR] MvCameraControl.py not found — copy from MVS SDK samples.")
    sys.exit(1)


# ── Helpers ───────────────────────────────────────────────────────────────────

def check(ret: int, msg: str):
    """Raise on SDK error code."""
    if ret != 0:
        raise RuntimeError(f"{msg}: 0x{ret:08X}")


def list_cameras(verbose=True):
    """Enumerate all GigE + USB cameras and return device list."""
    device_list = mvcam.MV_CC_DEVICE_INFO_LIST()
    check(
        mvcam.MvCamera.MV_CC_EnumDevices(
            mvcam.MV_GIGE_DEVICE | mvcam.MV_USB_DEVICE, device_list),
        "EnumDevices")
    if verbose:
        print(f"\n  Found {device_list.nDeviceNum} camera(s)")
        for i in range(device_list.nDeviceNum):
            d = device_list.pDeviceInfo[i]
            layer = "GigE" if d.nTLayerType == mvcam.MV_GIGE_DEVICE else "USB"
            model = bytes(d.SpecialInfo.stGigEInfo.chModelName[:]).rstrip(b"\x00").decode()
            serial = bytes(d.SpecialInfo.stGigEInfo.chSerialNumber[:]).rstrip(b"\x00").decode()
            print(f"  [{i}] {layer}  model={model}  serial={serial}")
    return device_list


def open_camera(index: int = 0) -> mvcam.MvCamera:
    device_list = list_cameras(verbose=False)
    if device_list.nDeviceNum == 0:
        raise RuntimeError("No cameras found. Run 01_network_check.py first.")
    if index >= device_list.nDeviceNum:
        raise IndexError(f"Camera index {index} out of range (found {device_list.nDeviceNum})")
    cam = mvcam.MvCamera()
    check(cam.MV_CC_CreateHandle(device_list.pDeviceInfo[index]),
          "CreateHandle")
    check(cam.MV_CC_OpenDevice(mvcam.MV_ACCESS_Exclusive, 0),
          "OpenDevice")
    print(f"  Camera {index} opened.")
    return cam


def configure_camera(cam, exposure_us: float = 20_000.0, gain_db: float = 0.0):
    """Set exposure, gain, trigger off, pixel format."""
    # Trigger off (continuous)
    check(cam.MV_CC_SetEnumValue("TriggerMode", 0), "TriggerMode=Off")
    # Exposure
    check(cam.MV_CC_SetFloatValue("ExposureTime", exposure_us), "ExposureTime")
    # Gain
    cam.MV_CC_SetEnumValue("GainAuto", 0)   # GainAuto=Off — ignore error on some models
    cam.MV_CC_SetFloatValue("Gain", gain_db)
    print(f"  Configured: exposure={exposure_us:.0f} µs  gain={gain_db:.1f} dB  trigger=Off")


def buf_to_bgr(stOut) -> np.ndarray:
    """Convert SDK frame buffer to BGR numpy array."""
    n = stOut.stFrameInfo.nFrameLen
    w = stOut.stFrameInfo.nWidth
    h = stOut.stFrameInfo.nHeight
    pf = stOut.stFrameInfo.enPixelType

    # Copy buffer
    raw = (ctypes.c_ubyte * n)()
    ctypes.memmove(raw, stOut.pBufAddr, n)
    arr = np.frombuffer(raw, dtype=np.uint8)

    # Demosaic / convert
    BAYER_FORMATS = {
        0x01080009: cv2.COLOR_BayerBG2BGR,   # BayerBG8
        0x0108000A: cv2.COLOR_BayerGB2BGR,   # BayerGB8
        0x0108000B: cv2.COLOR_BayerRG2BGR,   # BayerRG8
        0x0108000C: cv2.COLOR_BayerGR2BGR,   # BayerGR8
    }
    if pf == 0x01080001:  # Mono8
        img = arr.reshape(h, w)
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif pf in BAYER_FORMATS:
        img = arr.reshape(h, w)
        return cv2.cvtColor(img, BAYER_FORMATS[pf])
    elif pf == 0x02180014:  # RGB8
        img = arr.reshape(h, w, 3)
        return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    else:
        # Fallback: try Mono8 layout
        print(f"  [WARN] Unknown pixel format 0x{pf:08X}, trying Mono8 layout")
        return arr.reshape(h, w) if arr.size == h * w else arr


def grab_frames(cam, n_frames: int = 5, timeout_ms: int = 2000,
                output_dir: str = "frames", skip_black: bool = True):
    """
    Grab n_frames from the camera.
    Skips initial frames to let auto-exposure converge.
    Saves each frame as PNG in output_dir.
    Returns list of numpy arrays.
    """
    os.makedirs(output_dir, exist_ok=True)
    WARMUP = 3  # discard first N frames (AE convergence)
    frames = []

    check(cam.MV_CC_StartGrabbing(), "StartGrabbing")
    print(f"\n  Grabbing {n_frames} frames (discarding {WARMUP} warmup)…")

    grabbed = 0
    saved   = 0
    t0 = time.perf_counter()

    while saved < n_frames:
        stOut = mvcam.MV_FRAME_OUT()
        ret = cam.MV_CC_GetImageBuffer(stOut, timeout_ms)
        if ret != 0:
            print(f"  [WARN] GetImageBuffer timeout/error 0x{ret:08X} — retrying")
            continue

        try:
            img = buf_to_bgr(stOut)
            grabbed += 1

            # Discard warmup frames
            if grabbed <= WARMUP:
                continue

            # Black frame check
            mean = float(img.mean())
            if skip_black and mean < 5.0:
                print(f"  [WARN] Frame {grabbed} is black (mean={mean:.2f}) — skipping")
                continue

            path = os.path.join(output_dir, f"frame_{saved:04d}.png")
            cv2.imwrite(path, img)
            frames.append(img)
            elapsed = time.perf_counter() - t0
            print(f"  Frame {saved:3d}/{n_frames}  size={img.shape[1]}x{img.shape[0]}"
                  f"  mean={mean:.1f}  → {path}")
            saved += 1

        finally:
            cam.MV_CC_FreeImageBuffer(stOut)

    cam.MV_CC_StopGrabbing()
    fps = saved / (time.perf_counter() - t0)
    print(f"\n  Done. {saved} frames saved to '{output_dir}/'  ({fps:.1f} fps effective)")
    return frames


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="GigE camera — basic acquisition")
    parser.add_argument("--index",    type=int,   default=0,     help="Camera index")
    parser.add_argument("--frames",   type=int,   default=5,     help="Frames to grab")
    parser.add_argument("--exposure", type=float, default=20000, help="Exposure µs")
    parser.add_argument("--gain",     type=float, default=0.0,   help="Gain dB")
    parser.add_argument("--output",   type=str,   default="frames")
    parser.add_argument("--list",     action="store_true",       help="List cameras and exit")
    args = parser.parse_args()

    print("\n╔══════════════════════════════════════════╗")
    print("║  GigE Vision — Basic Acquisition          ║")
    print("╚══════════════════════════════════════════╝")

    if args.list:
        list_cameras()
        return

    cam = open_camera(args.index)
    try:
        configure_camera(cam, args.exposure, args.gain)
        grab_frames(cam, args.frames, output_dir=args.output)
    finally:
        cam.MV_CC_CloseDevice()
        cam.MV_CC_DestroyHandle()
        print("  Camera closed.")


if __name__ == "__main__":
    main()
