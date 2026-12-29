# Pi 4 lossless capture measurements — 2026-12-29

The optimized profile saves full-resolution PNG originals directly from the IMX477 camera's processed RGB8 pixels. The tested 1.25 fps profile uses the native Rust encoder, `fast` preset, two writer workers, a three-frame queue, sensor `FrameRate: 3`, and separate 1280-pixel bilinear JPEG previews. The sample selects 1 fps for additional headroom. Scene complexity, exposure and other workloads can change throughput; these are bounded tests, not an all-day guarantee.

## Hardware and storage

Raspberry Pi 4, 2 GB RAM, 4056×3040 IMX477 camera, SanDisk 512 GB SSD on exFAT. The SSD reports UAS at **480 Mb/s**, even after the operator moved it to a blue USB 3 port. The 5000 Mb/s bus remains empty. The limiting cable/adapter component has not been identified. No drive was reformatted or existing capture deleted.

Three 256 MiB scratch-file trials measured 32.69–32.83 MB/s writes including `fsync`, and 36.06–36.20 MB/s reads after requesting cache eviction. This measures bounded sequential I/O, not sustained all-day or power-loss behavior. Camera sessions below use the ordinary `durable: false` setting. No CPU throttling was reported (`get_throttled=0x0`).

Reproduce bounded disk and camera tests with capture stopped:

```sh
python3 -m station.disk_benchmark --root /media/jha/A033/archive
python3 -m station.benchmark --root /media/jha/A033/archive --config config.local.json --fps 1.25 --frames 100
```

Benchmark inspection decodes all images after capture. Do not run inspection, builds or other camera sessions concurrently with timing tests. Captures and detailed logs stay on the private SSD; only measurements are published here.

## Changes and results

The previous Pillow path took about 2.95 seconds to encode a frame, plus 0.58 seconds for its preview. On the same full-size input, native PNG `fast` took 0.646 seconds (15.37 MB), and `fastest` 0.474 seconds (16.59 MB). Both decoded through Pillow with every RGB byte matching the input. This isolated CPU measurement is not the complete camera pipeline rate.

The new pipeline uses bounded concurrent writers, a separate latest-only preview worker, and less continuous sensor streaming. Archive and preview sequence counters remain monotonic when writers complete out of order. Superseded preview thumbnails are counted separately from lost originals. Preview failures cannot prevent original-image publication. Warm-up is reported separately from missed capture cadence.

| Actual camera profile | Requested fps | Selected / saved | Queue drops | Missed cadence | Mean PNG |
|---|---:|---:|---:|---:|---:|
| Previous Pillow level 1, single writer | 1 | 12 / 6 | 6 | 0 | 17.91 MB |
| Previous Pillow level 1, conservative cadence | 0.2 | 12 / 12 | 0 | 0 | 18.03 MB |
| Pillow RLE, 3 writers, default sensor streaming | 1 | 60 / 51 | 9 | 0 | 16.34 MB |
| Pillow RLE, 3 writers, sensor 3 fps | 1 | 60 / 57 | 3 | 2 | 12.18 MB |
| Native fast, 2 writers, sensor 3 fps | 1.25 | 100 / 100 | 0 | 3 startup warnings* | 13.49 MB |
| Native fast, 3 writers, sensor 5 fps | 2 | 120 / 86 | 34 | 0 | 13.77 MB |

All finalized images in these runs decoded successfully with matching sidecars and no inspector findings. The successful 100-frame native run spans 78.668 seconds between acquisition timestamps (1.258 interval fps), with 84.45 seconds including initialization and drain. Two fps is unsuitable: valid saved files do not make a dropped-frame benchmark pass. At 13.49 MB/frame, 1.25 fps consumes roughly 60.7 decimal GB/hour for images, plus audio.

*The earlier 1.25 fps test counted initialization as three missed opportunities before its first image. Cadence now starts at the first acquisition and records `startup_seconds` separately. Genuine later acquisition misses still count. A warm-up regression test verifies this behavior.

The parent process high-water mark in the 1.25 fps test was approximately 480 MB. Native subprocesses require additional memory. Linux child high-water statistics can include pre-exec inherited memory; the reported child metric is not a total simultaneous memory budget. Larger queues or more workers can worsen memory pressure without increasing throughput.

A follow-up combined run used the real camera and simulated mono audio because the Bluetooth microphone was disconnected. It finalized 153/153 full-resolution PNGs, two 60-second WAVs and a trailing partial WAV, with zero dropped images, missed cadence, audio overflows or lost samples. All 153 images decoded successfully and the WAV/sidecar inspector found no problems. Saved acquisition timestamps span 121.958 seconds (1.246 interval fps), with a mean PNG size of 13.43 MB. The scoped stop command drained the active writers and closed the LAN monitor; the launcher reported `complete`. The collector ran for 127.44 seconds including startup and drain. This verifies concurrent audio file writing, not microphone reception or speech quality. The monitor returned HTTP 200 from the Windows computer over the LAN during capture.

## Format choice

PNG preserves the current processed RGB8 frame without compression artifacts. Both native presets and all supported Pillow settings are lossless. Preview JPEG compression affects viewing only.

DNG is a promising archival-master option when preserving sensor data for future development matters. It retains raw data before the camera's image-processing pipeline, but requires later raw conversion and a separate capture implementation/benchmark. The current station does not capture DNG. See Raspberry Pi's [raw image explanation](https://www.raspberrypi.com/news/processing-raw-image-files-from-a-raspberry-pi-high-quality-camera/) and Picamera2's [DNG implementation](https://github.com/raspberrypi/picamera2/blob/main/picamera2/request.py).

Uncompressed RGB TIFF would contain approximately 37 MB/frame before metadata. At 1 fps that already exceeds this drive link's measured write rate. Lossless TIFF compression could change that tradeoff, but has not been benchmarked here. JPEG remains an explicit compatibility option with lossy compression; existing JPEG originals are preserved.

## Stop and restart

```sh
cd ~/family-archive-station
sh stop-session.sh --timeout 120
sh start-session.sh --root /media/jha/A033/archive --box BOX-001 --config config.local.json --no-gpio
```

The stop command drains this checkout's owned collectors and closes its monitor. It leaves unrelated services alone and does not force-kill writers. Each start creates a new session. Open [the LAN monitor](http://picam.local:8080) while capture is running.
