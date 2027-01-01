# Measured validation — 2026-12-28

Source: repository commits and the [commissioning issue](https://github.com/aughey/family-archive-station/issues/1). Original captures and logs remain private on the Pi, outside Git. This report distinguishes working capture/file handling from hardware acceptance still requiring commissioning.

## Target actually available

Raspberry Pi 4 Model B Rev 1.1, 2 GB RAM, aarch64 Debian 13 / Raspberry Pi OS, kernel 6.12.75+rpt-rpi-v8, Picamera2 with IMX477 at 4056×3040. The only mounted storage was a 32 GB SD card; the planned SSD was **not available**. Camera lens focus was not calibrated, so these are throughput/file-integrity captures, not a document legibility test. No physical buttons are wired (confirmed by the operator).

DJI Mic Mini connected via Bluetooth HFP/mSBC. A process-specific ALSA configuration and user-local `pipewire-alsa` plugin exposed its source as `archive` to CPAL. The existing SDR audio configuration was preserved. The stream opened as 44,100 Hz mono signed 16-bit WAV; Bluetooth's native bandwidth is lower and PipeWire converts to the application rate. This does not make it a native 44.1 kHz microphone. See [audio device notes](audio-devices.md).

## Automated checks

- **Pi:** six Rust tests passed, including no-clobber evidence publication, concurrent JSON readers, boundary-exact WAV rotation, offset timestamps, explicitly split/marked gaps and button bounce/hold/overlap logic.
- **Pi:** ten Python tests passed, including concurrent HTTP JPEG decode via the preview symlink, old open descriptors surviving link replacement, 300 ms delayed writing with acquisition timestamps, queue saturation/drop accounting, write failure/orphan/partial-JSONL reporting, sequence allocation past preserved crash temporaries, config/storage refusal, graceful finalization, new-session allocation and independent collector/server operation.
- **Browser:** real live preview rendered, audio/camera metrics and low-storage/error warnings displayed, and reload recovered live status and preview while acquisition continued.
- **Build:** React/TypeScript/Vite production build passed. GitHub Actions runs Linux formatting, Rust tests, release build, Python tests and dashboard build. Windows additionally passed five Rust tests and the two portable Python tests; Linux-only checks are explicitly skipped there.

The process-independence test terminates only the test session's HTTP server and then its audio recorder; camera capture continues, and the launcher reports the early exits. The low-space test refuses startup at a mocked critical threshold; actual disk exhaustion and power-cut durability were not tested.

## Real audio

The first 130-second combined capture used a 128-block queue and reported one overflow episode: 31 blocks / 58,329 samples (about 1.32 s). The current default is a bounded 512-block queue. The repeat real microphone/camera/GPIO-read session reported **zero overflows, zero lost samples and zero device errors**:

| WAV | Samples | Duration | Sidecar gaps |
|---|---:|---:|---|
| 000001.wav | 2,646,000 | 60.000000 s | none |
| 000002.wav | 2,646,000 | 60.000000 s | none |
| 000003.wav | 432,740 | 9.812698 s | none |

All three headers open correctly; header counts, rates and sidecar durations agree. All 5,724,740 acquired samples were finalized. PCM was nonzero and the live level meter responded. Speech intelligibility, physical Bluetooth latency and continuity at the acoustic source were not independently assessed. Backend/virtual-source behavior may mask upstream Bluetooth problems, so disconnect/reconnect testing is still required.

## Real camera

Every successfully published frame retains the full 4056×3040 image at JPEG quality 95. A missing scheduled interval is reported separately from a selected frame rejected by the bounded writer queue. The configured cadence was **not sustained in all runs on this SD-card setup**.

| Run | Set fps | Selected / saved | Queue drops | Missed intervals | Saved-frame interval rate | Mean JPEG |
|---|---:|---:|---:|---:|---:|---:|
| Initial 100-frame run, compilation load | 2 | 100 / 100 | 0 | 16 | 1.767 fps | 2.600 MB |
| First combined 130 s session | 2 | 216 / 216 | 0 | 38 | 1.719 fps | 2.600 MB |
| Buffered combined session, inspection/test load | 2 | 212 / 212 | 0 | 46 | collector observed 1.628 fps | 2.595 MB |
| Updated copied-array worker, 100 selected frames | 5 | 100 / 60 | 40 | 29 | 2.434 fps | 2.603 MB |
| Updated worker, sensor streaming at 5 fps | 2 | 100 / 100 | 0 | 10 | 1.889 fps | 2.607 MB |

The 5 fps run took 27.319 s including initialization/drain, and observed selected-frame acquisition was 3.785 fps before queue drops. Its 60 published sidecar timestamps span 24.235 s. It is a failed 5 fps throughput target, with all losses visible. Ten fps was not tested and is not promised.

The follow-up 2 fps run had a 52.395 s saved-frame timestamp span and took 55.852 s including startup/drain. Sensor `FrameRate: 5` is independent of the still selection cadence. This improves overhead but does not eliminate SD-card scheduling stalls. No OS-wide tuning or existing-service shutdown was used to improve these numbers.

The inspector decoded every finalized image in both 100-saved-frame runs, the first combined session and the updated 5 fps run; it found matching dimensions/sidecars and reported no incomplete files or orphan evidence. Decoding is CPU intensive and should run after capture when benchmarking.

## Remaining acceptance work

1. Mount the actual SSD and repeat 100-frame benchmarks without compilation, inspection or unrelated test load. Measure sustainable cadence and disk growth; select a rate based on those results. On the current SD card, requested 5 fps is unsuitable.
2. Focus the manual lens and calibrate lighting/exposure before archiving actual documents.
3. Wire four active-low buttons after checking the chip/offset mapping. Real `/dev/gpiochip0` line access and released-state reads worked; physical bounce, press/release and overlapping transitions are untested.
4. Perform visible clap + microphone + button alignment with an operator. The 0.1–1 s target remains unverified; software timestamp tests do not establish physical alignment.
5. Test actual microphone removal/disconnection and source recovery behavior, runtime low-space exhaustion on a disposable filesystem, and optional durable mode under a controlled power-cut test if needed.
6. Confirm speech intelligibility and an entirely offline session on the Pi. Capture uses local files and localhost HTTP only, but the SSH network was intentionally left connected during remote validation.

The station reports `complete_with_errors` and launcher exit code 1 when capture errors occurred, even when shutdown drained correctly. File integrity and a clean stop do not imply that cadence/alignment requirements passed.

## Remote monitor follow-up

LAN access was added through `--bind` or configuration `monitor.bind`. The commissioned Pi profile uses `0.0.0.0`; the sample remains loopback-only. All eleven Python tests passed, including the exact wildcard listening address and a real HTTP response. A separate simulated session was accessed from the Windows development machine over the Pi's LAN address and `picam.local`: the dashboard, session status and complete latest JPEG each returned HTTP 200. No SSH tunnel was used. On that client, `hackrf` was an SSH alias and did not resolve as a browser hostname; using that exact short name requires a DNS or hosts-file mapping.

## External exFAT drive follow-up — 2026-12-29

The operator attached an external exFAT drive. Default symlink mode correctly refused startup before acquisition because that drive rejected symlink creation. Added explicit `--preview-mode copy` / `monitor.preview_mode: "copy"`, preserving immutable numbered files and replacing a complete regular preview atomically. The operator's selected configuration now uses copy mode; no reformatting, mount changes or existing-data deletion were performed.

All seventeen Python tests passed, including concurrent regular-preview replacement with an old descriptor held open and copy-mode session finalization. The actual exFAT mount passed startup no-overwrite rename and preview-replacement checks. An 18-second simulated acquisition on that drive finalized one valid WAV and eighteen 4056×3040 JPEGs with matching sidecars, zero reported drops/missed cadence and no inspector findings. Eight LAN preview reads returned complete JPEGs. A forced symlink-mode start on the same mount now exits with an actionable message and no traceback before recording begins.

This verifies file publication and capture pipeline operation on the new drive with simulated sources. It does not establish real-camera throughput or microphone behavior on that drive. The Bluetooth microphone was disconnected and a reconnect attempt timed out, so it needs an operator reconnection before live narration capture.

## Lossless PNG follow-up — 2026-12-29

The operator requested lossless archival images. New defaults and both deployed Pi profiles use full-resolution PNG encoded directly from the acquired 8-bit RGB pixels, with no JPEG intermediate. Older JPEG originals are preserved. The separate JPEG dashboard derivative is limited to a 1600-pixel bounding box by default and cannot alter archived pixels. Metadata identifies format, lossless encoding, RGB/8-bit depth and compression level. The inspector supports both JPEG and PNG, including mixed sessions.

All twenty Python tests passed. The new pixel test round-trips a detailed RGB pattern through PNG at compression levels 0, 1 and 9 and compares every source byte. It also verifies that generating a resized JPEG preview leaves those source pixels unchanged. A regression test verifies that final PNG and preview publication sequences agree. The production dashboard build and corresponding GitHub Actions passed.

Real IMX477 captures on the external exFAT drive measured:

| PNG setting | Requested fps | Selected / saved | Drops / missed cadence | Mean PNG | Elapsed including startup/drain |
|---|---:|---:|---:|---:|---:|
| Compression level 1 | 1 | 12 / 6 | 6 / 0 | 17.91 MB | 24.78 s |
| Compression level 0 | 1 | 12 / 8 | 4 / 0 | 37.01 MB | 19.88 s |
| Compression level 1 | 0.2 | 12 / 12 | 0 / 0 | 18.03 MB | 59.40 s |

All finalized images decoded at 4056×3040 with matching sidecars and no inspector findings. The successful 0.2 fps run spanned 53.583 s between archived acquisition timestamps (0.205 interval fps). Twelve frames is a bounded smoke test, not an all-day reliability result. At the tested scene's mean size, 0.2 fps uses about 13.0 decimal GB/hour for images, plus audio.

Profiling one acquired frame separately measured about 2.95 s for PNG level 1, 1.24 s for PNG level 0, and 0.58 s for the viewing preview. A buffered file write took under 0.1 s in that probe; that is not a durable disk-throughput benchmark. The drive was attached at USB 2 link speed during these tests. These measurements do not promise that changing ports will overcome the encoder's CPU cost.

To favor preserving lossless captures without queue drops, the sample and deployed Pi cadence is now 0.2 fps (one image every five seconds), with PNG level 1. The operator was offered a choice between a lower cadence and retaining 1 fps with reported drops; the conservative lower cadence was selected while awaiting a preference. `--fps` remains an explicit override. Hardware and scene changes require new throughput measurements. Existing originals were not rewritten or deleted.

## Native PNG performance follow-up — 2026-12-29

The native Rust PNG encoder, bounded concurrent writers, lower sensor streaming rate and independent preview worker supersede the conservative Pillow profile above. The sample now selects 1 fps, with two writers and sensor `FrameRate: 3`. The commissioned Pi profile selects the measured 1.25 fps rate. Both presets preserve input RGB bytes; raw sensor/DNG capture remains a separate future choice.

The real camera saved 100/100 images at 1.25 fps; a subsequent combined camera/simulated-audio run saved 153/153, with zero dropped frames, missed cadence or audio queue losses. The stop command drained the real native writer pipeline and finalized two full WAV segments plus a partial segment. Two fps failed with 34 dropped images from 120 selected acquisitions. The drive still negotiated 480 Mb/s after moving ports, with measured fsynced sequential writes of approximately 33 MB/s. See [the full performance report](performance.md) for settings, limitations and format tradeoffs. Earlier JPEG and Pillow results remain historical measurements.

All 25 Python tests passed on the Pi with the updated native sample profile. Isolated-checkout tests include both required audio/PNG binaries while omitting GPIO. Independent Pillow decoding verified both native PNG presets byte-for-byte against source RGB. The combined SSD session's inspector decoded all 153 images and checked all three WAVs/sidecars with no findings. The existing eight Rust tests and production dashboard build passed during native encoder integration.

## Focus calibration follow-up — 2026-12-29

Added a live focus score from variance of the signed four-neighbour Laplacian of a centered crop up to 512 × 512 original pixels. A preview overlay identifies the measured area; the browser shows the reading's frame/age and a resettable peak. Measurements use original pixels before preview resizing/JPEG encoding and run in the preview worker. The score is relative to the target, lighting, exposure/gain, motion and noise, not an absolute focus threshold.

All 28 Python tests passed on the Pi. Synthetic tests establish decreasing scores under progressive Gaussian blur, signed values without uint8 clipping, exclusion of edges outside the crop, and unchanged source bytes. An integration assertion ties the focus frame/timestamp to the published preview. A small timing probe on the Pi measured 18.6 ms per reading (best of three 20-call batches while capture was active); this is an isolated crop calculation, not a throughput benchmark. The production dashboard build passed. A bounded real-camera session with simulated audio displayed numeric readings, the crop overlay and a working peak reset over LAN, with zero frame drops/missed cadence. The test session was stopped cleanly; live microphone reception was not tested.

## Immediate monitor restart fix — 2026-12-29

The launcher previously checked the monitor port with a socket that did not enable address reuse. Old HTTP connections in `TIME_WAIT` therefore blocked preflight after shutdown even though no server was listening. The POSIX preflight now sets `SO_REUSEADDR`, matching the ordinary static HTTP server. A genuine occupied port produces an actionable startup error without a traceback or session allocation; startup does not stop the existing process.

All 29 Python tests passed on the Pi. The new end-to-end regression makes a real HTTP connection that the server actively closes, verifies that a plain no-reuse bind reproduces the old failure, and immediately starts another complete session on the same port. It also verifies that a second launcher is refused while the original server is alive, with no extra session allocated and the original process left running. The operator's subsequent real session was observed recording on port 8080 and was left running.


## Pending-page discard deployment (2026-12-31)

Deployed the pending-page discard update to `picam` (`hackrf` SSH alias), in
`/home/jha/family-archive-station`. Capture was stopped before deployment and
was left stopped afterward; the historical-session monitor on port 8081 was
left running. Nine installed source, test, contract and built-dashboard files
were verified against SHA-256 hashes. Previous files are backed up under
`local/before-pending-page-20261231T140020Z` on the Pi, with the deployment receipt
at `local/pending-page-deployment-receipt.json`.

All nine document/audio regression tests passed on the Pi, including the native
library configuration check. The simulated coordinator document/page test also
passed: requested captures and narration were retained, the trailing pending
pages disappeared at document change and shutdown, closed document page counts
excluded them, and finalized audio status matched saved recordings. This was a
simulated-source check, not a new physical camera/microphone acceptance run.
Existing archived sessions were not modified.
