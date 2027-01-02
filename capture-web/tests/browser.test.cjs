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
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  const errors = [], remote = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('request', request => { if (new URL(request.url()).origin !== new URL(baseURL).origin) remote.push(request.url()); });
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
    await context.close();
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

async function captureSession(page, name = 'box1/folder.3', size = 'custom') {
  if (size === 'custom') {
    await page.locator('#resolution').selectOption('custom');
    await page.getByLabel('Width', { exact: true }).fill('640');
    await page.getByLabel('Height', { exact: true }).fill('480');
  }
  await connect(page, size);
  await page.locator('#collection-name').fill(name);
  await page.getByRole('button', { name: 'Start collection', exact: true }).click();
  await page.getByRole('button', { name: '1 Landscape', exact: true }).waitFor();
  await page.waitForFunction(() => !document.querySelector('.capture-actions button:nth-child(2)').disabled);
  // Give the first encoder enough samples to produce a complete audio segment.
  await page.waitForTimeout(350);
}

async function archive(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      const req = indexedDB.open('family-archive-capture', 1);
      req.onsuccess = () => resolve(req.result); req.onerror = () => reject(req.error);
    });
    try {
      const result = {};
      for (const name of ['containers', 'sessions', 'documents', 'pages', 'assets', 'outbox']) {
        result[name] = await new Promise((resolve, reject) => {
          const req = db.transaction(name).objectStore(name).getAll();
          req.onsuccess = () => resolve(req.result.map(value => {
            if (!value.blob) return value;
            const { blob, ...meta } = value;
            return { ...meta, blob_size: blob.size, blob_type: blob.type };
          }));
          req.onerror = () => reject(req.error);
        });
      }
      return result;
    } finally { db.close(); }
  });
}

async function savedPage(page, number) {
  await page.locator(`.page-card[data-page-id$="page-${String(number).padStart(6, '0')}"][data-status="ready"]`).waitFor();
}

async function finishSession(page) {
  await page.getByRole('button', { name: 'Finish session', exact: true }).click();
  await page.getByText('Session saved locally · uploads not configured', { exact: true }).waitFor();
}

test('named session starts at document/page one; three PNGs and playable page audio commit before queuing', async t => {
  const page = await pageForTest(t);
  await captureSession(page);
  assert.equal(await page.getByTestId('current-page').textContent(), 'Doc 1 · Page 1');
  await page.getByRole('button', { name: '1 Landscape', exact: true }).click();
  await savedPage(page, 1);
  assert.equal(await page.getByTestId('current-page').textContent(), 'Doc 1 · Page 2');
  let data = await archive(page);
  const captured = data.pages.find(p => p.status === 'ready');
  assert.equal(data.containers[0].name, 'box1/folder.3');
  assert.equal(captured.collection_name, 'box1/folder.3');
  assert.equal(captured.document_number, 1); assert.equal(captured.page_number, 1);
  assert.equal(captured.images.length, 3);
  assert.deepEqual(captured.images.map(i => i.frame_role), ['before', 'next', 'after']);
  assert.ok(captured.images[0].frame.observed_ms <= captured.trigger_ms);
  assert.ok(captured.images[1].frame.observed_ms > captured.trigger_ms);
  assert.ok(captured.images[2].frame.media_time_seconds > captured.images[1].frame.media_time_seconds);
  assert.equal(captured.images[0].width, 640); assert.equal(captured.images[0].height, 480);
  assert.ok(captured.source_reference.startsWith(data.containers[0].id + '/' + captured.session_id));
  assert.ok(captured.audio_seconds > 0);
  assert.equal(data.outbox.length, 1); assert.equal(data.outbox[0].state, 'queued');
  assert.ok(data.outbox[0].asset_ids.every(id => data.assets.some(a => a.id === id && /^[a-f0-9]{64}$/.test(a.sha256))));
  const audio = await page.evaluate(async id => {
    const db = await new Promise(r => { const q = indexedDB.open('family-archive-capture'); q.onsuccess = () => r(q.result); });
    const asset = await new Promise(r => { const q = db.transaction('assets').objectStore('assets').get(id + '/audio'); q.onsuccess = () => r(q.result); });
    db.close();
    const context = new OfflineAudioContext(1, 48000, 48000);
    const decoded = await context.decodeAudioData(await asset.blob.arrayBuffer());
    const digest = await crypto.subtle.digest('SHA-256', await asset.blob.arrayBuffer());
    return { duration: decoded.duration, hash: [...new Uint8Array(digest)].map(n => n.toString(16).padStart(2, '0')).join(''), expected: asset.sha256 };
  }, captured.id);
  assert.ok(audio.duration > 0.1); assert.equal(audio.hash, audio.expected);
  await finishSession(page);
  data = await archive(page);
  assert.equal(data.sessions[0].state, 'complete');
  assert.equal(data.pages.find(p => p.page_number === 2).status, 'narration_only');
  assert.ok(data.assets.filter(a => a.role === 'audio').every(a => a.blob_size > 0));
});

test('keypad captures, repeat suppression, deletion without renumbering, and new-document history', async t => {
  const page = await pageForTest(t);
  await captureSession(page, 'box-one.folder-three');
  await page.keyboard.down('Numpad1'); await page.keyboard.down('Numpad1'); await page.keyboard.up('Numpad1');
  await savedPage(page, 1);
  assert.equal(await page.getByTestId('current-page').textContent(), 'Doc 1 · Page 2');
  await page.waitForTimeout(250);
  await page.keyboard.press('Numpad2'); await savedPage(page, 2);
  const portrait = (await archive(page)).pages.find(p => p.page_number === 2);
  assert.equal(portrait.orientation, 'portrait'); assert.equal(portrait.rotation_degrees_clockwise, 90);
  assert.ok(portrait.images.every(i => i.width === 480 && i.height === 640));
  await page.getByRole('button', { name: 'Delete page 1', exact: true }).click();
  await page.waitForFunction(() => document.querySelectorAll('.page-card').length === 1);
  let data = await archive(page);
  assert.equal(data.pages.find(p => p.page_number === 1).status, 'deleted');
  assert.ok(data.assets.every(a => a.page_id !== data.pages.find(p => p.page_number === 1).id));
  assert.equal(await page.getByTestId('current-page').textContent(), 'Doc 1 · Page 3');
  await page.keyboard.press('Numpad1'); await savedPage(page, 3);
  assert.deepEqual((await archive(page)).pages.filter(p => p.status === 'ready').map(p => p.page_number), [2, 3]);
  await page.keyboard.press('Numpad0');
  await page.waitForFunction(() => document.querySelector('[data-testid="current-page"]').textContent === 'Doc 2 · Page 1');
  assert.equal(await page.locator('.page-card').count(), 0);
  data = await archive(page);
  assert.equal(data.pages.filter(p => p.document_number === 1 && p.status === 'ready').length, 2);
  await page.waitForTimeout(300);
  await page.keyboard.press('Numpad1'); await savedPage(page, 1);
  data = await archive(page);
  assert.equal(data.pages.filter(p => p.status === 'ready').length, 3);
  assert.equal(new Set(data.pages.map(p => p.id)).size, data.pages.length);
  await finishSession(page);
});

test('typing digits does not trigger acquisition', async t => {
  const page = await pageForTest(t);
  await captureSession(page);
  await page.evaluate(() => { const input = document.createElement('input'); input.id = 'test-editor'; document.body.append(input); input.focus(); });
  await page.keyboard.type('012');
  assert.equal(await page.getByTestId('current-page').textContent(), 'Doc 1 · Page 1');
  assert.equal(await page.locator('.page-card').count(), 0);
  await page.evaluate(() => document.querySelector('#test-editor').remove());
  await finishSession(page);
});

test('new document discards pending page four and all checkpoint audio while keeping captured pages one to three', async t => {
  const page = await pageForTest(t);
  await captureSession(page);
  for (const number of [1, 2, 3]) {
    await page.getByRole('button', { name: '1 Landscape', exact: true }).click();
    await savedPage(page, number);
    if (number < 3) await page.waitForTimeout(250);
  }
  assert.equal(await page.getByTestId('current-page').textContent(), 'Doc 1 · Page 4');
  let before;
  for (let attempt = 0; attempt < 60; attempt++) {
    before = await archive(page);
    if (before.assets.some(a => a.role === 'audio-chunk' && a.page_id.endsWith('page-000004'))) break;
    await page.waitForTimeout(100);
  }
  const pending = before.pages.find(p => p.document_number === 1 && p.page_number === 4);
  assert.ok(before.assets.some(a => a.role === 'audio-chunk' && a.page_id === pending.id), 'Pending narration was actually checkpointed');
  const originals = before.pages.filter(p => p.status === 'ready').map(p => ({ id: p.id, assets: p.assets }));
  await page.keyboard.press('Numpad0');
  await page.waitForFunction(() => document.querySelector('[data-testid="current-page"]').textContent === 'Doc 2 · Page 1');
  let after;
  for (let attempt = 0; attempt < 60; attempt++) {
    after = await archive(page);
    if (!after.pages.some(p => p.id === pending.id) && !after.assets.some(a => a.page_id === pending.id)) break;
    await page.waitForTimeout(100);
  }
  assert.equal(await page.locator('.page-card').count(), 0);
  assert.deepEqual(after.pages.filter(p => p.document_number === 1).map(p => p.page_number), [1, 2, 3]);
  assert.ok(after.assets.every(a => a.page_id !== pending.id));
  assert.ok(after.outbox.every(entry => entry.id !== pending.id));
  assert.deepEqual(after.pages.filter(p => p.document_number === 1).map(p => ({ id: p.id, assets: p.assets })), originals);
  await page.waitForTimeout(300);
  await page.getByRole('button', { name: '1 Landscape', exact: true }).click();
  await savedPage(page, 1);
  await finishSession(page);
  after = await archive(page);
  assert.ok(after.pages.every(p => p.id !== pending.id));
  assert.ok(after.assets.every(a => a.page_id !== pending.id));
  assert.ok(after.pages.some(p => p.document_number === 2 && p.page_number === 1 && p.status === 'ready'));
});

test('recovery removes a committed new-document discard marker instead of resurrecting its narration', async t => {
  const page = await pageForTest(t);
  await captureSession(page);
  await page.getByRole('button', { name: '1 Landscape', exact: true }).click(); await savedPage(page, 1);
  await finishSession(page);
  const data = await archive(page);
  const pending = data.pages.find(p => p.page_number === 2);
  await page.evaluate(async id => {
    const db = await new Promise(resolve => { const req = indexedDB.open('family-archive-capture'); req.onsuccess = () => resolve(req.result); });
    const value = await new Promise(resolve => { const req = db.transaction('pages').objectStore('pages').get(id); req.onsuccess = () => resolve(req.result); });
    await new Promise((resolve, reject) => {
      const tx = db.transaction(['pages', 'outbox'], 'readwrite');
      tx.objectStore('pages').put({ ...value, status: 'discard_pending', discard_reason: 'new-document' });
      tx.objectStore('outbox').delete(id);
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    });
    db.close();
  }, pending.id);
  await page.getByRole('button', { name: 'Start collection', exact: true }).click();
  await page.waitForFunction(() => !document.querySelector('.capture-actions button:nth-child(2)').disabled);
  const after = await archive(page);
  assert.ok(after.pages.every(p => p.id !== pending.id));
  assert.ok(after.assets.every(a => a.page_id !== pending.id));
  assert.ok(after.outbox.every(entry => entry.id !== pending.id));
  assert.ok(after.pages.some(p => p.document_number === 1 && p.page_number === 1 && p.status === 'ready'));
  await page.waitForTimeout(250); await finishSession(page);
});

test('lossless portrait rotation moves the source corners to the expected positions', async t => {
  const page = await pageForTest(t, () => {
    const gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async constraints => {
      const original = await gum(constraints);
      original.getVideoTracks().forEach(t => t.stop());
      const node = document.createElement('canvas'); node.width = 640; node.height = 480;
      const ctx = node.getContext('2d');
      function draw() {
        for (const [color,x,y] of [['red',0,0],['lime',320,0],['blue',0,240],['yellow',320,240]]) {
          ctx.fillStyle = color; ctx.fillRect(x,y,320,240);
        }
        requestAnimationFrame(draw);
      }
      draw();
      return new MediaStream([...node.captureStream(15).getVideoTracks(), ...original.getAudioTracks()]);
    };
  });
  await captureSession(page);
  await page.getByRole('button', { name: '2 Portrait', exact: true }).click(); await savedPage(page, 1);
  const corners = await page.evaluate(async () => {
    const db = await new Promise(r => { const q=indexedDB.open('family-archive-capture'); q.onsuccess=()=>r(q.result); });
    const assets=await new Promise(r=>{ const q=db.transaction('assets').objectStore('assets').getAll(); q.onsuccess=()=>r(q.result); }); db.close();
    const image=await createImageBitmap(assets.find(a=>a.role==='image'&&a.index===1).blob);
    const node=document.createElement('canvas'); node.width=image.width; node.height=image.height;
    const c=node.getContext('2d'); c.drawImage(image,0,0);
    return [[10,10],[image.width-10,10],[10,image.height-10],[image.width-10,image.height-10]].map(([x,y])=>[...c.getImageData(x,y,1,1).data].slice(0,3));
  });
  const expected = [[0,0,255],[255,0,0],[255,255,0],[0,255,0]];
  corners.forEach((color,i)=>color.forEach((value,j)=>assert.ok(Math.abs(value-expected[i][j])<8)));
  await finishSession(page);
});

test('a local write failure never marks that page queued and its retained buffers can be retried', async t => {
  const page = await pageForTest(t, () => {
    const put=IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put=function(value,...args) {
      if(window.failCaptureWrites && this.name==='assets' && value.role==='image') throw new DOMException('Synthetic quota failure','QuotaExceededError');
      return put.call(this,value,...args);
    };
  });
  await captureSession(page);
  await page.evaluate(()=>{window.failCaptureWrites=true});
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click();
  await page.locator('.page-card[data-status="local_save_failed"]').waitFor();
  await page.getByRole('alert').filter({hasText:'Local save failed'}).waitFor();
  let data=await archive(page); const requested=data.pages.find(p=>p.expected_images===3);
  assert.ok(data.outbox.every(p=>p.id!==requested.id));
  await page.waitForFunction(()=>document.querySelector('.capture-status').textContent.includes('Local save failed'));
  await page.evaluate(()=>{window.failCaptureWrites=false});
  await page.getByRole('button',{name:'Retry local saves',exact:true}).click();
  await savedPage(page,1);
  await page.getByText('Session saved locally · uploads not configured',{exact:true}).waitFor();
  data=await archive(page);
  assert.equal(data.pages.find(p=>p.id===requested.id).images.length,3);
  assert.ok(data.outbox.some(p=>p.id===requested.id));
});

test('missing post-trigger frames are retained as incomplete rather than duplicated or queued', async t => {
  const page=await pageForTest(t,()=>{
    const request=HTMLVideoElement.prototype.requestVideoFrameCallback;
    HTMLVideoElement.prototype.requestVideoFrameCallback=function(callback){return request.call(this,(...args)=>{if(!window.stallCaptureFrames)callback(...args)})};
  });
  await captureSession(page);
  await page.evaluate(()=>{window.stallCaptureFrames=true});
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click();
  await page.getByRole('button',{name:'Finish session',exact:true}).click();
  await page.locator('.page-card[data-status="incomplete"]').waitFor();
  await page.getByText('Session saved locally · uploads not configured',{exact:true}).waitFor();
  const data=await archive(page), captured=data.pages.find(p=>p.expected_images===3);
  assert.equal(captured.status,'incomplete'); assert.equal(captured.images.length,1);
  assert.ok(captured.warnings.some(w=>w.includes('before all post-trigger')));
  assert.ok(data.outbox.every(p=>p.id!==captured.id));
});

test('reload preserves stored material and checkpoint recovery keeps unfinished narration', async t => {
  const page=await pageForTest(t);
  await captureSession(page);
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click(); await savedPage(page,1);
  let before;
  for (let attempt=0;attempt<60;attempt++) {
    before=await archive(page);
    if(before.assets.some(a=>a.role==='audio-chunk'&&a.blob_size>0)) break;
    await page.waitForTimeout(100);
  }
  assert.ok(before.assets.some(a=>a.role==='audio-chunk'&&a.blob_size>0),'A completed audio checkpoint exists before reload');
  const oldSession=before.sessions[0].id;
  await page.reload({waitUntil:'networkidle'});
  await captureSession(page,'box1/folder.3');
  const after=await archive(page);
  assert.equal(after.containers.length,1); assert.equal(after.sessions.length,2);
  assert.ok(after.pages.some(p=>p.session_id===oldSession&&p.status==='ready'&&p.images.length===3));
  const priorNarration=after.pages.find(p=>p.session_id===oldSession&&p.page_number===2);
  assert.ok(['incomplete','narration_only'].includes(priorNarration.status));
  assert.ok(after.assets.some(a=>a.page_id===priorNarration.id&&a.role==='audio'&&a.blob_size>0),'The saved audio checkpoint is preserved after recovery');
  assert.equal(await page.getByTestId('current-page').textContent(),'Doc 1 · Page 1');
  await finishSession(page);
});

test('a second tab cannot capture while the first owns the local writer lease', async t => {
  const page=await pageForTest(t); await captureSession(page);
  const second=await page.context().newPage();t.after(()=>second.close());
  await second.goto(baseURL,{waitUntil:'networkidle'}); await connect(second);
  await second.locator('#collection-name').fill('second-container');
  await second.getByRole('button',{name:'Start collection',exact:true}).click();
  await second.getByRole('alert').filter({hasText:'Another capture tab is active'}).waitFor();
  await finishSession(page);
  await second.getByRole('button',{name:'Start collection',exact:true}).click();
  await second.getByRole('button',{name:'Finish session',exact:true}).waitFor();
  await second.waitForTimeout(250); await finishSession(second);
});

test('active capture and thumbnail strips fit desktop, phone and landscape viewports', async t => {
  const page=await pageForTest(t); await captureSession(page);
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click(); await savedPage(page,1);
  for(const viewport of [{width:1440,height:900},{width:390,height:844},{width:320,height:568},{width:844,height:390}]) {
    await page.setViewportSize(viewport);
    for(const open of [true,false]) {
      if(await page.locator('#device-settings').isVisible()!==open) await page.locator('[aria-controls="device-settings"]').click();
      const result=await page.evaluate(()=>({fits:document.documentElement.scrollWidth===innerWidth&&document.documentElement.scrollHeight===innerHeight&&document.querySelector('footer').getBoundingClientRect().bottom<=innerHeight,preview:document.querySelector('.preview').getBoundingClientRect().height,thumbs:document.querySelector('.captured-pages').getBoundingClientRect().bottom,stage:document.querySelector('.capture-stage').getBoundingClientRect().bottom}));
      assert.ok(result.fits && result.preview>20 && result.thumbs<=result.stage,`${JSON.stringify(viewport)}, settings ${open}: ${JSON.stringify(result)}`);
    }
  }
  await page.setViewportSize({width:1440,height:900}); await finishSession(page);
});

test('the largest negotiated camera resolution is preserved in all three stored PNGs', async t => {
  const page=await pageForTest(t); await captureSession(page,'large-capture','largest');
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click(); await savedPage(page,1);
  const data=await archive(page), captured=data.pages.find(p=>p.status==='ready');
  assert.ok(captured.images.every(image=>image.width===3840&&image.height===2160&&image.mime==='image/png'));
  assert.equal(captured.images.length,3);
  await finishSession(page);
});

test('a portrait-native camera is normalized to the requested landscape or portrait output', async t => {
  const page=await pageForTest(t,()=>{
    const gum=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia=async constraints=>{
      const stream=await gum(constraints);stream.getVideoTracks().forEach(track=>track.stop());
      const node=document.createElement('canvas');node.width=480;node.height=640;
      const ctx=node.getContext('2d');
      function frame(){ctx.fillStyle='#357a4c';ctx.fillRect(0,0,480,640);requestAnimationFrame(frame)}frame();
      return new MediaStream([...node.captureStream(15).getVideoTracks(),...stream.getAudioTracks()]);
    };
  });
  await captureSession(page);
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click();await savedPage(page,1);
  await page.waitForTimeout(250);
  await page.getByRole('button',{name:'2 Portrait',exact:true}).click();await savedPage(page,2);
  const data=await archive(page), landscape=data.pages.find(p=>p.page_number===1), portrait=data.pages.find(p=>p.page_number===2);
  assert.ok(landscape.images.every(image=>image.width===640&&image.height===480));
  assert.ok(portrait.images.every(image=>image.width===480&&image.height===640));
  assert.equal(landscape.rotation_degrees_clockwise,270);assert.equal(portrait.rotation_degrees_clockwise,0);
  await finishSession(page);
});

test('device loss finalizes the current page narration and releases every page recorder', async t => {
  const page=await pageForTest(t,()=>{
    window.captureRecorders=[];
    const Recorder=window.MediaRecorder;
    window.MediaRecorder=class extends Recorder { constructor(...args){super(...args);window.captureRecorders.push(this)} };
  });
  await captureSession(page);
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click(); await savedPage(page,1);
  await page.waitForTimeout(300);
  await page.locator('video').evaluate(video=>video.srcObject.getVideoTracks()[0].stop());
  await page.getByRole('alert').filter({hasText:'disconnected'}).waitFor();
  await page.getByText('Session saved locally · uploads not configured',{exact:true}).waitFor();
  await page.waitForFunction(()=>window.captureRecorders.every(recorder=>recorder.state==='inactive'));
  const data=await archive(page);
  assert.equal(data.sessions[0].state,'interrupted');
  assert.equal(data.pages.find(p=>p.page_number===2).status,'narration_only');
  await fullyReleased(page);
});

test('uploader state changes appear locally; deletion never edits a reported remote copy', async t => {
  const page=await pageForTest(t); await captureSession(page);
  await page.getByRole('button',{name:'1 Landscape',exact:true}).click(); await savedPage(page,1);
  async function uploaderState(state) {
    await page.evaluate(async state=>{
      const db=await new Promise(r=>{const q=indexedDB.open('family-archive-capture');q.onsuccess=()=>r(q.result)});
      const record=await new Promise(r=>{const q=db.transaction('outbox').objectStore('outbox').getAll();q.onsuccess=()=>r(q.result[0])});
      await new Promise((resolve,reject)=>{const tx=db.transaction('outbox','readwrite');tx.objectStore('outbox').put({...record,state,uploaded_at:state==='uploaded'?new Date().toISOString():null,receipt:state==='uploaded'?{verified:true,source:'synthetic-test-uploader'}:null});tx.oncomplete=resolve;tx.onabort=()=>reject(tx.error)});db.close();
    },state);
  }
  await uploaderState('uploading'); await page.locator('.page-save-state').filter({hasText:'Uploading'}).waitFor();
  await page.getByRole('button',{name:'Delete page 1',exact:true}).click();
  await page.getByRole('alert').filter({hasText:'currently uploading'}).waitFor();
  assert.equal(await page.locator('.page-card').count(),1);
  await uploaderState('uploaded'); await page.locator('.page-save-state').filter({hasText:'Stored on network'}).waitFor();
  await page.getByRole('button',{name:'Delete page 1',exact:true}).click();
  await page.waitForFunction(()=>document.querySelectorAll('.page-card').length===0);
  const data=await archive(page), deleted=data.pages.find(p=>p.page_number===1);
  assert.equal(deleted.status,'deleted'); assert.equal(deleted.remote_copy_retained,true);
  await finishSession(page);
});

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
  assert.equal(await page.locator('.error-banner:visible').count(), 0);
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
