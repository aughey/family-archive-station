# Repeatable archive enrichment

For an explanatory account of the architecture, model tasks and agent scope,
see [Post-capture reconciliation and analysis](post-capture-reconciliation-and-analysis.md).

This is the procedure for subsequent scanned folders. The verified first run is
registered in [the archive catalog](archive-catalog.json). Its detailed command
history is in [the folder-one runbook](box1-folder1-enrichment.md).

The technique is reusable. Several current scripts still contain folder-one
configuration. This guide distinguishes the established method from adaptations
needed before processing another collection; it does not claim a generic runner
already exists. Use [the run record template](archive-run-template.md).

## Storage and evidence layers

| Layer | Purpose | Current implementation |
| --- | --- | --- |
| Acquisition | Original images, WAVs, sidecars and capture manifests | Local archive and private Box import |
| Canonical derived evidence | Complete narration JSON, image readings, provenance, coverage and hashes | Verified immutable ZIP in Box and Tigris |
| Research | Collection synthesis, story candidates and later cross-folder hypotheses | Versioned artifacts tied to source records |
| Retrieval | Rebuildable text projection for discovery | Pinecone full-text BM25; no semantic embeddings configured |
| Presentation | Human access to transcripts and selected images | Local research desk; shared family viewer currently serves photographs |

Search is a projection. A Sprite is working space. Neither replaces the saved
evidence bundle. Local results are ignored by Git, so the repository catalog
must retain durable bundle locators and hashes for another checkout or agent.

The authorized 20-folder Tigris run is documented in
[the v2 corpus run record](corpus-20261231-v2.md). Its uploader, worker and
collector use discovered collection/session identities and separate outputs;
they do not reuse folder-one Box destinations or legacy search IDs. This runner
is scoped to the frozen `box1-folder1` through `box1-folder20` batch, not a claim
that the older prototype commands below have become generic. Use folder-level
summaries as the research units, then compare folders with page-level evidence.

## Before the next folder

Record the actual collection ID, capture session ID, source Box root, original
local path, new run directory, pipeline version and publication destination.
Discover IDs from the authorized source or collection registry, not a guessed
folder name. Inspect a stopped session and count finalized images and every WAV,
including `unassigned/audio/` and pages without photographs.

For cross-folder work, qualify records as:

```text
<collection-id>/<session-id>/<relative-page-path>
box1-folder1/session-20261230T220007Z/documents/document-000001/pages/page-000002
box1-folder1/session-20261230T220007Z/unassigned/audio
```

Document/page numbering is only local to its session. Content hashes identify
binary content, not the historical identity of a page, person or event. Identical
content may occur in several source contexts; preserve each source occurrence.

### Folder-specific code that must be adapted

| File | Current assumption to replace or explicitly configure |
| --- | --- |
| `hackmas/batch.py` | `prepare()` collection and Box root; report and ZIP names |
| `hackmas/catalog.py` | Collection-specific research handoff heading |
| `hackmas/finish_batch.py` | Synthesis title, ZIP name, ID prefix/hash input, one main session, and mandatory supplemental-run argument |
| `hackmas/run_finish.py` | Remote manifest, main/supplemental output paths and worker service name |
| `hackmas/review_site.py` | Visible folder-one title |
| `hackmas/mirror_results.py` | Folder-one result-manifest prefix |

The present preparer already includes finalized unassigned audio. The first run
handled it as a separate supplement because it was discovered after dispatch.
Do not repeat that split unnecessarily, or assume every new run needs a separate
supplement. Its current finalizer needs adaptation for a single consolidated run.
Also handle unassigned records explicitly rather than grouping `unassigned/audio`
as a document called `audio` through path splitting.

**Do not index the next folder with the current legacy ID calculation.** It hashes
only pipeline version and relative page path; changing just the visible prefix
is insufficient for multiple sessions within a collection. New IDs must include
collection, session, page and processing version. Preserve existing records;
migrate legacy IDs only as a separate verified operation. The new searchable
projection should retain explicit collection/session/page fields and the durable
artifact locator. Match the actual index schema before adding fields.

Exercise these adaptations with synthetic fixtures for two collections and two
sessions that reuse `document-000001/page-000001`. Verify distinct identities,
correct labels/destinations, optional unassigned audio and cache isolation before
dispatching a paid corpus run. This is a required functional check, not a new
permission or deployment approval flow.

## Processing procedure

1. **Inventory and freeze the inputs.** Preserve page/document metadata, capture
   warnings, original hashes, audio durations and input paths. A session marked
   `complete_with_errors` requires carrying its warnings, not discarding it or
   describing capture as error-free. Choose a separate, new output directory.
2. **Select representative images.** The established rule is one finalized image
   per photographed page nearest the trigger `clock_ns`, ties by path, lexical
   fallback when timing is absent. Record the rule and candidate count. It is not
   a sharpness ranking; change the rule only as an explicit processing revision.
3. **Bind imported copies.** Read `_import-provenance.json`. Check selected local
   source hashes against it, retain upload hashes/sizes, and verify decompressed
   PNG IDAT content for recompressed copies. Verify downloaded bytes before use.
   Keep originals and upload copies separately identified.
4. **Transcribe all finalized narration.** Reuse `agent.transcribe` through the
   configured Deepgram connector. The established model is `nova-3`; requests
   contain at most 60 seconds / 16 MiB. Keep full-file duration coverage, word
   offsets, confidence and request IDs. Chunk speaker IDs are not global speaker
   identities. Empty recognition is an explicit result, not proof of silence.
5. **Save each successful unit immediately.** Use atomic writes and a validated
   cache. Resume the same frozen inputs/version; a changed source, model or
   recognition policy needs matching cache validation or a new run version.
   File-level retries can repeat accepted chunks after an interruption; preserve
   this limitation rather than claiming exactly-once provider calls.
6. **Analyze each document's selected images.** Keep image text, visual description,
   narration summary, names/dates/places, uncertainty and source references in
   separate fields. Validate exact page coverage and image-source mapping. Retain
   narration-only records. Perform faithful extraction before using prior-folder
   research for comparison; see [the retrieval guide](archive-retrieval.md).
7. **Synthesize with prior knowledge.** Consult registered earlier collections,
   search relevant terms/variants and fetch source evidence. Save cross-folder
   connections as sourced hypotheses, including contrary evidence. Keep the
   new collection's raw extraction independent and the synthesis versioned.
8. **Audit and package.** Check every expected transcript, duration and selected
   image mapping. Include acquisition metadata, source sidecars, tool/model
   provenance, warnings, recovery history and an artifact hash manifest. Validate
   all member hashes and the complete ZIP hash. Human review is a separate status.
9. **Publish and verify.** Save the derived bundle in the intended private Box
   review location and Tigris. Read back and compare checksums; save receipts.
   Publish a new revision rather than editing a finalized, checksummed package.
10. **Index saved evidence.** Upsert the globally scoped source records with
    version, verification status and durable artifact references. Verify the
    expected source-ID set and a meaningful content query. Publication/indexing
    retries consume saved artifacts, not another recognition pass.
11. **Expose and register the result.** Make every narration and image transcription
    available in the research desk/catalog. Update `local/private-archive/archive-catalog.json`, the
    run record and recovery notes. Mark complete only after coverage, durable
    publication and search verification; record partial/blocked stages explicitly.

## Operational lessons from the first run

- Existing resources: `archive-analyst` in `john-aughey` (CLI alias `personal`),
  Deepgram and Box connector gateways, `archive-narration` / `archive` in Pinecone,
  and the private Tigris bucket in the collection registry. Inspect state before
  reuse; consult the Fly skill when operating Fly/Sprites.
- The older analyst Sprite lacks connector-discovery commands. Its configured
  gateways worked. The viewer is a separate Sprite with its own access controls.
- A registered service did not keep the older analyst Sprite awake overnight.
  A bounded active exec watcher was used during processing. Verify actual
  progress; a service definition alone is not evidence of execution.
- Codex allowance exhausted during the first pass. Stop uncached requests when
  that happens, preserve successes, record the cause and back off. Verify allowance
  on resumption. Do not upgrade plans or silently substitute providers. If an
  already-authorized alternative is used, record its model/settings and treat
  changed recognition settings as a new processing revision.
- The supervisor may restart a completed finite worker. Persist pass completion,
  audit actual output coverage and honor the finalized-output guard. An already
  stopped worker is a valid state during completion.
- Default concurrency was four transcription tasks and two document tasks. These
  are first-run settings, not an instruction to maximize parallelism in every run.
- Use UTF-8 explicitly on Windows and Linux. Quote exact source text from JSON;
  CSV values may include spreadsheet formula-escaping apostrophes.
- Keep credentials in the established connector/local private configuration.
  Upload only selected application files and declared evidence. Do not copy the
  checkout, `.git`, authentication state or raw archive wholesale into a job.

The first-run commands and pinned identifiers remain historical examples. New
collections need their own recorded configuration; copying a completed workspace
or bypassing its finalized-output guard is not a supported way to create a new run.
