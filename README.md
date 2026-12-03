# GigE Vision Camera Setup — Python Scripts

Companion scripts for the book **GigE Vision Camera Setup: From Black Frame to Production Pipeline** by Federico Lucca.

Five ready-to-run Python scripts for Hikrobot GigE Vision cameras with the MVS SDK: a network pre-flight check, basic acquisition, software and hardware triggers, and a threaded production pipeline.

## Requirements

```
pip install numpy opencv-python
```

Copy `MvCameraControl.py`, `MvErrorDefine.py`, and `CameraParams_header.py`
from your MVS SDK installation into this directory.

**Developed and tested on:** Hikrobot MV-CS016-10GC · Zyxel XMG-105HP 2.5GbE ·
Windows 11 and Ubuntu 22.04 · MVS SDK 4.x · Python 3.10

---

## Scripts

| File | Purpose |
|------|---------|
| `01_network_check.py`       | Pre-flight: NIC MTU, socket buffers, camera ping, SDK check |
| `02_camera_acquire.py`      | Basic single/multi-frame acquisition, PNG save, warmup |
| `03_trigger_acquire.py`     | Software trigger — interactive or timed interval |
| `04_production_pipeline.py` | Threaded grab+process queue, live stats, frame drop and incomplete-frame detection |
| `05_hardware_trigger.py`    | Hardware trigger GPIO Line 0, latency benchmarking |

---

## Quickstart

```bash
# 1. Verify your network is ready
python 01_network_check.py --iface ens4 --subnet 192.168.100

# 2. List detected cameras
python 02_camera_acquire.py --list

# 3. Grab 5 test frames
python 02_camera_acquire.py --frames 5 --exposure 20000

# 4. Software trigger (interactive — press Enter to fire)
python 03_trigger_acquire.py --interactive

# 5. Production pipeline for 30 seconds at 25 fps
python 04_production_pipeline.py --fps 25 --duration 30 --save-every 5

# 6. Hardware trigger (10 pulses on Line0, rising edge)
python 05_hardware_trigger.py --line line0 --edge rising --frames 10

# 7. Print GPIO line info
python 05_hardware_trigger.py --gpio-info
```

---

## MVS SDK paths

**Windows:**
`C:\Program Files\MVS\Development\Samples\Python\`

**Ubuntu:**
`/opt/MVS/Development/Samples/Python/`

---

## Common issues

| Symptom | Fix |
|---------|-----|
| `No cameras found` | Run `01_network_check.py` first |
| Black frames | Check MTU 9000 on NIC, switch AND camera |
| Trigger change refused | Call `StopGrabbing` before changing trigger settings |
| High frame drops | Increase `rmem_max` to 67108864, reduce fps |
| Slow performance | Use `04_production_pipeline.py` — never process in grab thread |

---

## License

MIT — see `LICENSE`. Hikrobot, MVS and other product names are trademarks of their respective owners; this project is not affiliated with them.
