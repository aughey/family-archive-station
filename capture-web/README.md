# Browser capture station

Rust + Leptos client-side single-page app, built with Trunk. Camera preview,
microphone monitoring, focus measurement and device controls run in Rust/WASM in
the browser. The page fills the viewport without page scrolling; the settings
panel scrolls independently and overlays the preview on small screens. Nothing
is recorded, persisted or uploaded. No application backend is required.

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
7. **Disconnect devices** stops every track and closes the audio graph/timers.
   Reconnect releases the old devices before opening the requested ones.
   Cancellation invalidates an in-flight permission request: if a stream arrives
   later, its tracks are stopped without replacing a newer connection. A pending
   browser permission prompt may need to be dismissed separately. Device loss
   stops the remaining tracks and reports an error. Leaving the page stops the
   session, including when the browser puts the page in its back/forward cache.

Camera controls depend on browser, driver and hardware. Unsupported controls stay
disabled; the app cannot force a camera's autofocus or autoexposure to lock when
those capabilities are absent. Device information includes raw track settings
and capabilities for local diagnosis. They are not transmitted or saved.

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
Tests use Chromium's fake camera and a temporary generated audio calibration
tone. They do not open physical devices. Coverage includes frame dimensions,
focus ROI, nonzero audio levels, manual controls/readback, permissions/errors,
reconnect, late cancellation, device loss, graph cleanup and viewport overflow.
Chromium's fake camera reports a fixed manual mode despite advertising automatic
modes; a separate explicit driver adapter tests those mode transitions. Physical
device permissions, image fidelity, latency and real focus/exposure control
still require manual checks on the intended hardware/browser. The installed
Edge version ended its synthetic video track during local testing; the repeatable
suite uses Playwright's bundled Chromium.

`src/main.rs` mounts the app; `src/app.rs` owns the controls; `src/media.rs` owns
media resources and browser API calls; `src/focus.rs` contains the pure numerical
algorithms. `web-sys` and `wasm-bindgen` provide DOM/media bindings, with Gloo
owning interval/listener cleanup. Extended camera capabilities use a small
reflective boundary because not every field is exposed by stable typed bindings.
Future recording/capture persistence belongs in the browser; future server
functions will call a separately deployed remote service.
