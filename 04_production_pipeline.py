"""
GigE Vision — Production Threaded Pipeline
===========================================
Separates acquisition from processing using a thread-safe queue.
The grab thread runs at full camera speed; the processing thread
does the heavy lifting (demosaic, inference, save) without stalling acquisition.

Architecture:
    Camera → GrabThread → queue(Frame) → ProcessThread → output

Usage:
    python 04_production_pipeline.py
    python 04_production_pipeline.py --fps 15 --maxq 16 --duration 10

Requirements:
    pip install numpy opencv-python
    MvCameraControl.py in same directory
"""

import argparse
import ctypes
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np
import cv2

try:
    import MvCameraControl as mvcam
except ImportError:
    print("[ERROR] MvCameraControl.py not found.")
    sys.exit(1)


def sdk_check(ret, msg):
    if ret != 0:
        raise RuntimeError(f"{msg}: 0x{ret:08X}")


# ── Frame dataclass ───────────────────────────────────────────────────────────

@dataclass
class Frame:
    index:     int
    timestamp: float          # time.perf_counter()
    image:     np.ndarray     # BGR uint8
    width:     int
    height:    int


# ── Camera lifecycle ──────────────────────────────────────────────────────────

def open_camera(index=0):
    dl = mvcam.MV_CC_DEVICE_INFO_LIST()
    sdk_check(mvcam.MvCamera.MV_CC_EnumDevices(
        mvcam.MV_GIGE_DEVICE | mvcam.MV_USB_DEVICE, dl), "Enum")
    if dl.nDeviceNum == 0:
        raise RuntimeError("No cameras found")
    cam = mvcam.MvCamera()
    sdk_check(cam.MV_CC_CreateHandle(dl.pDeviceInfo[index]), "CreateHandle")
    sdk_check(cam.MV_CC_OpenDevice(mvcam.MV_ACCESS_Exclusive, 0), "OpenDevice")
    return cam


def configure(cam, fps=25.0, exposure_us=20_000.0):
    sdk_check(cam.MV_CC_SetEnumValue("TriggerMode", 0), "TriggerMode=Off")
    sdk_check(cam.MV_CC_SetFloatValue("AcquisitionFrameRate", fps), "FPS")
    cam.MV_CC_SetEnumValue("GainAuto", 0)
    sdk_check(cam.MV_CC_SetFloatValue("ExposureTime", exposure_us), "ExposureTime")


# ── Grab thread ───────────────────────────────────────────────────────────────

class GrabThread(threading.Thread):
    """
    Dedicated acquisition thread.
    Copies SDK buffer immediately so FreeImageBuffer can be called ASAP.
    Puts Frame objects into the shared queue; drops frames if full.
    """

    def __init__(self, cam: mvcam.MvCamera, out_queue: queue.Queue,
                 stats: dict, stop_event: threading.Event):
        super().__init__(name="GrabThread", daemon=True)
        self.cam       = cam
        self.queue     = out_queue
        self.stats     = stats
        self.stop      = stop_event
        self.seen_codes = set()

    def run(self):
        cam = self.cam
        sdk_check(cam.MV_CC_StartGrabbing(), "StartGrabbing")
        idx = 0

        while not self.stop.is_set():
            stOut = mvcam.MV_FRAME_OUT()
            ret = cam.MV_CC_GetImageBuffer(stOut, 200)  # 200ms timeout
            if ret != 0:
                # 0x80000007 MV_E_NODATA: no frame yet, poll again.
                # 0x8000000B MV_E_ABNORMAL_IMAGE: incomplete frame (lost packets),
                # a network symptom: count it separately, never ignore it.
                if ret == 0x8000000B:
                    self.stats["incomplete"] += 1
                elif ret != 0x80000007:
                    self.stats["grab_errors"] += 1
                    if ret not in self.seen_codes:   # print each new code once
                        self.seen_codes.add(ret)
                        print(f"  [WARN] GetImageBuffer: 0x{ret & 0xFFFFFFFF:08X}")
                continue

            try:
                n = stOut.stFrameInfo.nFrameLen
                w = stOut.stFrameInfo.nWidth
                h = stOut.stFrameInfo.nHeight
                pf = stOut.stFrameInfo.enPixelType

                # Fast buffer copy
                raw = (ctypes.c_ubyte * n)()
                ctypes.memmove(raw, stOut.pBufAddr, n)
                arr = np.frombuffer(raw, dtype=np.uint8)

                # Demosaic (BayerBG8 assumed — adjust per camera)
                if pf == 0x01080001:   # Mono8
                    img = cv2.cvtColor(arr.reshape(h, w), cv2.COLOR_GRAY2BGR)
                else:                  # BayerBG8 default
                    img = cv2.cvtColor(arr.reshape(h, w), cv2.COLOR_BayerBG2BGR)

                frame = Frame(
                    index=idx, timestamp=time.perf_counter(),
                    image=img, width=w, height=h)

                try:
                    self.queue.put_nowait(frame)
                    self.stats["grabbed"] += 1
                except queue.Full:
                    self.stats["dropped"] += 1

                idx += 1

            finally:
                cam.MV_CC_FreeImageBuffer(stOut)

        cam.MV_CC_StopGrabbing()


# ── Process thread ────────────────────────────────────────────────────────────

class ProcessThread(threading.Thread):
    """
    Consumes Frame objects from the queue.
    Plug in your processing logic in _process().
    Default: saves every Nth frame + logs stats.
    """

    def __init__(self, in_queue: queue.Queue, stats: dict,
                 stop_event: threading.Event,
                 output_dir="pipeline_output", save_every=10):
        super().__init__(name="ProcessThread", daemon=True)
        self.queue      = in_queue
        self.stats      = stats
        self.stop       = stop_event
        self.output_dir = output_dir
        self.save_every = save_every
        os.makedirs(output_dir, exist_ok=True)

    def _process(self, frame: Frame):
        """Override or extend this with your actual processing."""
        # Example: check for black frame
        mean = float(frame.image.mean())
        if mean < 5.0:
            self.stats["black_frames"] += 1
            return

        # Save every Nth frame
        if frame.index % self.save_every == 0:
            path = os.path.join(self.output_dir, f"frame_{frame.index:06d}.png")
            cv2.imwrite(path, frame.image)
            self.stats["saved"] += 1

        self.stats["processed"] += 1

    def run(self):
        while not (self.stop.is_set() and self.queue.empty()):
            try:
                frame = self.queue.get(timeout=0.3)
                self._process(frame)
                self.queue.task_done()
            except queue.Empty:
                continue


# ── Stats printer ─────────────────────────────────────────────────────────────

def print_stats(stats: dict, interval_s: float = 2.0, stop: threading.Event = None):
    """Print live stats every interval_s seconds."""
    last = {k: 0 for k in stats}
    while stop and not stop.is_set():
        time.sleep(interval_s)
        grabbed   = stats["grabbed"]
        dropped   = stats["dropped"]
        processed = stats["processed"]
        saved     = stats["saved"]
        errors    = stats["grab_errors"]
        black     = stats["black_frames"]
        incompl   = stats["incomplete"]
        d_grabbed = grabbed - last["grabbed"]
        fps = d_grabbed / interval_s
        q_depth = stats.get("queue_depth", 0)
        print(f"  FPS={fps:5.1f}  grabbed={grabbed:6d}  "
              f"dropped={dropped:4d}  processed={processed:6d}  "
              f"saved={saved:4d}  black={black:3d}  incomplete={incompl:3d}  "
              f"errors={errors:3d}")
        last.update(stats)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Production GigE pipeline")
    parser.add_argument("--index",      type=int,   default=0)
    parser.add_argument("--fps",        type=float, default=25.0)
    parser.add_argument("--exposure",   type=float, default=20000)
    parser.add_argument("--maxq",       type=int,   default=16,
                        help="Max queue depth (frames held in RAM)")
    parser.add_argument("--duration",   type=float, default=10.0,
                        help="Run duration in seconds")
    parser.add_argument("--save-every", type=int,   default=10)
    parser.add_argument("--output",     default="pipeline_output")
    args = parser.parse_args()

    print("\n╔══════════════════════════════════════════╗")
    print("║  GigE Vision — Production Pipeline        ║")
    print("╚══════════════════════════════════════════╝")
    print(f"  FPS={args.fps}  exposure={args.exposure:.0f}µs  "
          f"queue={args.maxq}  duration={args.duration}s")

    stats = {
        "grabbed": 0, "dropped": 0, "processed": 0,
        "saved": 0, "grab_errors": 0, "black_frames": 0, "incomplete": 0,
    }
    frame_queue = queue.Queue(maxsize=args.maxq)
    stop_event  = threading.Event()

    cam = open_camera(args.index)
    try:
        configure(cam, args.fps, args.exposure)

        grab_t    = GrabThread(cam, frame_queue, stats, stop_event)
        process_t = ProcessThread(frame_queue, stats, stop_event,
                                  args.output, args.save_every)
        stats_t   = threading.Thread(
            target=print_stats, args=(stats, 2.0, stop_event), daemon=True)

        grab_t.start()
        process_t.start()
        stats_t.start()

        print(f"\n  Running for {args.duration} s …  Ctrl+C to stop early\n")
        time.sleep(args.duration)

    except KeyboardInterrupt:
        print("\n  Interrupted by user.")
    finally:
        stop_event.set()
        grab_t.join(timeout=3)
        process_t.join(timeout=3)

        cam.MV_CC_CloseDevice()
        cam.MV_CC_DestroyHandle()

        print(f"\n  ── Final stats ──────────────────────────")
        for k, v in stats.items():
            print(f"    {k:20s}: {v}")
        print(f"    frames saved to: {args.output}/\n")


if __name__ == "__main__":
    main()
