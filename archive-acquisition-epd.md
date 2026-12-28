# Engineering Project Description (EPD)
## Family Archive — Multimodal Acquisition Station
**Revision:** 1.0  
**Purpose:** Self-contained implementation brief for a coding agent  
**Target:** Raspberry Pi 4 or 5 running 64-bit Raspberry Pi OS/Linux

### 1. Mission and scope

Build a local, reliable data acquisition system for digitizing boxes of historical family documents. An operator places documents, envelopes, photographs, checks, and other objects under an overhead camera, narrates their context aloud, and optionally presses any of four physical buttons. The system records all three sources simultaneously. Interpretation happens later.

The deliverable is a working acquisition station, not a document indexing system. The three independent collectors are:

1. **Audio recorder:** continuous microphone audio, segmented into WAV files.
2. **Image recorder:** continuous periodic full-resolution still images.
3. **Button recorder:** debounced GPIO button state changes.

A read-only React dashboard displays live operational feedback. A thin launch/stop script coordinates startup and shutdown; the collectors do not communicate with each other or depend on the dashboard.

**Core principles:** files are the interface; UTC acquisition timestamps correlate streams; preserve original evidence; defer semantics; keep the operator workflow frictionless; avoid unnecessary infrastructure.

### 2. Hardware and deployment assumptions

- Raspberry Pi 4 or 5 with the Raspberry Pi HQ camera (IMX477, 4056 × 3040), existing interchangeable lens, and controlled overhead mounting/lighting.
- USB microphone or other Linux-supported audio input.
- Four normally-open momentary arcade buttons, independently connected to GPIO, with common ground and pull-ups (active-low). Pin assignments are configurable; BCM 17, 27, 22, and 23 are example defaults, not mandatory.
- Approximately 1 TB local SSD; choose the output directory on its mounted filesystem.
- External display on the Pi, or a browser on the same machine.
- No Internet access, cloud credentials, network transfer, AI inference, or database is required for acquisition.
- GPIO is 3.3 V logic only. Verify wiring and pin numbering against the board. The exact audio device, lens, Pi model, and disk mount are not yet confirmed; make configuration explicit.

### 3. Architecture and implementation technology

```mermaid
flowchart LR
    Mic[Microphone] --> A[audio-capture]
    Camera[Pi HQ camera] --> I[image-capture]
    Buttons[Four GPIO buttons] --> G[gpio-capture]
    A --> Files[(Session directory)]
    I --> Files
    G --> Files
    A --> Status[Atomic JSON status]
    I --> Status
    G --> Status
    I --> Preview[Atomic latest.jpg symlink]
    Status --> UI[React browser dashboard]
    Preview --> UI
```

Recommended implementation:
- Audio and GPIO: Rust binaries, with a shared small Rust crate for file publication, configuration, timestamps, and status types. Use CPAL and a WAV writer such as hound; use a Linux GPIO character-device library such as gpiocdev (or an equivalent compatible with the installed libgpiod/kernel).
- Camera: use the Raspberry Pi-supported Picamera2/libcamera stack. A standalone Python 3/Picamera2 collector is the preferred pragmatic hardware adapter for the prototype; a Rust implementation is acceptable if native camera bindings are reliable. Keep its on-disk contract identical either way.
- Dashboard: React + TypeScript + Vite; build static assets. No Axum application server, WebSockets, service bus, Node runtime API, or custom HTTP backend.
- Launchers: simple shell scripts or an equally lightweight command-line launcher. Provide repeatable setup, startup, and shutdown instructions.

The agent may select compatible package versions based on the target Pi OS. Avoid changing system-wide packages unnecessarily. Keep capture-source interfaces separated from file writers so simulated acquisition can run without hardware.

### 4. Filesystem contract

Each acquisition run uses a new session directory within a physically labeled box. Use a unique, sortable session identifier, preferably UTC timestamp with collision suffix if needed. Example:

```text
/archive/
  BOX-001/
    session-20261228T193000Z/
      session.json
      audio/
        000001.wav
        000001.json
        000002.wav
        000002.json
      images/
        000001.jpg
        000001.json
        000002.jpg
        000002.json
      gpio/
        events.jsonl
      monitor/
        index.html
        assets/
        latest.jpg -> ../images/000002.jpg
        status/
          audio.json
          camera.json
          gpio.json
          session.json
```

All filenames in each stream have independent, monotonically increasing sequence numbers (starting at 1, zero-padded to at least six digits); do not derive relationships from matching sequence numbers. Use timestamps for cross-stream correlation.

The session launcher creates the folder layout and initial session metadata. Record session ID, box ID, UTC start time, chosen configuration (including hardware device settings and GPIO mapping), and available software version/build information. Optionally record operator notes. On clean stop, publish end time and final outcome. The monitoring directory contains only dashboard files and deliberately exposed status/preview data, not unrestricted access to the archive.

Store all timestamps as ISO 8601 UTC with millisecond precision, e.g. `2026-12-28T19:30:00.123Z`. Use the same Raspberry Pi system clock for all streams. Verify clock is set plausibly before starting. No sample-clock drift compensation, PTP, specialized synchronization service, or monotonic-to-UTC clock mapping is required. The working target is approximately 100 ms–1 s cross-stream alignment, not instrumentation-grade synchronization. Timestamp when data is acquired or handed off from the hardware acquisition loop, not when compression/file I/O finishes.

### 5. Atomic publication protocol

All collectors follow the same rules on a local Linux filesystem supporting symlinks and atomic rename (e.g. ext4). Verify these capabilities at startup; do not silently assume they work on a non-POSIX-formatted SSD.

- Write a new file to a uniquely named temporary path in the same destination directory; close it, then rename to its final path. Do not expose partially written final images or WAV files. Never overwrite an existing numbered acquisition file; allocate a fresh sequence/session on restart.
- Write each JSON sidecar using temporary-file-plus-rename. Publish the binary file first and sidecar second; a finalized sidecar indicates the corresponding binary is published. Readers treat an orphan binary without its sidecar as incomplete, report it, and never silently discard it.
- Update each collector's mutable status file in its own temporary file, then atomically rename over the previous status file. One writer owns each status file.
- After a camera image and its sidecar have both been published, create a temporary symlink in the monitor directory, then atomically rename it over `latest.jpg`. Never unlink the existing link as the first step. Relative symlink targets must resolve from the monitor directory. Keep temporary names unique, and clean up stale temporaries safely.
- The link always refers to a complete, immutable image. A reader holding an open file descriptor can finish reading the prior image even as the link updates.
- A rename provides atomic visibility, not guaranteed power-loss durability. Flush and close buffers on normal segment completion; provide a documented optional durable mode using file/directory sync if useful. Do not claim an unsynced write is power-loss safe.
- No file locks, shared mutable databases, or IPC are needed. Related files are not a multi-file atomic transaction; the sidecar publication rule defines completeness.

Example symlink publication (pseudocode):

```text
write images/000042.jpg.part -> close -> rename to images/000042.jpg
write images/000042.json.part -> close -> rename to images/000042.json
create monitor/.latest.<unique>.tmp -> ../images/000042.jpg
rename monitor/.latest.<unique>.tmp -> monitor/latest.jpg
```

### 6. Audio recorder — audio-capture

**Purpose:** Record an uninterrupted narration stream, independently of the camera and buttons.

- Default format: uncompressed PCM WAV, 44,100 Hz, signed 16-bit, mono. Default segment length: 60 seconds.
- Device, sample rate and segment duration are configurable. Select a compatible input format explicitly; if 44.1 kHz is unavailable, report and permit explicit 48 kHz configuration rather than silently mislabeling data.
- Use a continuously running input callback, copying incoming blocks into a bounded queue for a dedicated WAV-writing worker. Do not perform disk I/O or blocking work in the audio callback.
- Rotate on sample boundaries without restarting the audio stream or introducing artificial silence. Full segments contain approximately 60 seconds of samples (exactly 2,646,000 samples at 44.1 kHz in normal operation); final partial segments are valid WAVs.
- Timestamp the first acquired sample of each segment using UTC, accounting for the offset within the incoming block if the segment boundary occurs inside it. Backend timestamps may be used where supported; callback arrival is an acceptable approximation for the stated accuracy target. Re-anchor each file independently; do not extrapolate absolute time from the first sample of an eight-hour stream.
- Finalize the WAV header before publication. Audio overflow, device loss, or writer errors must be visible and recorded. If samples are lost, explicitly mark the discontinuity; do not disguise it as continuous acquisition.
- No silence detection, VAD, ASR, encoding to MP3, or transcription during capture. Later analysis can assemble overlapping transcription windows across adjacent files, offsetting ASR results by each segment's recorded start time.

Sidecar example:

```json
{
  "sequence": 1,
  "filename": "000001.wav",
  "start_time": "2026-12-28T19:30:00.123Z",
  "sample_rate_hz": 44100,
  "channels": 1,
  "bits_per_sample": 16,
  "sample_count": 2646000,
  "duration_seconds": 60.0,
  "discontinuities": []
}
```

Status: active device, configured sample format, elapsed recording duration, samples/bytes acquired and finalized, segments finalized, current/last segment, recent peak audio level (dBFS, null when unavailable), overflow/discontinuity counters, state and last error. One-minute audio segments do not limit status updates; publish periodically while recording.

### 7. Image recorder — image-capture

**Purpose:** Continuously record full-resolution frames; **buttons must NOT trigger or suppress camera acquisition**. Button-based selection is a future analysis step.

- Configure the HQ camera at its full 4056 × 3040 sensor resolution; specify frame cadence independently of sensor streaming. Default capture output: 2 fps; offer configurable rates such as 1, 2, 5 and up to 10 fps when hardware throughput permits. Benchmark 5 fps on the actual Pi; do not promise 10 fps JPEG writing until tested.
- Keep the camera running continuously in one mode; avoid starting/stopping or changing sensor mode for every frame. Acquire a fresh frame at each selected cadence; do not repeatedly publish stale buffered frames.
- Capture timestamps at receipt in the acquisition thread, ideally with hardware acquisition metadata where available. Assign sequence numbers then.
- Transfer the captured pixels (or safely retained camera request) and metadata to a bounded encoding/writing queue. Release borrowed camera buffers promptly; disk I/O and JPEG encoding must not stall the camera acquisition loop. Use a dedicated worker to compress/write.
- Default output is a high-quality JPEG (quality approximately 95, configurable). Keep the full image frame; no automatic cropping, deskewing, segmentation, document recognition, or filtering.
- Support fixed exposure, gain, white balance and focus calibration where hardware permits. Camera parameters are configurable; manual lens focus is an operator action. Record effective settings when available.
- Publish every successfully selected continuous sample, regardless of whether a document is present or a button is pressed. The downstream workflow may eventually retain only a small subset. Do not delete original frames automatically.
- On queue saturation or hardware failure, increment/report dropped-frame counts and log a timestamped error; never silently conceal missing images. Where possible expose acquisition versus finalized counts separately and avoid unbounded memory growth.
- Use the latest symlink publication protocol above. A lower-resolution preview may be offered as an optional optimization, without modifying archived JPEGs.

Sidecar example:

```json
{
  "sequence": 42,
  "filename": "000042.jpg",
  "timestamp": "2026-12-28T19:30:12.432Z",
  "width": 4056,
  "height": 3040,
  "camera": "IMX477",
  "jpeg_quality": 95
}
```

Optional camera exposure/gain metadata is useful but not required for initial correlation. The only strictly necessary cross-stream metadata is the acquisition timestamp.

Status: camera state, dimensions, configured/observed acquisition rate, total frames acquired/finalized/dropped, bytes finalized, queue depth, latest image name and sequence, last acquisition time and error. The operator should see updates promptly, not wait for a new session.

**Capacity:** image storage is the dominant resource. At 2 MB per JPEG, 2 fps is 14.4 GB/hour, 5 fps is 36 GB/hour and 10 fps is 72 GB/hour (decimal units). Actual file sizes and throughput are scene- and hardware-dependent. Measure and report actual values.

### 8. Button recorder — gpio-capture

**Purpose:** Record raw operator events without assigning them meaning. All four buttons are generic IDs 1–4. They do not control acquisition, select images, categorize documents, or start/stop a session.

- Read four GPIO inputs configured for pull-up and active-low operation. Resolve the gpiochip and line offsets using the installed system's documented mapping; do not assume a particular gpiochip number works on both Pi 4 and Pi 5.
- Debounce each input independently (default 20 ms, configurable). Use a stable-state transition algorithm or supported kernel debounce. Emit only observed stable transitions; capture the UTC timestamp at the confirmed transition, not at file flush.
- Append one JSON object per line to `gpio/events.jsonl`, representing both pressed and released transitions. Maintain independent monotonically increasing event sequence numbers. Flush regularly so events are visible and safe from excessive buffered loss. If a crash leaves a partial trailing line, readers ignore/report that incomplete line; do not corrupt older events.
- Record initial stable button states in status; do not invent press events when a button is already held at startup.
- No hard-coded semantic interpretation, special button combinations, or long-press actions. Those may be inferred later from the timestamps and states.

Example JSONL:

```jsonl
{"sequence":1,"timestamp":"2026-12-28T19:30:12.432Z","button":1,"event":"pressed"}
{"sequence":2,"timestamp":"2026-12-28T19:30:12.684Z","button":1,"event":"released"}
{"sequence":3,"timestamp":"2026-12-28T19:30:15.123Z","button":3,"event":"pressed"}
```

Status: current state of each input, per-button press/release counts, last transition time, most recent event, total event count, and last error. Publish on events plus periodically so the UI can detect a stalled or disconnected recorder. Counts are essential because a press and release can both occur between dashboard polls.

### 9. Common status interface

Publish each collector's own JSON status in `monitor/status/`, atomically. Initial state and shutdown state should be published. Default update rate: 4 Hz (250 ms), configurable; a slower rate (e.g. 1 Hz) is acceptable for resource-heavy devices if documented. Updates are small; do not duplicate audio or image data in JSON.

Common fields (per-collector fields listed in sections above):

```json
{
  "schema_version": 1,
  "collector": "camera",
  "session_id": "session-20261228T193000Z",
  "state": "recording",
  "started_at": "2026-12-28T19:30:00.000Z",
  "updated_at": "2026-12-28T19:30:12.500Z",
  "bytes_finalized": 83886080,
  "error_count": 0,
  "last_error": null
}
```

Use consistent field names and documented types, including per-collector metrics; add a shared JSON schema or sample fixtures and TypeScript interfaces so the dashboard and collectors agree. States: `starting`, `recording`, `stopping`, `stopped`, `error`. A missing or stale status is detected by the UI and displayed as unavailable/stale, not falsely healthy. Do not compare status and preview as though they were one atomic transaction: momentary differences of a frame are acceptable.

Session status reports box/session ID, start time, free bytes on the archive filesystem, and optionally process exit information. The launcher can maintain this status; it need not be a persistent custom server.

### 10. React monitoring dashboard (static)

Build a responsive, high-contrast, mostly full-screen read-only dashboard for operating the station with an external monitor. Use a simple layout prioritizing the current document image and operational state.

- Periodically fetch the three collector status JSON files and session status at approximately 4 Hz. Requests should not overlap; handle missing files, JSON errors, stalls, and collector restarts gracefully. Use `cache: "no-store"` and/or unique query parameters to avoid stale browser/HTTP caches.
- Poll `latest.jpg` at approximately 4 Hz, independently or when camera status indicates a new finalized frame. Display the most recent complete image in a contain-fit view. Prevent stale asynchronous responses from overwriting newer display state; avoid overlapping downloads, revoke old blob URLs if using blob URLs, and retain the last good image when a new request temporarily fails.
- Show box/session identifier and elapsed record time, camera preview and latest image number/time, observed/configured FPS, frames acquired/finalized/dropped, audio level, elapsed audio and completed WAV segments, four button states and individual press counts, free SSD space, and healthy/stale/error indicators per collector.
- For buttons, highlight a new press count for a short time even if the actual switch is already released.
- Show obvious warnings for inactive/stale collectors, capture errors, or low free space. No decorative controls or fake success indicators.
- Use status timestamps to detect stale data (e.g. no update for 2–3 seconds during recording, configurable).
- Display waiting/initialization states before any frame is available.
- Read-only: no write APIs, remote start/stop, settings edits, or control-plane coupling. The dashboard must not be necessary for capture to succeed. Reloading or crashing the browser must not interfere with recording.

**Static serving only:** normal browsers cannot freely poll arbitrary local filesystem files from a web app, and file:// behavior is inconsistent. Serve the built React application and known files via an ordinary static HTTP file server bound to localhost. For a prototype, a command such as the following is sufficient:

```sh
python3 -m http.server 8080 --bind 127.0.0.1 --directory "$SESSION/monitor"
```

Use a static server that allows the intentional latest-image symlink (Python's SimpleHTTP handler follows symlinks); verify it with a smoke test. Do not expose the server to a LAN or Internet by default. No custom API server, middleware, dynamic backend, or messaging infrastructure is required. Use relative, same-origin URLs in React and deploy the Vite build into the session's monitor directory. A file:// solution is NOT required.

### 11. Session operation and failure modes

Provide a single documented launch command or script with explicit settings, e.g.:

```sh
./start-session.sh --root /mnt/archive --box BOX-001 --fps 2
```

The launcher should create a fresh session, verify output path/permissions/storage, validate hardware/configuration, publish session metadata, start all three collectors and static monitor, and make the dashboard URL available. Display readiness or failure for every collector. Allow a calibration preview using the camera controls or dashboard before processing the physical box; test microphone level and all four buttons.

Provide a clear stop mechanism (e.g., Ctrl+C to the launcher) that signals each collector to stop accepting new data, finalize queued writes and partial WAV, flush event logs, publish final status, and exit without killing active file writers unnecessarily. Stop only owned child processes. On restart, create a new session rather than overwrite data from an interrupted one. An unclean session may be inspected and recovered; preserve .part files and flag orphan/incomplete records rather than assuming they are final.

Set a configurable minimum-free-space threshold (e.g. 10 GB) with warning before reaching it; stop acquisition safely on critical storage exhaustion. Do not auto-delete prior captures. Record errors to stderr and a session-local per-process log or clear status. Do not silently resume a failed device stream as though no time gap occurred.

Provide a documented way to back up the session directory after stopping. Backups, archival checksums and sophisticated retention policies can be implemented externally; no automatic cloud uploads.

### 12. Privacy and non-goals

Historical records may contain account numbers, signatures, addresses and sensitive family information. All original captures stay local; the default monitor is localhost-only. Do not commit session data, recordings, credentials, or personal files to Git. Include appropriate .gitignore rules.

Explicitly excluded from this implementation:
- OCR, speech recognition/Whisper, silence detection, AI vision/segmentation, search, knowledge graphs, indexing, embeddings, or historical narratives.
- Automatic categorization, grouping, selection, deletion, or deduplication of photographs.
- Button meaning or control actions.
- Databases, custom API server, distributed synchronization, WebSockets, broker, or cloud service integration.
- Production-grade identity management, remote administration, or a polished consumer-facing product.

### 13. Deliverables and acceptance criteria

Deliver a runnable repository, not just architecture or pseudocode:

- Rust workspace with audio and GPIO collectors, common types/helpers; standalone Picamera2 collector or documented equivalent.
- Built React/Vite dashboard source and static build instructions.
- Sample configuration, reproducible dependency/build setup, target hardware wiring/configuration notes, launch/stop instructions and README.
- Machine-readable JSON contract examples, simulated hardware-free modes/fixtures where appropriate, automated tests and a documented actual-hardware smoke test.

Acceptance criteria:
1. Audio: record multiple consecutive 60-second segments plus a final partial file; WAV headers open correctly, sample counts and sidecar durations agree, and no artificial gap is introduced at normal boundaries.
2. Images: acquire at least 100 sequential full-resolution JPEGs at the configured sustainable cadence, with unique names and valid sidecars. Report measured elapsed time, achieved rate and drop count.
3. GPIO: exercise all four buttons including rapid presses, simulated bounce, held inputs and overlapping presses; exactly one debounced press/release event per valid transition, generic IDs only.
4. Timing: record a test with a visible/audible physical action and button press; verify approximate cross-stream alignment using timestamp metadata (target within 0.1–1 s; report actual measured performance). Verify timestamps are taken at acquisition/handoff even if file writing is intentionally delayed.
5. Atomic files: stress writer and reader concurrently; repeated status reads parse successfully, latest-image reads never decode partial files once initial publication succeeds, finalized sidecars refer to complete images/audio, and immutable numbered files are never overwritten.
6. Dashboard: updates preview and status approximately four times a second; indicators catch brief button presses by counts; handles missing/stale/error state and low free storage; no app-specific backend.
7. Independence: close/restart the browser, static server, or relevant monitor task; acquisition continues. Stop one collector and verify the others continue and the dashboard flags the missing stream.
8. Failure: simulate queue pressure, device failure and low disk space without hidden drops or data overwrite; verify clean stop finalizes partial audio and flushes events; an unclean restart does not destroy prior captures.
9. Local-only: system records and displays with no external network connection. No personal archive data in the repository.
10. Document limitations honestly: hardware unavailable to the coding agent means actual hardware throughput and GPIO behavior must be validated on the Pi, not claimed tested based solely on simulation.

### 14. Implementation guidance to the coding agent

Implement the complete end-to-end acquisition workflow in a single repository. Prefer the smallest reliable solution over speculative abstractions. Maintain separate acquisition and writing responsibilities; make file contracts explicit and test them first with simulated sources. Do not introduce components whose only purpose is to support future indexing.

Suggested build order:
1. Establish repository, file schemas, atomic publication helpers and test fixtures.
2. Implement audio, image and GPIO collectors with independent configurations and status.
3. Implement the static React dashboard against fixture files, then connect it to real collector output.
4. Add launcher, shutdown handling, storage checks and hardware setup documentation.
5. Run hardware-free tests; execute real-device benchmarks if hardware is available and report what remains to be verified.

Deliver the simplest working version that allows the operator to put an entire box under the camera, speak freely, press arbitrary buttons, observe the system's health, and later reconstruct the synchronized raw record solely from files.
