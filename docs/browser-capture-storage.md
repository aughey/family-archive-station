# Browser capture storage contract v1

The Leptos capture station uses IndexedDB `family-archive-capture`, version 1.
All content stays on the visitor's browser origin. GitHub Pages serves software;
it does not receive capture data. No upload worker is implemented yet.

## Identities and stores

All six object stores use a string `id` key path. Container labels are literal
user input, not paths. Do not derive storage keys, remote paths or archive identity
by splitting a label on slash, dash or period.

| Store | Contents |
| --- | --- |
| `containers` | UUID, exact trimmed label (`name` unique index), creation timestamp. Reusing that exact label reuses the container UUID. |
| `sessions` | Session UUID prefixed `session-`, container UUID/label, version, UTC start/end, browser time origin, current document/page, state and end reason. |
| `documents` | `<session-id>/document-NNNNNN`, session/container identity, sequence number and creation timestamp. |
| `pages` | `<session-id>/document-NNNNNN/page-NNNNNN`, source identity, narration/capture metadata, asset descriptors, local status, warnings and deletion/recovery metadata. |
| `assets` | Blob, owning `page_id` (indexed), role, bytes, MIME, SHA-256 for finalized assets; image source-frame metadata and output dimensions. |
| `outbox` | Page ID, qualified source fields, ordered asset IDs and uploader state. Only finalized eligible local pages enter this store. |

The full source reference includes container UUID plus session/document/page.
Every metadata record carries schema/version information as applicable; page
records identify `browser-capture-v1`. New sessions may reuse document/page
numbers. Deleting pages never reuses their numbers. Browser container UUIDs and
human labels are not the private archive registry's canonical collection IDs;
an import process must bind those identities explicitly before post-processing.
Never reuse the older folder-one Pinecone ID scheme for browser captures.

## Page and asset lifecycle

Page status begins as `recording` and moves through `saving` to `ready`,
`narration_only` or `incomplete`. Explicit deletion writes `deleted` and
`deleted_at`; the source identity, hashes/descriptors and warnings remain as a
tombstone, while local binaries and outbox entry are removed.

Each photographed page requests exactly three full-resolution browser-presented
frames: last before the trigger, next, and following. They are identified by
`before`, `next`, `after` roles and per-frame presentation metadata, source size,
browser observation UTC/monotonic time and available camera capture timestamp.
Rotated PNGs are original browser captures; the JPEG thumbnail is a derivative.
The page records orientation, requested angle, effective clockwise angle and
settings at page start/trigger. An already-portrait source is first normalized
to landscape; the effective angle records the actual pixel transformation.
Do not mistake browser presentation timestamps for calibrated sensor UTC.

Audio is a standalone MediaRecorder file per page. Its reported MIME type is
authoritative; do not assume WAV. Pages record start/stop request UTC/monotonic
times, actual start-event time where available, duration based on request times,
source microphone settings and chunk delivery/timecodes. Encoder boundaries can
overlap or have latency. Finish/disconnection preserves unfinished narration as
a narration-only page. Starting a new document explicitly discards its predecessor's
uncaptured pending page, including all narration; earlier captured pages remain.

New-document discard first stops/checks the recorder and marks the draft
`discard_pending`. Late audio events are ignored, earlier checkpoint writes finish,
and a transaction removes that page, its assets/checkpoints and outbox entry.
The discarded page is never finalized as narration-only or queued for upload.
Recovery finishes any committed `discard_pending` cleanup instead of restoring
that draft as archive evidence.

While recording, `assets` receives ordinal `audio-chunk` records about every
second. Chunks from one recorder must be concatenated in ordinal order with the
recorded MIME; chunks generally are not independently playable files. Finalization
stores the completed audio Blob, page metadata, finalized asset references and
outbox entry in one atomic transaction, removing the checkpoint chunk records.
Image encodes checkpoint individually before finalization. SHA-256 is computed
over exact finalized Blob bytes, including the thumbnail derivative.

Incomplete image windows and missing audio are kept explicitly `incomplete` and
excluded from the ready upload queue. Never synthesize a missing image by copying
another frame. Warnings retain skipped presentation counts and recording errors.
Failed local writes retain in-memory material and expose an explicit retry.

## Uploader boundary

Outbox records contain `state: queued`, `attempts: 0`, `uploaded_at: null`, source
identity/version and finalized `asset_ids`. A future uploader must atomically
claim a queued entry, set `uploading`, read the referenced metadata/assets, verify
their hashes, upload to the authorized destination, verify remote bytes, and then
write `uploaded`, `uploaded_at` and a durable verification receipt. Failed uploads
set `failed` with error/retry metadata. Retry network publication from existing
assets; never trigger another capture. The current app has no upload transport,
credentials or timer that makes network requests.

The UI polls these states every two seconds and displays queued, uploading,
network-stored and failed status. A receipt should identify remote object keys,
verified hashes and verification time without embedding reusable secrets or
share capabilities. Uploaded objects are managed by a separate system. Local
deletion never requests remote deletion; it records `remote_copy_retained` when
the outbox reports uploaded. Deletion of an actively uploading page is refused.
An uploader must coordinate claims/deletions transactionally and not treat a
deleted/tombstoned page as a fresh upload. The current app does not implement an
uploader's cross-process locking or remote consistency protocol.

## Recovery and scope

The origin-wide Web Lock `family-archive-capture-writer-v1` allows only one capture
writer at a time. It remains held through outstanding saves and failed-save
retries. Once the old tab is gone and a new session acquires that lease, abandoned
`recording`/`saving` pages are recovered from committed assets and chunk checkpoints
as `incomplete`, retaining warnings. Earlier active session records become
`interrupted`. The new session uses a new UUID and starts document 1/page 1.

Normal Finish flushes current narration and waits for local transactions before
reporting saved. An abrupt reload/crash may lose the final audio tail and unencoded
frames; it does not invalidate completed local pages. Browser storage is not a
durable remote archive: clearing site data, private browsing or eviction may remove
it. Persistent browser storage is requested and its result is shown in the UI.

The local UI intentionally shows only the current document's thumbnails and
aggregate queue counts. Cross-session browsing, remote editing, upload transport
and archive enrichment remain separate work.
