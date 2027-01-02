# Browser capture station

Rust + Leptos client-side single-page app, built with Trunk. The interface,
capture identities and focus calculation use Rust/WASM. Browser-native media
and storage APIs provide camera preview, page narration, three-frame capture
and an IndexedDB upload queue. The page fills the viewport without page scrolling;
settings scroll independently and overlay the preview on small screens. Images
and audio are saved locally. Network uploading is not configured and no
application backend is required.

This is a separate Cargo workspace so browser builds do not pull in the native
station's hardware dependencies. Its Cargo.lock is committed independently.

## Local development

Install Rust and the browser build tools if needed:

```sh
rustup target add wasm32-unknown-unknown
cargo install trunk --locked
```

From this directory:

```sh
trunk serve
```

Open http://localhost:3000. Trunk serves static assets and provides development
reload; application logic runs in the browser. The app fills the viewport
without requesting the browser's exclusive fullscreen mode.

## Live monitoring

1. Select a camera and microphone, or leave their system defaults selected.
   Device labels may be blank or unavailable until access is granted. Refresh
   devices to update the list; device-change events also refresh it.
2. Choose the preferred resolution and frame rate. **Largest available** requests
   large native video dimensions; 4K, 1080p and custom dimensions are also offered.
   These are preferences, not promises: the preview caption shows the actual
   negotiated size and frame rate. Camera modes, aspect ratio, browser limits
   and frame rate can affect the result. FPS shown is negotiated, not measured
   delivery throughput. Size/source changes take effect on Connect/Reconnect.
3. Click **Connect devices** and grant camera and microphone permission in the
   browser/OS prompt. This is the only operation that requests media access.
   Both a camera and a microphone are required for this prototype.
4. The video stays muted. Microphone PCM feeds an analyser with no speaker
   connection. The meter displays RMS and instantaneous peak in dBFS with a
   −60–0 dB display range; silence displays −∞. Echo cancellation, noise
   suppression and automatic gain are requested off, subject to browser support.
   Reported audio sample rate/channel count are in device information. If the
   browser suspends audio, use **Resume audio meter**.
5. The dashed rectangle marks the focus ROI: the center 512 × 512 pixels of the
   negotiated browser video, or smaller when the video is smaller. Pixels are
   copied 1:1 to a small offscreen canvas, converted to 8-bit luminance, and the
   population variance of the signed four-neighbour Laplacian is calculated in
   Rust. The boundary is excluded. This follows `station/focus.py`; browser video
   processing differs from the Pi sensor pipeline, so compare readings within
   the same setup rather than across devices. Aim for the highest reading with
   fixed target, lighting and exposure. Focus is sampled about every 300 ms;
   the audio meter updates about every 100 ms. Background tabs may be throttled.
6. Camera controls are enabled only for capabilities actually exposed by the
   track. Mode selectors offer the advertised values. Manual focus distance and
   exposure time use the device's numeric ranges/steps. Focus distance is shown
   in device-reported units; exposure time uses the API's 100 µs units. Exposure
   compensation is available in continuous/single-shot exposure modes.
   **Lock current focus/exposure** reads the current setting at the button press
   and requests that value in manual mode. These buttons require both manual
   support and a reported current value. Applying a control preserves the size,
   rate and other existing control constraints, then reads back the actual result.
   Ignored requests are reported. Missing readback is explicitly unverified.
7. **Disconnect devices** finishes an active capture session, stops every track,
   and closes the monitoring audio graph/timers. Page recordings flush asynchronously
   to local storage; wait for the session-saved status before leaving the page.
   Reconnect releases the old devices before opening the requested ones.
   Cancellation invalidates an in-flight permission request: if a stream arrives
   later, its tracks are stopped without replacing a newer connection. A pending
   browser permission prompt may need to be dismissed separately. Device loss
   stops the remaining tracks and reports an error. Leaving the page stops the
   session. Abrupt navigation cannot guarantee the final asynchronous write;
   periodic audio checkpoints support recovery on the next session start.

Camera controls depend on browser, driver and hardware. Unsupported controls stay
disabled; the app cannot force a camera's autofocus or autoexposure to lock when
those capabilities are absent. Device information includes raw track settings
and capabilities for local diagnosis. Source settings are stored with each page
for provenance. Device data is not transmitted.

## Collection and page capture

Connect devices, enter a container label such as `box1-folder3`, `box1/folder3`
or `box1.folder3`, and choose **Start collection**. The name is one literal label,
not a filesystem path or enforced box/folder hierarchy. Reusing a label reuses its
local container identity; every capture session receives a new UUID. Document 1,
page 1 opens automatically and starts its own microphone recording.

| Keypad / button | Action |
| --- | --- |
| **0** | Start the next numbered document at page 1 and clear the current thumbnail strip. Previous documents stay saved locally. |
| **1** | Capture the page in landscape orientation, then narrate the next numbered page. |
| **2** | Capture the page in portrait orientation, then narrate the next numbered page. |

Digit-row 0/1/2 also work. Held keys do not repeat. Input/select/editable fields
ignore capture shortcuts, including when Num Lock changes the keypad key label.
On-screen buttons provide the same actions. Document/page names require no typing.

Capture keeps the latest presented frame before the trigger and the next two
distinct presented frames, at the negotiated video resolution. Original captures
are lossless PNGs; JPEG is used only for the small middle-frame thumbnail. Default
rotation is 0° landscape and 90° clockwise portrait after normalizing a portrait
camera feed to landscape (90° counterclockwise). Thus an already-portrait source
stays portrait for the default portrait capture. Choose 180° landscape or
90° counterclockwise portrait in settings before a session for another mount.
All three frames share the rotation. Browser presentation can skip camera frames;
metadata retains presented-frame IDs, timing and warnings rather than claiming
sensor-perfect adjacency. Missing frames produce an explicitly incomplete local
page, never duplicated stand-ins or a complete upload-queue entry.

Audio uses a separate MediaRecorder instance for each page on the same open
microphone track. Browser-supported Opus WebM/Ogg or MP4 is retained with its exact
MIME type. The next recorder starts at the trigger before the old one is stopped;
these are browser encoder boundaries, not calibrated sample-accurate cuts, and
may overlap slightly or have device/encoder latency. Start/stop request times,
start-event time and audio chunk delivery/timecode metadata are retained. Narration
on a page that ends without a photo at **Finish session** is retained as a
narration-only page. **New document (0)** deliberately discards the unfinished
pending page and its recording/checkpoints. For example, after captures 1–3,
pressing 0 while narrating page 4 keeps pages 1–3 and drops page 4 entirely.
The next document starts at page 1 with a fresh recorder.

The thumbnail strip shows the current document's captured pages, their local/
upload status, narration links and **Delete** buttons. Deleting a page removes
its local image/audio assets and queued upload, retains an identity/metadata
tombstone, and never renumbers later pages or reuses the deleted number. Recapture
by appending a new page. Starting a document changes the strip, not stored history.
If a future uploader is actively uploading a page, deletion waits for it to finish;
deleting an uploaded local page does not issue a remote-delete operation.

**Finish session** flushes the current narration and pending captures. Keep the
tab open until it reports saved. PNG encoding is asynchronous; bounded pending
saves and a 256 MiB raw-frame budget apply backpressure to capture buttons. Local
save failures keep buffers in memory, block further acquisition, and expose
**Retry local saves**. Do not close that tab before a retry succeeds.

## Browser storage and uploader handoff

The IndexedDB database `family-archive-capture`, version 1, stores named containers,
sessions, documents, page metadata, image/audio Blob assets and an outbox. This is
browser-local storage rather than the small string-only `localStorage` API.
Completed pages become queued in the same transaction that finalizes their asset
references and audio. Assets include exact byte counts, MIME types and SHA-256s.
UTC timestamps and monotonic browser times tie input, video frames and narration
to fully qualified container/session/document/page identities.

No uploader runs yet. The local queue panel and footer show pending storage;
page badges also support `uploading`, `uploaded` and `failed` states written by a
future uploader. Local status polls read IndexedDB, never a network endpoint.
The [storage contract](../docs/browser-capture-storage.md) documents the outbox,
assets and deletion semantics for that process. Do not claim upload success until
the uploader has verified remote storage and saved its receipt.

Audio chunks checkpoint about once a second, subject to MediaRecorder scheduling.
When a new session acquires the origin-wide capture lease, abandoned draft pages
are recovered from completed checkpoints as incomplete evidence, with warnings;
they are not silently uploaded as complete. A second active capture tab is refused.
The final uncheckpointed audio tail and unfinished image encodes can be lost on a
browser crash. Successfully saved pages survive reloads, but clearing site data,
private browsing and browser eviction can remove local storage. Persistent storage
is requested where available; the UI reports whether it was granted.

Browser API references: [getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia),
[capabilities](https://developer.mozilla.org/en-US/docs/Web/API/MediaStreamTrack/getCapabilities),
[camera controls and units](https://www.w3.org/TR/image-capture/), and
[audio analysis](https://developer.mozilla.org/en-US/docs/Web/API/AnalyserNode/getFloatTimeDomainData).

## Static build

```sh
trunk build --release
```

Publish the contents of `dist/` to a static host. Relative asset URLs support
hosting under a subdirectory. There is one root screen and no route fallback
configuration is needed. JavaScript and WebAssembly must be enabled. Use HTTPS
in deployment for camera/microphone access; localhost supports local device
testing. Ordinary HTTP on a LAN address does not provide a secure context.

To preview the production build without development tooling:

```sh
python -m http.server 3000 --bind 127.0.0.1 --directory dist
```

## Automatic GitHub Pages deployment

Live app: **https://aughey.github.io/family-archive-station/**

The repository's [Pages workflow](../.github/workflows/pages.yml) follows the
`aughey/pota-radio` deployment pattern. Every push to `main` builds and tests the
client, then publishes only `capture-web/dist/` through GitHub Pages Actions.
Pull requests build/test without deploying. The workflow can also be run manually
from [Actions](https://github.com/aughey/family-archive-station/actions/workflows/pages.yml)
or using the GitHub CLI:

```sh
gh workflow run pages.yml --repo aughey/family-archive-station --ref main
```

Pages must use **GitHub Actions** as its publishing source in repository settings.
Deployment uses GitHub's built-in token and OIDC; no deployment secret or backend
is required. Rust dependencies are locked, Trunk is pinned to 0.22.2, and the
wasm-bindgen CLI version is read from the client's Cargo.lock. The workflow derives
the public base path from Pages metadata and runs the browser suite against the
production build mounted at that path before uploading it. Original captures,
private archive files, the rest of the checkout and test dependencies are not
included in the published site. HTTPS supports browser camera/microphone access;
each visitor still grants access to their own local devices.

To reproduce the repository-path build locally:

```sh
trunk build --release --locked --public-url /family-archive-station/
```

For a generic local preview at `/`, use the ordinary `trunk build --release`
command instead so the configured relative asset URLs are used.

## Checks

```sh
cargo fmt --check
cargo test --locked
cargo check --locked --target wasm32-unknown-unknown
trunk build --release
```

Browser integration tests use Node/Playwright as development tools only:

```sh
npm ci
npx playwright install chromium
```

Serve the release `dist/` as above, then in another terminal run:

```sh
npm run test:browser
```

The URL defaults to http://127.0.0.1:3000/; set `CAPTURE_TEST_URL` to override it.
Tests use Chromium's fake camera, a synthetic color target and a temporary audio
calibration tone. They do not open physical devices. Coverage includes full-resolution
three-frame capture, actual PNG rotation, playable per-page audio, local hashes and
queue commits, keypad/delete/new-document behavior, reload recovery, save failures,
uploader-state display, tab coordination, media controls and viewport overflow.
Chromium's fake camera reports a fixed manual mode despite advertising automatic
modes; a separate explicit driver adapter tests those mode transitions. Physical
device permissions, image fidelity, latency and real focus/exposure control
still require manual checks on the intended hardware/browser. The installed
Edge version ended its synthetic video track during local testing; the repeatable
suite uses Playwright's bundled Chromium.

`src/main.rs` mounts the app; `src/app.rs` and `src/capture_view.rs` own the controls;
`src/media.rs` owns live monitoring and device controls; `src/focus.rs` contains the
pure numerical algorithms. `src/capture.rs` defines capture identities and the
Rust controller. Its wasm-bindgen adapter `src/capture_io.js` owns browser-native
frame surfaces, MediaRecorder instances, IndexedDB transactions and object URLs.
Keeping native surfaces outside WASM avoids copying full-resolution RGBA frames
through WASM memory. Trunk/wasm-bindgen include the adapter as static JS assets;
there is no JavaScript build step for it. Future server functions will call a
separately deployed remote service.
