// Browser-native I/O boundary for the Rust/Leptos acquisition controller.
// No network requests. Only completed local transactions enter the outbox.
const DATABASE = 'family-archive-capture';
const STORES = ['containers', 'sessions', 'documents', 'pages', 'assets', 'outbox'];
const RAW_BUDGET = 256 * 1024 * 1024;
const iso = () => new Date().toISOString();
const mono = () => performance.now();
const copy = value => structuredClone(value);
export const newCaptureId = () => crypto.randomUUID();

function request(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || Error('Browser storage request failed'));
  });
}

class Archive {
  async open() {
    const req = indexedDB.open(DATABASE, 1);
    req.onupgradeneeded = () => {
      for (const name of STORES) {
        const store = req.result.createObjectStore(name, { keyPath: 'id' });
        if (name === 'containers') store.createIndex('name', 'name', { unique: true });
        if (name === 'assets') store.createIndex('page_id', 'page_id');
      }
    };
    this.db = await request(req);
    this.db.onversionchange = () => this.db.close();
  }
  all(store) { return request(this.db.transaction(store).objectStore(store).getAll()); }
  get(store, id) { return request(this.db.transaction(store).objectStore(store).get(id)); }
  assets(id) { return request(this.db.transaction('assets').objectStore('assets').index('page_id').getAll(id)); }
  write(stores, action) {
    return new Promise((resolve, reject) => {
      const tx = this.db.transaction(stores, 'readwrite', { durability: 'strict' });
      tx.oncomplete = () => resolve();
      tx.onerror = tx.onabort = () => reject(tx.error || Error('Browser storage transaction failed'));
      try { action(name => tx.objectStore(name)); }
      catch (error) { tx.abort(); reject(error); }
    });
  }
  put(store, value) { return this.write([store], get => get(store).put(value)); }
  async discardPage(id) {
    const assets = await this.assets(id);
    await this.write(['pages', 'assets', 'outbox'], get => {
      for (const asset of assets) get('assets').delete(asset.id);
      get('pages').delete(id);
      get('outbox').delete(id);
    });
  }
  async finishPage(meta, assets, chunks) {
    await this.write(['pages', 'assets', 'outbox'], get => {
      for (const asset of assets) get('assets').put(asset);
      for (const id of chunks) get('assets').delete(id);
      get('pages').put(meta);
      if (meta.status === 'ready' || meta.status === 'narration_only') {
        get('outbox').put({ id: meta.id, schema_version: 1, state: 'queued', created_at: iso(),
          container_id: meta.container_id, collection_name: meta.collection_name,
          session_id: meta.session_id, document_number: meta.document_number,
          page_number: meta.page_number, processing_version: meta.processing_version,
          asset_ids: assets.map(a => a.id), attempts: 0, uploaded_at: null });
      } else get('outbox').delete(meta.id);
    });
  }
}

async function sha256(blob) {
  const digest = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
  return [...new Uint8Array(digest)].map(v => v.toString(16).padStart(2, '0')).join('');
}
function canvasBlob(canvas, mime = 'image/png', quality) {
  return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(Error('Image encoding failed')), mime, quality));
}
function canvas(width, height) {
  const node = document.createElement('canvas'); node.width = width; node.height = height;
  const context = node.getContext('2d');
  if (!context) throw Error('Canvas 2D unavailable for capture');
  return { node, context };
}
function rotated(source, angle) {
  const swap = angle === 90 || angle === 270;
  const out = canvas(swap ? source.height : source.width, swap ? source.width : source.height);
  out.context.translate(out.node.width / 2, out.node.height / 2);
  out.context.rotate(angle * Math.PI / 180);
  out.context.drawImage(source, -source.width / 2, -source.height / 2);
  return out.node;
}
async function lease() {
  if (!navigator.locks) throw Error('This browser needs Web Locks support for safe local capture. Use a current browser over HTTPS.');
  return new Promise((resolve, reject) => {
    navigator.locks.request('family-archive-capture-writer-v1', { ifAvailable: true }, lock => {
      if (!lock) { reject(Error('Another capture tab is active. Finish its session before starting here.')); return; }
      return new Promise(release => resolve(release));
    }).catch(reject);
  });
}

class PageAudio {
  constructor(owner, identity) {
    this.owner = owner; this.chunks = []; this.chunkWrites = []; this.stopped = false;
    this.meta = { ...copy(identity), container_id: owner.session.container_id,
      source_reference: `${owner.session.container_id}/${identity.id}`,
      status: 'recording', created_at: iso(), audio_start_requested_ms: mono(),
      audio_start_utc: iso(), warnings: [], images: [], audio_chunks: [], assets: [],
      camera_settings: copy(owner.stream.getVideoTracks()[0].getSettings()),
      microphone_settings: copy(owner.stream.getAudioTracks()[0].getSettings()),
      audio_boundary_basis: 'MediaRecorder start/stop request times; encoder overlap or latency is possible' };
    const audioStream = new MediaStream(owner.stream.getAudioTracks());
    const mime = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4'].find(t => MediaRecorder.isTypeSupported(t));
    this.recorder = mime ? new MediaRecorder(audioStream, { mimeType: mime }) : new MediaRecorder(audioStream);
    this.meta.audio_mime = this.recorder.mimeType;
    this.end = new Promise(resolve => { this.resolveEnd = resolve; });
    this.recorder.onstart = () => { this.meta.audio_start_event_ms = mono(); };
    this.recorder.ondataavailable = event => {
      if (this.discardRequested || !event.data.size) return;
      const index = this.chunks.length, at = iso();
      this.chunks.push(event.data);
      const timing = { index, timecode_ms: event.timecode, delivered_at: at, bytes: event.data.size };
      this.meta.audio_chunks.push(timing);
      const asset = { id: `${identity.id}/audio-chunk-${String(index).padStart(8, '0')}`,
        page_id: identity.id, role: 'audio-chunk', index, blob: event.data, ...timing };
      this.chunkWrites.push(owner.store.put('assets', asset).catch(error => {
        if (this.discardRequested) return;
        this.meta.warnings.push(`Audio checkpoint failed: ${error.message}`);
        owner.error = `Local audio checkpoint failed: ${error.message}. Stopping acquisition to preserve this page.`;
        owner.emit(); queueMicrotask(() => owner.finish('storage-checkpoint-failed'));
      }));
    };
    this.recorder.onerror = event => {
      if (this.discardRequested) return;
      this.meta.warnings.push(`Audio recorder error: ${event.error?.message || 'unknown recording error'}`);
      owner.error = 'Audio recording failed. Acquired material is being retained.';
      queueMicrotask(() => owner.finish('audio-recorder-error'));
    };
    this.recorder.onstop = () => {
      this.stopped = true; this.resolveEnd();
      if (!this.stopRequested) queueMicrotask(() => owner.finish('audio-source-ended'));
    };
    this.recorder.start(1000);
    owner.session.current_document = identity.document_number;
    owner.session.current_page = identity.page_number;
    this.draft = owner.store.write(['pages', 'sessions'], get => {
      get('pages').put(copy(this.meta)); get('sessions').put(copy(owner.session));
    });
    // Attach a rejection handler immediately; finalization also checks this write.
    this.draft.catch(error => {
      if (this.discardRequested) return;
      owner.error = `Cannot checkpoint the current page: ${error.message}`;
      owner.emit(); queueMicrotask(() => owner.finish('draft-save-failed'));
    });
  }
  stop() {
    if (!this.stopRequested) {
      this.stopRequested = true;
      this.meta.audio_end_requested_ms = mono(); this.meta.audio_end_utc = iso();
      this.meta.audio_seconds = Math.max(0, (this.meta.audio_end_requested_ms - this.meta.audio_start_requested_ms) / 1000);
      if (this.recorder.state !== 'inactive') this.recorder.stop();
      else if (this.stopped) this.resolveEnd();
    }
    return this.end;
  }
  discard() {
    if (this.meta.expected_images) throw Error('A requested capture cannot be discarded as an unfinished page.');
    this.discardRequested = true;
    this.stop();
    // Persist the user's intent before removing checkpoints. Recovery must not
    // turn this deliberately discarded draft back into a narration-only page.
    this.discardMarker = { ...copy(this.meta), status: 'discard_pending', discard_reason: 'new-document', discard_requested_at: iso(), audio_chunks: [], assets: [] };
    this.discardIntent = this.draft.catch(() => {}).then(() => this.owner.store.put('pages', this.discardMarker));
    this.discardIntent.catch(() => {});
  }
  cleanup() {
    this.recorder.onstart = this.recorder.ondataavailable = this.recorder.onstop = this.recorder.onerror = null;
  }
}

export class CaptureIO {
  constructor(callback) {
    this.callback = callback; this.store = new Archive(); this.loaded = false;
    this.running = false; this.starting = false; this.finishing = false;
    this.jobs = new Set(); this.failedJobs = new Map(); this.views = [];
    this.history = null; this.burst = null; this.frameRequest = null;
    this.current = null; this.session = null; this.error = ''; this.status = 'Connect devices, then start a collection.';
    this.summary = { local_pages: 0, queued_pages: 0, draft_pages: 0, bytes: 0 };
    this.frameCallback = (now, metadata) => this.frame(now, metadata);
  }
  async initialize() {
    try {
      await this.store.open(); this.loaded = true; await this.refresh();
      this.queueTimer = setInterval(() => this.refresh().catch(error => { this.error = `Cannot read the local upload queue: ${error.message}`; this.emit(); }), 2000);
    }
    catch (error) { this.error = `Local browser storage unavailable: ${error.message}`; this.emit(); }
  }
  emit() {
    if (!this.callback) return;
    this.callback({ loaded: this.loaded, active: this.running, busy: this.starting || this.finishing,
      ready: this.ready(), recording: this.running && this.current?.recorder.state === 'recording',
      collecting: !!this.burst, saving: this.jobs.size, failed: this.failedJobs.size,
      persistent: !!this.persistent, collection_name: this.session?.collection_name || '',
      session_id: this.session?.id || '', document_number: this.current?.meta.document_number || 0,
      page_number: this.current?.meta.page_number || 0, status: this.status, error: this.error,
      pages: this.views.map(copy), ...this.summary });
  }
  rawBytes() {
    return [...this.jobs].reduce((sum, job) => sum + job.frames.reduce((n, frame) => n + (frame.node ? frame.node.width * frame.node.height * 4 : 0), 0), 0);
  }
  ready() {
    if (!(this.running && this.current?.recorder.state === 'recording' && this.history && !this.burst && this.jobs.size < 2 && !this.failedJobs.size)) return false;
    const fps = this.stream.getVideoTracks()[0].getSettings().frameRate || 15;
    return mono() - this.history.info.observed_ms <= Math.max(1500, 2500 / fps)
      && this.rawBytes() + this.history.node.width * this.history.node.height * 16 <= RAW_BUDGET;
  }
  async refresh() {
    const [pages, assets, outbox] = await Promise.all([this.store.all('pages'), this.store.all('assets'), this.store.all('outbox')]);
    this.summary = { local_pages: pages.filter(p => ['ready', 'narration_only', 'incomplete'].includes(p.status)).length,
      draft_pages: pages.filter(p => ['recording', 'saving'].includes(p.status)).length,
      queued_pages: outbox.filter(p => p.state === 'queued').length,
      uploading_pages: outbox.filter(p => p.state === 'uploading').length,
      uploaded_pages: outbox.filter(p => p.state === 'uploaded').length,
      upload_failed_pages: outbox.filter(p => p.state === 'failed').length,
      bytes: assets.reduce((n, a) => n + (a.blob?.size || 0), 0) };
    for (const view of this.views) view.upload_state = outbox.find(entry => entry.id === view.id)?.state || '';
    this.emit();
  }
  async start(stream, identity) {
    if (!this.loaded) throw Error('Local storage is not ready. Capture cannot start without it.');
    if (this.running || this.starting || this.finishing || this.jobs.size || this.failedJobs.size) throw Error('Finish or retry the previous session first.');
    const video = document.getElementById('camera-preview');
    if (!video?.requestVideoFrameCallback) throw Error('This browser needs requestVideoFrameCallback for distinct capture frames.');
    if (stream.getTracks().some(t => t.readyState !== 'live')) throw Error('Reconnect the camera and microphone first.');
    this.starting = true; this.error = ''; this.status = 'Opening local session…'; this.emit();
    let openedPage = null;
    try {
      this.release = await lease();
      await this.recover();
      if (stream.getTracks().some(t => t.readyState !== 'live')) throw Error('Devices disconnected while starting the session.');
      const containers = await this.store.all('containers');
      let container = containers.find(c => c.name === identity.collection_name);
      if (!container) {
        container = { id: crypto.randomUUID(), name: identity.collection_name, created_at: iso(), schema_version: 1 };
        await this.store.put('containers', container);
      }
      this.clearViews(); this.stream = stream; this.video = video;
      this.session = { id: identity.session_id, collection_name: identity.collection_name, container_id: container.id,
        schema_version: 1, processing_version: identity.processing_version, started_at: iso(),
        time_origin_ms: performance.timeOrigin, state: 'active', current_document: 1, current_page: 1 };
      await this.store.put('documents', this.document(identity));
      this.current = new PageAudio(this, identity);
      openedPage = this.current;
      await this.current.draft;
      if (stream.getTracks().some(t => t.readyState !== 'live')) throw Error('Devices disconnected while starting the session.');
      if (this.current.recorder.state !== 'recording') throw Error('The microphone recorder could not start. Acquired audio is being retained.');
      this.running = true; this.history = null;
      this.status = 'Narrating page 1 · buffering camera history';
      this.schedule();
      await this.refresh();
      navigator.storage?.persist?.().then(value => { this.persistent = value; this.emit(); }).catch(() => {});
    } catch (error) {
      if (openedPage && !this.running) {
        this.finishing = true; this.session.end_reason = 'start-failed';
        openedPage.stop(); this.launch({ page: openedPage, frames: [], rotation: 0 });
      } else {
        this.release?.(); this.release = null;
      }
      this.error = error.message; throw error;
    } finally { this.starting = false; this.emit(); }
  }
  document(identity) {
    return { id: `${identity.session_id}/document-${String(identity.document_number).padStart(6, '0')}`,
      session_id: identity.session_id, container_id: this.session?.container_id,
      document_number: identity.document_number, created_at: iso(), schema_version: 1 };
  }
  schedule() {
    if (this.running) this.frameRequest = this.video.requestVideoFrameCallback(this.frameCallback);
  }
  frame(now, metadata) {
    this.frameRequest = null;
    if (!this.running) return;
    try {
      const width = this.video.videoWidth, height = this.video.videoHeight;
      if (!width || !height) { this.schedule(); return; }
      if (width * height * 4 * 4 > RAW_BUDGET) throw Error('This resolution exceeds the 256 MiB capture buffer budget. Select a smaller native resolution.');
      const wasReady = this.ready();
      let node = this.history?.node;
      if (!node || node.width !== width || node.height !== height) node = canvas(width, height).node;
      node.getContext('2d').drawImage(this.video, 0, 0);
      const frame = { node, info: { width, height, callback_ms: now, observed_at: iso(), observed_ms: mono(),
        media_time_seconds: metadata.mediaTime, presented_frames: metadata.presentedFrames,
        expected_display_ms: metadata.expectedDisplayTime, capture_time_ms: metadata.captureTime ?? null,
        timestamp_basis: 'browser-presented-frame' } };
      this.history = null;
      if (this.burst) {
        this.burst.frames.push(frame);
        if (this.burst.frames.length === 3) this.completeBurst();
      } else this.history = frame;
      if (this.ready() !== wasReady) {
        this.status = this.ready() ? 'Ready · narrating the current page' : 'Collecting post-trigger frames'; this.emit();
      }
    } catch (error) { this.error = error.message; this.finish('camera-buffer-error'); }
    this.schedule();
  }
  capture(next, rotation, eventTime) {
    if (!this.ready()) throw Error('Capture is not ready: wait for frame history and pending local saves.');
    if (this.stream.getTracks().some(t => t.readyState !== 'live')) throw Error('A capture device disconnected. Reconnect before continuing.');
    if (![0, 90, 180, 270].includes(rotation)) throw Error('Invalid capture rotation.');
    const fps = this.stream.getVideoTracks()[0].getSettings().frameRate || 15;
    if (mono() - this.history.info.observed_ms > Math.max(1500, 2500 / fps)) throw Error('The previous camera frame is stale. Wait for live video.');
    const raw = this.rawBytes();
    if (raw + this.history.node.width * this.history.node.height * 16 > RAW_BUDGET) throw Error('Capture buffers are full. Wait for local image encoding.');
    const page = this.current;
    // Start the next recorder before requesting stop on the old one. Neither
    // operation reopens the microphone. Encoder boundaries are approximate.
    const upcoming = new PageAudio(this, next);
    page.meta.triggered_at = iso(); page.meta.trigger_ms = mono(); page.meta.input_event_ms = eventTime;
    page.meta.requested_rotation_degrees_clockwise = rotation;
    const effectiveRotation = (rotation + (this.history.node.height > this.history.node.width ? 270 : 0)) % 360;
    page.meta.rotation_degrees_clockwise = effectiveRotation;
    page.meta.orientation = rotation % 180 ? 'portrait' : 'landscape';
    page.meta.camera_settings_at_trigger = copy(this.stream.getVideoTracks()[0].getSettings());
    page.meta.expected_images = 3; page.stop();
    const frames = [this.history]; this.history = null; this.current = upcoming;
    this.burst = { page, frames, rotation: effectiveRotation };
    this.burstTimer = setTimeout(() => {
      this.completeBurst('Timed out waiting for distinct post-trigger camera frames.');
      this.finish('camera-frame-timeout');
    }, Math.max(5000, 5000 / fps));
    this.status = 'Capturing three frames · narrating next page'; this.error = ''; this.emit();
  }
  completeBurst(warning) {
    if (!this.burst) return;
    clearTimeout(this.burstTimer);
    const job = this.burst; this.burst = null;
    if (warning) job.page.meta.warnings.push(warning);
    this.launch(job);
  }
  newDocument(next) {
    if (!this.running || this.burst || this.jobs.size >= 2 || this.failedJobs.size) throw Error('Wait for the pending capture/local saves before starting a document.');
    const previous = this.current;
    const upcoming = new PageAudio(this, next); previous.discard(); this.current = upcoming;
    this.store.put('documents', this.document(next)).catch(error => { this.error = error.message; this.finish('document-save-failed'); });
    this.launch({ page: previous, frames: [], rotation: 0, discard: true });
    this.clearViews(); this.status = 'New document · unfinished page discarded · narrating page 1'; this.error = ''; this.emit();
  }
  finish(reason) {
    if (!this.running || this.finishing) return;
    this.running = false; this.finishing = true;
    if (this.frameRequest !== null) this.video.cancelVideoFrameCallback(this.frameRequest);
    this.frameRequest = null; this.history = null;
    this.completeBurst(`Session ended before all post-trigger frames arrived (${reason}).`);
    if (this.current) { this.current.stop(); this.launch({ page: this.current, frames: [], rotation: 0 }); }
    this.session.state = 'finishing'; this.session.end_reason = reason;
    this.status = 'Finishing local audio and image saves…'; this.emit();
    this.finishWhenIdle();
  }
  async finishWhenIdle() {
    if (!this.finishing || this.jobs.size) return;
    const pages = (await this.store.all('pages')).filter(page => page.session_id === this.session.id);
    this.session.incomplete_pages = pages.filter(page => page.status === 'incomplete').length;
    this.session.warning_pages = pages.filter(page => page.warnings?.length).length;
    this.session.state = this.failedJobs.size ? 'local_save_failed' : (this.session.end_reason === 'user-finished'
      ? (this.session.incomplete_pages || this.session.warning_pages ? 'complete_with_errors' : 'complete') : 'interrupted');
    this.session.ended_at = iso();
    try { await this.store.put('sessions', copy(this.session)); }
    catch (error) { this.error = `Session checkpoint failed: ${error.message}`; }
    this.finishing = false;
    if (!this.failedJobs.size) { this.release?.(); this.release = null; }
    this.status = this.failedJobs.size ? 'Local save failed · keep this tab open and retry' : 'Session saved locally · uploads not configured';
    await this.refresh();
  }
  launch(job) {
    this.jobs.add(job);
    const meta = job.page.meta;
    if (meta.expected_images) this.upsertView({ id: meta.id, page_number: meta.page_number, status: 'saving', thumbnail: '', audio_url: '', image_count: job.frames.length, audio_seconds: 0, warnings: [] }, meta);
    this.emit();
    this.save(job).then(() => { this.failedJobs.delete(meta.id); }).catch(error => {
      this.failedJobs.set(meta.id, job); this.error = `Local save failed: ${error.message}. Keep this tab open and use Retry local saves.`;
      this.upsertView({ id: meta.id, page_number: meta.page_number, status: 'local_save_failed', image_count: job.frames.length, thumbnail: '', audio_url: '', audio_seconds: 0, warnings: [error.message] }, meta);
      if (this.running) this.finish('local-save-failed');
    }).finally(async () => {
      this.jobs.delete(job); this.emit();
      if (this.finishing) await this.finishWhenIdle();
      else await this.refresh();
    }).catch(error => { this.error = `Local queue update failed: ${error.message}`; this.emit(); });
  }
  async save(job) {
    const page = job.page, meta = page.meta;
    await page.stop(); await Promise.all(page.chunkWrites);
    // A failed draft write may be retried here from the in-memory recording.
    await page.draft.catch(() => {});
    if (job.discard) {
      // Wait for stop and every earlier checkpoint write before deleting, so a
      // late dataavailable event cannot recreate the discarded recording.
      if (!job.discardIntentDone) {
        await page.discardIntent;
        job.discardIntentDone = true;
      }
      await this.store.discardPage(meta.id);
      page.cleanup(); page.chunks = []; page.meta.audio_chunks = [];
      return;
    }
    meta.status = 'saving'; await this.store.put('pages', copy(meta));
    job.assets ||= [];
    for (let i = 0; i < job.frames.length; i++) {
      const frame = job.frames[i];
      if (!frame.node) continue;
      const image = rotated(frame.node, job.rotation);
      const blob = await canvasBlob(image);
      const asset = { id: `${meta.id}/image-${i + 1}.png`, page_id: meta.id, role: 'image', index: i,
        frame_role: ['before', 'next', 'after'][i], blob, bytes: blob.size, mime: blob.type,
        sha256: await sha256(blob), width: image.width, height: image.height,
        rotation_degrees_clockwise: job.rotation, frame: frame.info };
      await this.store.put('assets', asset); job.assets.push(asset);
      if (i === Math.min(1, job.frames.length - 1)) {
        const scale = Math.min(1, 200 / Math.max(image.width, image.height));
        const thumb = canvas(Math.max(1, Math.round(image.width * scale)), Math.max(1, Math.round(image.height * scale)));
        thumb.context.drawImage(image, 0, 0, thumb.node.width, thumb.node.height);
        job.thumbnail = await canvasBlob(thumb.node, 'image/jpeg', 0.8);
      }
      frame.node = null; image.width = image.height = 1;
      this.emit();
    }
    if (!job.assets.some(a => a.role === 'audio')) {
      const audio = new Blob(page.chunks, { type: page.meta.audio_mime });
      if (audio.size) job.assets.push({ id: `${meta.id}/audio`, page_id: meta.id, role: 'audio',
        blob: audio, bytes: audio.size, mime: audio.type, sha256: await sha256(audio) });
      else meta.warnings.push('The browser returned no audio bytes for this page.');
    }
    if (job.thumbnail && !job.assets.some(a => a.role === 'thumbnail')) job.assets.push({ id: `${meta.id}/thumbnail`, page_id: meta.id, role: 'thumbnail', blob: job.thumbnail, bytes: job.thumbnail.size, mime: job.thumbnail.type, sha256: await sha256(job.thumbnail) });
    const images = job.assets.filter(a => a.role === 'image');
    if (meta.expected_images && images.length !== 3 && !meta.warnings.some(w => w.includes('Expected three'))) meta.warnings.push(`Expected three images; acquired ${images.length}.`);
    for (let i = 1; i < job.frames.length; i++) {
      if (job.frames[i].info.presented_frames !== job.frames[i - 1].info.presented_frames + 1) meta.warnings.push('Browser presentation skipped frames between selected images.');
    }
    meta.images = images.map(({ blob, ...info }) => info);
    meta.assets = job.assets.map(({ blob, ...info }) => info);
    meta.completed_at = iso();
    meta.status = !job.assets.some(a => a.role === 'audio') || (meta.expected_images && images.length !== 3) || meta.warnings.some(w => w.startsWith('Audio recorder error')) ? 'incomplete' : (meta.expected_images ? 'ready' : 'narration_only');
    const chunks = page.chunks.map((_, i) => `${meta.id}/audio-chunk-${String(i).padStart(8, '0')}`);
    await this.store.finishPage(copy(meta), job.assets, chunks);
    page.cleanup();
    if (meta.expected_images) this.upsertView({ id: meta.id, page_number: meta.page_number, status: meta.status,
      thumbnail: job.thumbnail && this.inCurrentDocument(meta) ? URL.createObjectURL(job.thumbnail) : '',
      audio_url: this.inCurrentDocument(meta) && job.assets.find(a => a.role === 'audio') ? URL.createObjectURL(job.assets.find(a => a.role === 'audio').blob) : '',
      image_count: images.length, audio_seconds: meta.audio_seconds || 0, warnings: meta.warnings }, meta);
  }
  inCurrentDocument(meta) { return this.current?.meta.session_id === meta.session_id && this.current?.meta.document_number === meta.document_number; }
  upsertView(view, meta) {
    if (!this.inCurrentDocument(meta)) return;
    const old = this.views.find(p => p.id === view.id);
    if (old) { URL.revokeObjectURL(old.thumbnail); URL.revokeObjectURL(old.audio_url); }
    this.views = [...this.views.filter(p => p.id !== view.id), view].sort((a, b) => a.page_number - b.page_number);
  }
  clearViews() {
    for (const view of this.views) { URL.revokeObjectURL(view.thumbnail); URL.revokeObjectURL(view.audio_url); }
    this.views = [];
  }
  async deletePage(id) {
    if ([...this.jobs].some(j => j.page.meta.id === id) || this.failedJobs.has(id)) throw Error('Wait for this page to finish saving, or retry the failed save first.');
    const page = await this.store.get('pages', id);
    if (!page || !this.inCurrentDocument(page)) throw Error('Only completed pages in the current document can be deleted here.');
    const outbox = await this.store.get('outbox', id);
    if (outbox?.state === 'uploading') throw Error('This page is currently uploading. Wait for the upload to finish.');
    const assets = await this.store.assets(id);
    await this.store.write(['pages', 'assets', 'outbox'], get => {
      get('pages').put({ ...page, status: 'deleted', deleted_at: iso(), remote_copy_retained: outbox?.state === 'uploaded' });
      for (const asset of assets) get('assets').delete(asset.id);
      get('outbox').delete(id);
    });
    const view = this.views.find(p => p.id === id);
    if (view) { URL.revokeObjectURL(view.thumbnail); URL.revokeObjectURL(view.audio_url); }
    this.views = this.views.filter(p => p.id !== id);
    this.status = `Page ${page.page_number} deleted locally. The next capture keeps its current page number.`;
    await this.refresh();
  }
  async retry() {
    if (this.jobs.size) throw Error('Wait for current saves to complete before retrying.');
    const jobs = [...this.failedJobs.values()]; this.failedJobs.clear(); this.error = '';
    if (jobs.length && !this.running) this.finishing = true;
    for (const job of jobs) {
      if (job.discard && !job.discardIntentDone) {
        job.page.discardIntent = this.store.put('pages', job.page.discardMarker);
        job.page.discardIntent.catch(() => {});
      }
      this.launch(job);
    }
    this.emit();
  }
  async recover() {
    for (const meta of (await this.store.all('pages')).filter(p => p.status === 'discard_pending')) {
      await this.store.discardPage(meta.id);
    }
    const pages = (await this.store.all('pages')).filter(p => ['recording', 'saving'].includes(p.status));
    for (const meta of pages) {
      const existing = await this.store.assets(meta.id);
      const chunks = existing.filter(a => a.role === 'audio-chunk').sort((a, b) => a.index - b.index);
      const assets = existing.filter(a => a.role !== 'audio-chunk');
      if (!assets.some(a => a.role === 'audio') && chunks.length) {
        const blob = new Blob(chunks.map(a => a.blob), { type: meta.audio_mime });
        assets.push({ id: `${meta.id}/audio`, page_id: meta.id, role: 'audio', blob, bytes: blob.size, mime: blob.type, sha256: await sha256(blob) });
      }
      meta.warnings ||= []; meta.warnings.push('Recovered unfinished local page. Only completed browser checkpoints are available; the final audio tail may be missing.');
      if (chunks.length) {
        meta.audio_chunks = chunks.map(({ blob, id, page_id, role, ...timing }) => timing);
        meta.last_audio_checkpoint_at = chunks.at(-1).delivered_at;
      }
      meta.images = assets.filter(a => a.role === 'image').map(({ blob, ...a }) => a);
      meta.assets = assets.map(({ blob, ...a }) => a); meta.recovered_at = iso();
      meta.status = 'incomplete'; // Interrupted evidence requires review; never silently upload as complete.
      await this.store.finishPage(meta, assets, chunks.map(a => a.id));
    }
    for (const session of await this.store.all('sessions')) {
      if (['active', 'finishing'].includes(session.state)) await this.store.put('sessions', { ...session, state: 'interrupted', recovered_at: iso() });
    }
    await this.refresh();
  }
  dispose() {
    this.callback = null;
    clearInterval(this.queueTimer);
    this.finish('page-unmounted'); this.clearViews();
  }
}
