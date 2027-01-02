# Family Archive: instructions for future agents

This repository contains the browser collection tool, offline Pi acquisition
station, archive enrichment scripts, and a private Box-backed viewer. Preserve the acquisition workflow:
inference and network services belong in post-processing, not capture.

## Browser collection tool

- The new Rust/Leptos client-side capture station lives in [`capture-web/`](capture-web/README.md).
  Open the [live collection tool](https://aughey.github.io/family-archive-station/).
  Read its README for operation, development, media controls and tests, and the
  [browser storage contract](docs/browser-capture-storage.md) before changing
  persistence, recovery or the future uploader.
- Run `trunk serve` from `capture-web/` for local development. It is a separate
  Cargo workspace. The [Pages workflow](.github/workflows/pages.yml) builds and
  tests the static app, then deploys pushes to `main`; pull requests test only.
- Container names are literal user labels, including slashes, dashes or periods.
  Starting a collection creates a fresh session and opens document 1/page 1.
  Keypad **0** starts a document; **1** captures landscape; **2** captures portrait.
  Each photographed page retains three rotated PNGs, its own narration and timing/
  provenance metadata. Page deletion does not renumber or reuse page numbers.
- **New document (0) intentionally discards the unfinished, uncaptured pending
  page and all its audio/checkpoints.** For example, after captures 1–3, page 4's
  pending narration is discarded when document 2 starts. Previously captured
  pages remain saved. Keep this behavior distinct from **Finish session** and
  device-loss finalization, which currently retain unfinished narration. Do not
  turn a discarded pending page into narration-only evidence during recovery.
- Capture data stays in browser IndexedDB, with a local upload outbox. No network
  uploader is configured. Queue states are not proof of remote storage; a future
  uploader must verify uploaded assets and save a receipt. Reuse stored assets
  when retrying publication. Browser container/session identities must be bound
  explicitly to archive collection identities before enrichment.

## Start with the saved knowledge

- Read the private `local/private-archive/archive-catalog.json` to discover completed
  collections, durable bundles, hashes, local copies and search coverage.
- Read [the repeatable workflow](docs/archive-workflow.md) before processing a
  new folder, and [the retrieval guide](docs/archive-retrieval.md) before answering
  a question or proposing a cross-folder correlation.
- Use [the run record template](docs/archive-run-template.md) for subsequent scans.
- Folder-one results and operational history are in
  [the results](docs/box1-folder1-results.md) and [the runbook](docs/box1-folder1-enrichment.md).

The catalog and these instructions are the durable handoff. Conversation memory,
an agent's own summaries and a Sprite's working disk are insufficient by themselves.
Private source text lives in the verified bundles and ignored local results;
keep raw letters, transcripts, research findings, private registry entries, account
billing, secrets and share tokens out of Git. The public catalog is a privacy
notice, not a writable registry. If the private catalog is missing, obtain an
authorized private copy; never infer that processed collections are absent.
The pre-scrub documents are preserved in ignored
`local/private-archive/privacy-review-20270101/`. Preserve them as evidence.

## Preserve evidence and previous work

- Read originals; write derivatives into a separate, versioned run directory.
  Preserve finalized bundles and their receipts. New interpretation or corrected
  transcription gets its own revision rather than silently replacing evidence.
- Retain full narration, word times, confidence, empty-recognition results,
  narration-only pages and unassigned audio. Unassigned speech stays unassigned.
- Analyze one representative image per photographed capture unless the task
  requests more. Record the choice and preserve capture warnings.
- Preserve source paths and original/upload hashes. Box PNGs may be verified
  lossless recompressions; bind them using import provenance before processing.
- Read and write text explicitly as UTF-8. Spreadsheet CSV text may have formula
  escaping; use canonical JSON when quoting exact transcription.
- Reuse validated completed artifacts. An indexing, publication or synthesis
  failure must not trigger another transcription pass.

## New folders must have distinct identities

The current `hackmas/` batch workflow is a verified folder-one prototype, not a
generic multi-collection runner. It hard-codes collection names, Box IDs, paths,
prompts and search IDs. Follow the adaptation checklist in the workflow guide
before a subsequent run. Do not copy folder-one commands unchanged.

Document/page numbers restart. Every cross-folder reference and new search ID
must include collection, session and page identity, plus the relevant processing
version. The legacy Pinecone ID omits collection/session from its hash input and
can overwrite earlier records if reused for another folder. Preserve that index
until an explicit, tested migration; don't regenerate its IDs in place.

## Use prior analysis as research context

Search existing collections and fetch the underlying artifacts before making
connections. Separate visible readings, narrated claims, human corrections and
model hypotheses. Cite fully qualified source references in answers. Match
uncertain spellings with variants; matching names alone do not establish identity.
Carry contradictory evidence and unresolved dates forward.

Keep first-pass transcription faithful to the new source. Context from another
folder can support an explicitly sourced alternative reading, not a silent change
to the original OCR or transcript. Human confirmation requires actual user or
reviewer confirmation, not a successful processing job.

## Scope and execution

The user wants repeatable knowledge capture now. A shared transcript/search viewer
and a question-answering agent are future work; build them when requested. The
local research desk already exposes transcripts and image text. The deployed
family viewer currently exposes photographs, not transcript/search features.

For authorized processing, use existing project resources and their established
credential handling. Verify actual targets, allowance and worker state. Older
Sprites may idle while services are registered; use bounded active execution,
checkpointing, quota backoff and persistent completion markers as documented.
Do not turn a usage limit into a loop of failed requests. Follow existing user
authorization; these documents introduce no new confirmation requirement.
