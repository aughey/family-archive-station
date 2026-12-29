# Family Archive acquisition station

Independent continuous audio and full-resolution camera recording for Raspberry Pi 4/5, with optional four-button GPIO capture. Files are the interface; UTC timestamps correlate evidence. A static React dashboard observes capture. No Internet, database, inference or application backend is needed during acquisition.

## Setup on 64-bit Raspberry Pi OS

Install the Pi OS packages below if missing. Picamera2 comes from the OS, not a separate pip camera stack. Rust stable and Node 22+ are build dependencies; Node is not used during acquisition.

```sh
sudo apt-get install python3-picamera2 python3-pil python3-numpy libasound2-dev pkg-config
git clone https://github.com/aughey/family-archive-station.git
cd family-archive-station
cargo build --release --locked
cd dashboard
npm ci
npm run build
cd ..
cp config.example.json config.local.json
```

If `alsa-sys` says `alsa.pc` is missing, install the development package (the ALSA runtime alone is insufficient):

```sh
sudo apt-get install libasound2-dev pkg-config
cargo build --release --locked
```

On the commissioned Pi, development files were unpacked under `~/archive-build-deps` without installing system packages. Configure that existing user-local dependency once per checkout:

```sh
python3 scripts/configure-local-alsa.py --prefix "$HOME/archive-build-deps"
cargo build --release --locked
```

The helper validates the headers and library, creates a relocated ALSA-only pkg-config record under ignored `local/build/`, and writes ignored `.cargo/config.toml`. Cargo then finds it in fresh shells without manual exports. Existing custom Cargo configuration is preserved; the helper refuses to replace it. An explicitly set `PKG_CONFIG_PATH` still takes precedence. This build configuration is separate from `local/audio-env.sh`, which selects the Bluetooth input at runtime. See [Cargo's project configuration](https://doc.rust-lang.org/cargo/reference/config.html#env).

Keep site configuration under `local/` instead if it contains private notes. The `local/`, `captures/`, and `sessions/` directories are ignored. Archive roots should live outside this repository. Do not force-add captures, logs or session files to Git.

## Configure and start

New captures archive full-resolution **PNG** files directly from the camera's 8-bit RGB pixels. There is no JPEG intermediate. This supersedes the original EPD's JPEG default. `camera.format` is `png` by default; legacy `jpeg` remains available for deliberate compatibility use. Existing JPEG captures are preserved and the inspector reads both formats, including mixed sessions.

The sample uses the native Rust PNG encoder (`camera.png_encoder: "rust"`, `png_preset: "fast"`), two bounded writer workers and 1 fps selection. Both native presets preserve every RGB byte; `fastest` trades larger files for less encoding work. The optional Pillow backend uses `png_compress_level` (0-9) and `png_strategy` (`default`, `rle`, `huffman`), which change size/CPU cost without changing pixels. Those Pillow settings do not affect the native encoder.

The dashboard uses a separate JPEG preview, bounded to 1280 pixels by default with bilinear resizing. A dedicated latest-only preview queue can skip outdated thumbnails without dropping archival images. Preview errors remain visible and do not stop original-image writes. Configure `monitor.preview_max_width`, `preview_resample` and `preview_jpeg_quality` for viewing only.

On the commissioned Pi 4, the optimized native pipeline saved 100/100 full-resolution PNGs at 1.25 fps without queue drops. Two fps exceeded throughput. The sample's 1 fps leaves some headroom; benchmark the actual scene and storage before increasing it. `camera.controls.FrameRate: 3` limits continuous sensor streaming independently of selected still cadence, reducing camera overhead. Adjust it if requesting a higher still rate. See [performance measurements and format choices](docs/performance.md).

PNG preserves the camera's processed 8-bit RGB output. DNG can retain raw sensor data for later development and is a possible future archival-master format; it is not implemented here. TIFF without compression would be about 37 MB per frame and exceeds the measured drive throughput at 1 fps. Existing originals are never converted or rewritten.

Audio and camera capture run by default; GPIO is disabled. Use `--no-gpio` to force audio/camera-only operation with an older configuration. This mode needs no GPIO device, chip mapping, GPIO binary or event log; the dashboard hides the buttons panel. When buttons are wired later, set `gpio.enabled` to `true` (or pass `--gpio`) and configure the chip/offsets before starting. `--simulate-gpio` explicitly enables simulated buttons; `--simulate` alone preserves the configured GPIO enablement.

### Focus calibration

The dashboard's **Focus calibration** panel shows variance of the signed four-neighbour Laplacian on a centered 512 × 512 native-resolution grayscale crop (smaller for smaller images). The green box marks the measured area. The score is calculated from the original RGB frame before JPEG compression or preview resizing. It updates with completed previews at the configured capture cadence; frame number, reading age and delayed/unavailable status remain visible.

Place a stationary, high-contrast printed pattern inside the box at the same height as the documents. Keep lighting and exposure/gain fixed, turn the lens focus ring slowly, and look for the highest score. Allow each reading to catch up after moving the ring. **Peak** holds the highest reading seen in this browser since opening the page or pressing **Reset peak**; it resets for a new session. Reset it after changing the target, lighting or exposure. This is a relative sharpness aid, not a universal pass/fail threshold; noise, motion and contrast affect the number. The [Laplacian is a second spatial derivative](https://docs.opencv.org/5.0/tutorials/imgproc/imgtrans/laplace_operator/laplace_operator.html); this implementation uses NumPy and does not require OpenCV. It runs in the preview worker and does not alter archival pixels.

For an audio/camera-only installation, `cargo build --release --locked -p audio-capture -p png-encode` builds the required Rust binaries. The camera collector uses Python/Picamera2 and the native PNG helper. Install `gpiod` and build `gpio-capture` only when adding physical buttons.

1. Set the system UTC clock plausibly (`date -u`); an offline Pi may need its clock set manually.
2. Verify the SSD is mounted (`findmnt /mnt/archive`, `df -h /mnt/archive`). The launcher checks free space, permissions, no-replace rename and the selected preview publication mode on that filesystem. It cannot distinguish an intentionally selected SD card from a forgotten SSD mount.
3. Check `rpicam-hello --list-cameras`, `arecord -l` and `arecord -L`. Set `audio.device` to an exact CPAL/ALSA device name, or use the default input. The recorder explicitly requests mono and the configured rate, accepts i16/u16/f32 device samples, and archives signed 16-bit PCM. Unsupported rates fail clearly; configure 48000 explicitly if needed.
4. **Optional GPIO only:** run `gpiodetect` and `gpioinfo -c gpiochip0` (adjust chip). Find the chip and line offsets for your pins. Set `gpio.chip` explicitly; the sample deliberately leaves it null. Pi 5 chip numbering differs from Pi 4. Offsets `[17,27,22,23]` correspond to BCM pins on a suitable Pi 4 chip, not physical header numbers. Connect each normally-open button between its input and ground, using 3.3 V logic only. Software enables pull-ups. Generic button IDs follow the configured offset array order.
5. Lens focus is manual. Use `camera.controls` for supported Picamera2 controls, e.g. `{"AeEnable": false, "ExposureTime": 10000, "AnalogueGain": 1.0, "AwbEnable": false, "ColourGains": [1.5,1.5]}`. Effective acquisition metadata is recorded. Start a calibration session, adjust focus/lighting and test the microphone before opening a box. Test physical buttons too if GPIO is enabled.

```sh
sh start-session.sh --root /mnt/archive --box BOX-001 --config config.local.json
```

Open <http://127.0.0.1:8080> on the Pi. Over SSH use `ssh -L 8080:127.0.0.1:8080 user@pi` and that same local URL. The ordinary Python static server defaults to localhost, serves `monitor/`, and intentionally follows the latest-image symlink. No write endpoints exist. Camera and audio status identify simulated sources plainly.

For direct access from another computer, enable LAN binding:

```sh
sh start-session.sh --root /mnt/archive --box BOX-001 --config config.local.json --bind 0.0.0.0
```

Then open `http://<pi-network-name>:8080` (on the commissioned Pi, <http://picam.local:8080>), or use its LAN IP address. An SSH `Host hackrf` alias does not create a browser/DNS hostname. To use `http://hackrf:8080`, add a DNS or client hosts-file entry mapping `hackrf` to the Pi's LAN address.

To persist LAN binding, set `"monitor": {"bind": "0.0.0.0"}` in the selected configuration file. `--bind` overrides that setting. The sample configuration remains localhost-only. LAN mode makes the read-only monitor, including its live document preview, available to computers that can reach the Pi; it adds no authentication or capture controls.

Ctrl+C in the launcher stops its own children, drains camera/audio queues, finalizes the partial WAV, flushes GPIO events and updates session outcome. The monitor server exits afterward. A failed collector does not stop the others; its status/error and process exit are reported. A clean shutdown with capture errors produces `complete_with_errors` and exit code 1; it does not claim a gap-free success. Critical free space stops all capture gracefully; queues may require additional headroom while draining. No existing captures are deleted. A stuck hardware operation may delay shutdown; inspect session-local logs rather than killing a writer unnecessarily.

To stop the station from another terminal, including leftover collectors from this checkout:

```sh
cd ~/family-archive-station
sh stop-session.sh
```

The stop command signals the launcher first so it can drain writes, then handles orphan collectors/monitor processes belonging to this checkout. It checks process identity before signaling and waits up to 30 seconds; use `--timeout 120` if queues need longer. It does not force-kill active writers.

Immediate restart on the same monitor port is supported on Linux even while old HTTP connections remain in `TIME_WAIT`. If a server is still listening, startup exits before allocating a session with an actionable `already in use` message. Stop the existing station with `sh stop-session.sh`, or select another monitor port with `--port 8081`. Startup never stops another server automatically.

Each start allocates a new sortable session under the box. Collector restarts are intended to use a new session. Audio/image numbering also skips existing evidence and numbered crash remnants. GPIO refuses an existing log rather than appending to a partial trailing line. Never run two instances of the same collector in one session.

## Hardware-free operation

```sh
sh start-session.sh --root /tmp/archive-demo --box TEST --simulate --duration 130
python3 -m station.inspect /tmp/archive-demo/TEST/session-YYYYMMDDTHHMMSSZ
```

Simulation generates silent PCM, synthetic full-resolution documents and independent button transitions. It exercises the same writers, metadata, queues and dashboard. Use `--simulate-audio` or `--simulate-gpio` for mixed hardware testing. The default minimum free space is 10 decimal GB and warning threshold 20 GB; lower these explicitly in a test configuration if needed. `--duration` is in seconds. The session metadata records simulation selection.

Independent collector commands (after creating a session via the launcher):

```sh
target/release/audio-capture --session "$SESSION" --simulate --duration 130
python3 -m station.camera --session "$SESSION" --simulate --max-frames 100
target/release/gpio-capture --session "$SESSION" --simulate --duration 10
```

The launcher owns ongoing free-space checks. Direct collector runs are useful for bounded tests but do not independently enforce the storage threshold.

## Evidence and recovery

### Browse session results

In the dashboard, select **Session results** to browse documents and their pages.
Each page shows its finalized camera frames, a link to each full-resolution original,
playable narration WAVs, and expandable raw document/page/image/audio metadata and
capture manifests. Pages without photographs remain listed. The inventory refreshes
every five seconds during capture; binaries appear once their JSON sidecars exist.

To reopen a completed session without starting capture, run from this checkout:

```sh
python3 -m station.monitor --session "/path/to/BOX-001/session-YYYYMMDDTHHMMSSZ" --port 8080
```

Open <http://127.0.0.1:8080/#results>. Build the dashboard first with
`cd dashboard` and `npm ci` / `npm run build`. The viewer uses this checkout's built
dashboard, including for older sessions, and reads the selected session in place.
It does not modify captured evidence. Add `--bind 0.0.0.0` for LAN viewing. Stop the
viewer with Ctrl+C. Document/page browsing requires a document-workflow session;
older continuous captures have no document/page structure.

For exFAT drives, choose `--preview-mode copy`, or set `"preview_mode": "copy"` inside the configuration's `monitor` object. Legacy JPEG `symlink` mode requires symlink support; an incompatible drive is rejected **before recording starts** with an actionable message. Do not format a drive just to work around this error.

Copy mode publishes a complete regular `monitor/latest.jpg` through a unique temporary file and atomic replacement, after the original image and sidecar are finalized. PNG archives get a separately encoded JPEG derivative; legacy JPEG archives copy the finalized JPEG in this mode. It retains one extra preview and performs an additional preview write per image. Original images and WAVs keep the same immutable publication contract. Startup verifies no-overwrite rename and reading an old open preview across replacement on the selected filesystem; unsupported publication behavior still aborts. This checks live visibility, not power-loss durability. Symlink mode remains available for legacy JPEG archives on supporting Linux filesystems.

See [the EPD](archive-acquisition-epd.md) and [file contracts](docs/contracts.md). Numbered WAV/PNG/JPEG publication uses Linux `renameat2(RENAME_NOREPLACE)` from a unique same-directory temporary. Sidecars publish after binaries; only a binary with its finalized sidecar is complete. Status and the preview use atomic replacement. No unlink-then-relink preview window exists. Windows supports Rust writer simulation, with hard-link no-clobber publication; the full session launcher and concurrent replacement tests target Linux.

Set `durable: true` to fsync finalized files and containing directories, plus each flushed GPIO event. The default closes/flushes files for atomic visibility but does not guarantee survival of sudden power loss. Even durable mode does not make a binary and sidecar one transaction. In-progress audio, queued frames and buffered hardware samples can be lost on power failure.

`python3 -m station.inspect "$SESSION"` checks WAV sample counts/durations, PNG/JPEG format/decode/dimensions, orphan binaries/sidecars, preserved temporaries and GPIO sequences/trailing partial lines. It reports findings without modifying anything, including `image_formats` and `average_image_bytes`. Its finalized-image interval rate is calculated from published sidecars; the separate observed acquisition rate and drop/missed-cadence counters come from recorder status. Image decoding is CPU intensive: run inspection after capture when benchmarking. Recover crash remnants separately into new files; never reinterpret `.part` as automatically finalized evidence. The launcher preserves interrupted sessions and creates a fresh one on restart.

After clean stop, back up the **entire session** (including symlinks) to a separate local disk:

```sh
rsync -a -- "$SESSION/" "/media/backup/BOX-001/$(basename "$SESSION")/"
```

Inspect the backup before reusing storage. Captures may contain private records; this public repository contains software and synthetic test reports only.

## Verification

```sh
cargo test --workspace --locked
python3 -m unittest discover -s tests -v
cd dashboard && npm ci && npm run build
```

Linux tests stress concurrent atomic reads, HTTP symlink JPEG decoding, queue pressure, acquisition-before-write timestamps, no-overwrite publication, audio rotation and debounce including held and overlapping inputs. [Hardware smoke test](docs/hardware-smoke.md) covers physical alignment, sustainable cadence and device loss. [Validation report](docs/validation.md) records actual measured results and outstanding checks. CI performs build/contract tests on Linux.

The approximate correlation target is 0.1–1 second, using callback/handoff UTC timestamps, not a calibrated multi-device clock. Bluetooth introduces additional capture latency; measure physical alignment before relying on it. See [audio device setup](docs/audio-devices.md) for Bluetooth/ALSA configuration. Camera 5/10 fps must be measured on the target Pi and storage. There is no automatic document interpretation or button meaning.

For a bounded camera-only benchmark (captures remain in the selected private root):

```sh
python3 -m station.benchmark --root /mnt/archive-tests --fps 2 --frames 100
python3 -m station.benchmark --root /mnt/archive-tests --fps 5 --frames 100
```

It inspects every finalized image and writes a local `benchmark.json`. Selected frames that exceed encoding/storage throughput are explicitly dropped and counted; a benchmark with drops or missed cadence is marked `complete_with_errors`. A valid-file report alone does not mean the requested cadence was sustained.
