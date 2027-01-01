// Test-only JavaScript: the application and media pipeline are Rust/WASM.
const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { mkdtempSync, writeFileSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { join, resolve, dirname, basename } = require('node:path');
const { chromium } = require('playwright');

let browser, fixtureDirectory;
const baseURL = process.env.CAPTURE_TEST_URL || 'http://127.0.0.1:3000/';

before(async () => {
  fixtureDirectory = mkdtempSync(join(tmpdir(), 'archive-media-test-'));
  // A steady calibration tone, not a recorded microphone or family archive asset.
  const rate = 48000, samples = rate * 2;
  const wav = Buffer.alloc(44 + samples * 2);
  wav.write('RIFF', 0); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(rate, 24); wav.writeUInt32LE(rate * 2, 28);
  wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
  wav.write('data', 36); wav.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i++) wav.writeInt16LE(Math.round(8192 * Math.sin(2 * Math.PI * 1000 * i / rate)), 44 + i * 2);
  const audioFile = join(fixtureDirectory, 'calibration.wav');
  writeFileSync(audioFile, wav);
  browser = await chromium.launch({ headless: true, args: [
    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
    `--use-file-for-fake-audio-capture=${audioFile}`,
  ] });
});

after(async () => {
  await browser?.close();
  if (fixtureDirectory) {
    const target = resolve(fixtureDirectory);
    assert.equal(dirname(target), resolve(tmpdir()));
    assert.ok(basename(target).startsWith('archive-media-test-'));
    rmSync(target, { recursive: true, force: true });
  }
});

async function pageForTest(t, setup) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [], remote = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('request', request => { if (!request.url().startsWith(new URL(baseURL).origin)) remote.push(request.url()); });
  await page.addInitScript(() => {
    const probe = window.mediaProbe = { requests: [], streams: [], contexts: [], speakerConnections: 0, scenario: 'normal', release: null };
    const OriginalContext = window.AudioContext;
    window.AudioContext = class extends OriginalContext {
      constructor(...args) { super(...args); probe.contexts.push(this); }
    };
    const connect = AudioNode.prototype.connect;
    AudioNode.prototype.connect = function(...args) {
      if (args[0] instanceof AudioDestinationNode) probe.speakerConnections++;
      return connect.apply(this, args);
    };
    const gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async constraints => {
      probe.requests.push(constraints);
      if (probe.scenario.endsWith('Error')) throw new DOMException('Synthetic test failure', probe.scenario);
      const stream = await gum(constraints);
      probe.streams.push(stream);
      if (probe.scenario === 'delayed') return new Promise(resolve => { probe.release = () => resolve(stream); });
      return stream;
    };
  });
  if (setup) await page.addInitScript(setup);
  t.after(async () => {
    await page.close();
    assert.deepEqual(errors, [], 'No runtime or console errors');
    assert.deepEqual(remote, [], 'No external network requests');
  });
  await page.goto(baseURL, { waitUntil: 'networkidle' });
  await page.getByRole('heading', { name: 'Capture station', exact: true }).waitFor();
  return page;
}

async function connect(page, size = '1080') {
  await page.locator('#resolution').selectOption(size);
  await page.locator('.primary').click();
  await page.getByText('Devices connected', { exact: true }).waitFor();
  await page.waitForFunction(() => document.querySelector('[data-testid="focus-score"]').textContent !== '—');
}

async function fullyReleased(page) {
  await page.waitForFunction(() => window.mediaProbe.streams.every(s => s.getTracks().every(t => t.readyState === 'ended')) && window.mediaProbe.contexts.every(c => c.state === 'closed'));
  assert.equal(await page.locator('video').evaluate(v => v.srcObject), null);
}

test('explicit permission, largest camera preview, real audio analysis, focus ROI, cleanup', async t => {
  const page = await pageForTest(t);
  assert.equal(await page.evaluate(() => window.mediaProbe.requests.length), 0);
  await connect(page, 'largest');
  await page.waitForFunction(() => Number(document.querySelector('[role="meter"]').getAttribute('aria-valuenow')) > -40);
  const video = await page.locator('video').evaluate(v => ({ width: v.videoWidth, height: v.videoHeight, time: v.currentTime, settings: v.srcObject.getVideoTracks()[0].getSettings() }));
  assert.equal(video.width, 3840); assert.equal(video.height, 2160);
  assert.equal(video.settings.frameRate, 15); assert.ok(video.time > 0);
  assert.equal(await page.locator('.focus-overlay rect').getAttribute('width'), '512');
  assert.equal(await page.locator('.focus-overlay rect').getAttribute('height'), '512');
  assert.equal(await page.evaluate(() => window.mediaProbe.speakerConnections), 0);
  await page.getByRole('button', { name: 'Disconnect devices', exact: true }).click();
  await fullyReleased(page);
  assert.equal(await page.getByTestId('focus-score').textContent(), '—');
});

test('selected devices and size/rate apply on reconnect and release the old resources', async t => {
  const page = await pageForTest(t);
  await connect(page);
  const ids = await page.locator('video').evaluate(async v => ({ camera: v.srcObject.getVideoTracks()[0].getSettings().deviceId, mic: (await navigator.mediaDevices.enumerateDevices()).find(d => d.kind === 'audioinput' && d.deviceId !== 'default').deviceId }));
  await page.locator('#camera-device').selectOption(ids.camera);
  await page.locator('#microphone-device').selectOption(ids.mic);
  await page.locator('#resolution').selectOption('custom');
  await page.getByLabel('Width', { exact: true }).fill('640');
  await page.getByLabel('Height', { exact: true }).fill('480');
  await page.locator('#frame-rate').fill('10');
  await page.locator('.primary').click();
  await page.waitForFunction(() => window.mediaProbe.streams.length === 2 && document.querySelector('video').videoWidth === 640 && document.querySelector('video').videoHeight === 480);
  const result = await page.evaluate(() => ({ request: window.mediaProbe.requests.at(-1), oldEnded: window.mediaProbe.streams[0].getTracks().every(t => t.readyState === 'ended'), oldClosed: window.mediaProbe.contexts[0].state, settings: document.querySelector('video').srcObject.getVideoTracks()[0].getSettings() }));
  assert.equal(result.request.video.deviceId.exact, ids.camera);
  assert.equal(result.request.audio.deviceId.exact, ids.mic);
  assert.equal(result.settings.frameRate, 10);
  assert.ok(result.oldEnded); assert.equal(result.oldClosed, 'closed');
  await page.waitForFunction(() => document.querySelector('.focus-overlay rect').getAttribute('height') === '480');
});

test('focus/exposure locks and manual values preserve negotiated video constraints', async t => {
  const page = await pageForTest(t);
  await connect(page);
  await page.getByRole('button', { name: 'Lock current focus', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#focusMode').value === 'manual');
  await page.waitForFunction(() => !document.querySelector('#focusDistance').matches(':disabled'));
  await page.locator('#focusDistance').evaluate(el => { el.value = '75'; el.dispatchEvent(new Event('change', { bubbles: true })); });
  await page.waitForFunction(() => document.querySelector('video').srcObject.getVideoTracks()[0].getSettings().focusDistance === 75);
  await page.getByRole('button', { name: 'Lock current exposure', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#exposureMode').value === 'manual');
  await page.waitForFunction(() => !document.querySelector('#exposureTime').matches(':disabled'));
  await page.locator('#exposureTime').evaluate(el => { el.value = '75'; el.dispatchEvent(new Event('change', { bubbles: true })); });
  await page.waitForFunction(() => document.querySelector('video').srcObject.getVideoTracks()[0].getSettings().exposureTime === 75);
  const settings = await page.locator('video').evaluate(v => v.srcObject.getVideoTracks()[0].getSettings());
  assert.equal(settings.focusMode, 'manual'); assert.equal(settings.focusDistance, 75);
  assert.equal(settings.width, 1920); assert.equal(settings.height, 1080); assert.equal(settings.frameRate, 15);
  assert.equal(await page.locator('.error-banner').isVisible(), false);
});

test('unsupported controls stay disabled while preview and focus continue', async t => {
  const page = await pageForTest(t, () => {
    const original = MediaStreamTrack.prototype.getCapabilities;
    MediaStreamTrack.prototype.getCapabilities = function() {
      const c = original.call(this);
      if (this.kind === 'video') for (const key of ['focusMode', 'focusDistance', 'exposureMode', 'exposureTime', 'exposureCompensation']) delete c[key];
      return c;
    };
  });
  await connect(page);
  assert.ok(await page.locator('#focusMode').isDisabled());
  assert.ok(await page.locator('#exposureMode').isDisabled());
  assert.ok(await page.getByRole('button', { name: 'Lock current focus', exact: true }).isDisabled());
  assert.ok(await page.getByRole('button', { name: 'Lock current exposure', exact: true }).isDisabled());
});

test('mode transitions and lock read current automatic values from a simulated driver', async t => {
  // Chromium's built-in fake camera advertises continuous modes but reports
  // manual mode even after applyConstraints. Extend only its mode readback;
  // native getUserMedia, numeric constraints, video and audio remain real APIs.
  const page = await pageForTest(t, () => {
    const settings = MediaStreamTrack.prototype.getSettings;
    const apply = MediaStreamTrack.prototype.applyConstraints;
    const modes = new WeakMap();
    MediaStreamTrack.prototype.getSettings = function() {
      return { ...settings.call(this), ...(modes.get(this) || {}) };
    };
    MediaStreamTrack.prototype.applyConstraints = async function(constraints) {
      await apply.call(this, constraints);
      const mode = modes.get(this) || {};
      for (const entry of constraints.advanced || []) for (const key of ['focusMode', 'exposureMode']) if (entry[key]) mode[key] = entry[key];
      modes.set(this, mode);
    };
  });
  await connect(page);
  await page.locator('#focusMode').selectOption('continuous');
  await page.waitForFunction(() => document.querySelector('#focusMode').value === 'continuous');
  assert.ok(await page.locator('#focusDistance').isDisabled());
  // Simulate automatic focus moving after the last UI refresh. Lock must read
  // the value at the click, not the original connection snapshot (50).
  await page.locator('video').evaluate(v => {
    const track = v.srcObject.getVideoTracks()[0], original = track.getSettings.bind(track);
    track.getSettings = () => ({ ...original(), focusDistance: 60 });
  });
  await page.getByRole('button', { name: 'Lock current focus', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#focusMode').value === 'manual');
  const constraints = await page.locator('video').evaluate(v => v.srcObject.getVideoTracks()[0].getConstraints());
  assert.equal(constraints.advanced[0].focusDistance, 60);
  await page.locator('#exposureMode').selectOption('continuous');
  await page.waitForFunction(() => document.querySelector('#exposureMode').value === 'continuous');
  assert.ok(await page.locator('#exposureTime').isDisabled());
  await page.getByRole('button', { name: 'Lock current exposure', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#exposureMode').value === 'manual');
});

test('a silently ignored control request is reported instead of claiming a lock', async t => {
  const page = await pageForTest(t, () => { MediaStreamTrack.prototype.applyConstraints = () => Promise.resolve(); });
  await connect(page);
  await page.locator('#focusMode').selectOption('continuous');
  await page.getByRole('alert').filter({ hasText: 'did not apply' }).waitFor();
  assert.equal(await page.locator('#focusMode').inputValue(), 'manual');
});

test('permission denial and missing/busy devices leave no live audio context', async t => {
  const page = await pageForTest(t);
  for (const [name, expected] of [['NotAllowedError', 'permission was denied'], ['NotFoundError', 'No matching'], ['NotReadableError', 'could not be opened'], ['OverconstrainedError', 'setting is unavailable']]) {
    await page.evaluate(name => { window.mediaProbe.scenario = name; }, name);
    await page.locator('.primary').click();
    await page.getByRole('alert').filter({ hasText: expected }).waitFor();
    await fullyReleased(page);
    assert.equal(await page.locator('.disconnect').isDisabled(), true);
  }
});

test('cancelled permission requests stop late streams without replacing a newer connection', async t => {
  const page = await pageForTest(t);
  await page.evaluate(() => { window.mediaProbe.scenario = 'delayed'; });
  await page.locator('.primary').click();
  await page.waitForFunction(() => window.mediaProbe.release !== null);
  await page.getByRole('button', { name: 'Cancel connection', exact: true }).click();
  await page.waitForFunction(() => window.mediaProbe.contexts[0].state === 'closed');
  await page.evaluate(() => { window.mediaProbe.scenario = 'normal'; });
  await connect(page);
  await page.evaluate(() => window.mediaProbe.release());
  await page.waitForFunction(() => window.mediaProbe.streams[0].getTracks().every(t => t.readyState === 'ended'));
  assert.ok(await page.locator('video').evaluate(v => v.srcObject.getTracks().every(t => t.readyState === 'live')));
});

test('device loss releases remaining tracks and audio graph; suspended audio can resume', async t => {
  const page = await pageForTest(t);
  await connect(page);
  await page.evaluate(() => window.mediaProbe.contexts[0].suspend());
  await page.getByRole('button', { name: 'Resume audio meter', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Resume audio meter', exact: true }).click();
  await page.waitForFunction(() => window.mediaProbe.contexts[0].state === 'running');
  await page.locator('video').evaluate(v => v.srcObject.getVideoTracks()[0].stop());
  await page.getByRole('alert').filter({ hasText: 'disconnected' }).waitFor();
  await fullyReleased(page);
  assert.equal(await page.getByTestId('focus-score').textContent(), '—');
});

test('setup failures release both tracks and audio context', async t => {
  const page = await pageForTest(t, () => { HTMLCanvasElement.prototype.getContext = () => null; });
  await page.locator('.primary').click();
  await page.getByRole('alert').filter({ hasText: 'Canvas 2D unavailable' }).waitFor();
  await fullyReleased(page);
});

test('invalid preferences preserve an active preview; leaving the page releases it', async t => {
  const page = await pageForTest(t);
  await connect(page);
  await page.locator('#frame-rate').fill('0');
  await page.locator('.primary').click();
  await page.getByRole('alert').filter({ hasText: 'frame rate from' }).waitFor();
  assert.ok(await page.locator('video').evaluate(v => v.srcObject.getTracks().every(t => t.readyState === 'live')));
  await page.evaluate(() => window.dispatchEvent(new Event('pagehide')));
  await fullyReleased(page);
});

test('desktop and mobile layouts keep live preview and meters inside a non-scrolling page', async t => {
  const page = await pageForTest(t);
  await connect(page);
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 320, height: 568 }, { width: 844, height: 390 }]) {
    await page.setViewportSize(viewport);
    for (const open of [true, false]) {
      if (await page.locator('#device-settings').isVisible() !== open) await page.locator('[aria-controls="device-settings"]').click();
      const fits = await page.evaluate(() => document.documentElement.scrollWidth === innerWidth && document.documentElement.scrollHeight === innerHeight && document.querySelector('footer').getBoundingClientRect().bottom <= innerHeight && document.querySelector('.preview').getBoundingClientRect().height > 20);
      assert.ok(fits, `${viewport.width}×${viewport.height}, settings ${open}`);
    }
  }
});
