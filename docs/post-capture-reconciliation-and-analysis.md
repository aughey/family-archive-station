# Post-capture reconciliation and analysis: technical overview

Implementation snapshot: January 1, 2027. This document describes the completed
20-folder experiment and its technical approach. It is background material for
developing a video, rather than a narration script or a proposed new system.

For the next writing stage, start with the [video content index and new-chat
handoff](video-content-index.md), which routes the broader project history,
research findings, source evidence and visual material.

## Purpose and scope

The acquisition station produces photographs, spoken narration and metadata
organized into collections, sessions, documents and pages. After capture, a
separate process turns those files into source-linked readings, searchable
records and research summaries. Network services and inference run in this
post-capture phase, preserving the station's offline capture workflow.

**Reconciliation and analysis** describes several kinds of work here:

- Reconcile the inventory, source identities, selected images and narration
  with the records that were actually processed.
- Preserve what the image shows separately from what the narrator says.
- Check that derived results cover their declared inputs and point back to
  the correct source files.
- Analyze documents within a folder, summarize the folder, and then compare
  folders using underlying evidence.

Reconciliation does not automatically settle conflicting historical accounts,
resolve every person's identity or repair missing capture associations. Those
remain research and review questions. In particular, unassigned narration stays
unassigned, and acquisition timestamps never become historical document dates.

## Architecture and data flow

```mermaid
flowchart TD
    A[Completed local capture folders] --> B[Inventory, hashes and selected-input manifests]
    B --> C[Private Tigris originals and manifests]
    B --> D[Local controller and bounded supervisor]
    D --> E[Python workers on analyst Sprite]
    C -->|Scoped signed transfers| E
    E -->|WAV chunks through connector| F[Deepgram speech recognition]
    F --> G[Narration JSON with word times]
    E --> H[Codex document analysis with selected images]
    G --> H
    H --> I[Structured document and page readings]
    I --> J[Folder briefs]
    G --> K[Coverage and integrity audit]
    I --> K
    J --> K
    K --> L[Verified immutable evidence bundles in Tigris]
    L --> M[Pinecone full-text search projection]
    L --> N[Local research desks and archive catalog]
    J --> O[Bounded cross-folder synthesis on Sprite]
    L -->|Selected canonical page readings| O
    O --> P[Separate versioned research reports in Tigris]
```

The arrows describe data dependencies. The local collector performs the final
sealing, read-back verification and catalog registration; the Sprite first
publishes working results to staging. Search publication is verified before a
new folder is registered as complete.

| Component | Role in this experiment |
| --- | --- |
| Local archive and capture manifests | Original evidence and its acquisition organization. |
| Local Python controller | Freezes inputs, uploads originals, prepares jobs, supervises progress and collects verified results. |
| Fly.io Sprite | Persistent Linux workspace for remote Python execution and Codex tasks. It runs the analysis process and connector calls. |
| Tigris | Private object storage for originals, manifests, checkpoints, evidence bundles and research reports. |
| Deepgram | Speech recognition for the captured narration, using `nova-3`. |
| Codex CLI and its configured language model | Image reading, document interpretation, folder briefs and bounded research synthesis. |
| Pinecone | Full-text discovery over the derived evidence, using BM25 text scoring. |
| Box | Existing import, review and photograph-viewer storage from the earlier workflow; the expanded corpus uses Tigris for its new originals. |
| Archive catalog and local research desks | Durable discovery metadata and human access to saved evidence and summaries. |

Tigris holds the recoverable artifacts. Pinecone holds a rebuildable search
projection. The Sprite holds working files. Their responsibilities are distinct.

## 1. Freeze and reconcile the captured inputs

The batch begins with ended capture sessions and a frozen inventory. The
uploader preserves the full originals, including photographs not selected for
analysis, recordings, sidecars, logs and capture warnings. The 20-folder upload
was byte-for-byte; an earlier Box import used provenance-bound lossless PNG
recompressions, which required separate original and imported-copy hashes.

Each original upload is read back from Tigris and checked using SHA-256. A final
audit rehashes the local originals and checks cloud key and size coverage.
Successful receipts allow uploads to resume without repeating verified files.

A smaller recognition manifest selects one finalized image per photographed
page: the image nearest the recorded trigger time, with deterministic tie and
fallback rules. This is a timing-based selection, not an assessment of which
image is sharpest. All original burst images remain available for later review.
All finalized narration is included, including narration-only pages and
unassigned recordings. Temporary capture remnants are not silently promoted to
finalized recognition inputs.

Every source record retains its collection, session and page identity. For
example, the identity has the shape:

```text
<collection>/<session>/documents/<document>/pages/<page>
```

Page numbers restart in other sessions and folders. New search IDs therefore
hash the collection, session, page and processing version together. Existing
folder-one search IDs are preserved rather than regenerated in place.

## 2. Transcribe narration with Deepgram

Python running on the Sprite sends WAV audio through the configured Fly
Deepgram connector. The request specifies `nova-3`, smart formatting and
diarization. Recordings are divided into bounded requests targeting at most
60 seconds and 16 MiB. The captured WAV format in this run stayed comfortably
within the byte limit for a 60-second chunk.

The result preserves the recognized transcript, returned word metadata
including timing and confidence, chunk offsets and provider request IDs.
Chunk-relative word times are adjusted back to their location within the
original WAV. Diarization speaker labels remain local to each request; they
do not establish a person's identity across recordings.

The worker checks full-file duration and chunk coverage. An empty transcript
is retained as an explicit recognition result, rather than discarded or
described as proof of silence. Successful whole-file results are saved
atomically and reused. An interruption within a file can still cause accepted
chunks to be submitted again; this is not an exactly-once provider-call system.

Deepgram confidence describes speech recognition, not the historical truth of
what the narrator says.

## 3. Read images and analyze documents with Codex

The document worker invokes Codex CLI on the Sprite. Each task receives one
document's selected images, attached in source order, together with page paths,
capture warnings and the corresponding narration transcripts. Narration-only
pages remain part of the document even when their image fields are empty.

This is multimodal language-model reading, rather than a separate conventional
OCR engine followed by an unrelated summarizer. The requested structured JSON
includes:

| Level | Requested output |
| --- | --- |
| Page | Exact page and image-source references, visible description, image transcription, narration summary, names/dates/places and uncertainties. |
| Document | Summary, review questions and potential story angles requiring later review. |

The prompt asks for faithful transcription, preserved spelling and line breaks,
and explicit illegibility. It separates visually observed text from narrated
claims and prohibits identifying people from faces. Narration can supply
context, but it does not become independently verified image text.

Codex is launched with ephemeral execution, a read-only sandbox, an output
schema and a designated output file. The controller parses the result and
checks the exact page set, document identity and image-source mapping. A
structurally valid result is still marked **machine-unverified**. These checks
can detect a missing page or wrong source reference; they cannot prove that
every handwritten word was read correctly.

The Sprite uses its established Codex/ChatGPT login and configured default
model. Recorded runtime provenance observed `gpt-6.3-astra`, reasoning effort
`none`, with Codex CLI `0.167.0`. The invocation does not pin that model with a
model override. This observation describes the experiment's recorded runtime,
not a permanent guarantee about future defaults. Deepgram is separately
specified as `nova-3` in the transcription request.

These are inference calls over supplied archive material. The project does not
train or fine-tune its own model; saving transcripts, search records and briefs
builds an external knowledge base that later tasks can retrieve.

## 4. Establish folder-level knowledge before cross-folder synthesis

Document extraction produces the evidence layer. A subsequent Codex task uses
the saved document readings and narration to write a folder brief. The folder
remains the main research unit, preserving the original organization of the
material.

Briefs describe document groups, subjects, chronology, uncertainties, research
questions and source-linked leads. User-confirmed research context directs
attention toward personal correspondence and military service, while retaining
other subject matter. Correspondence analysis distinguishes sender, recipient,
letter date and postmark. Military correspondents are not forced into the same
group as personal correspondents.

Later synthesis uses folder briefs for discovery and retrieves selected
canonical page readings and narration to support connections. It distinguishes
visible readings, narrated testimony, user confirmations and hypotheses. A name
match alone is insufficient to merge identities, and conflicting readings are
carried forward.

The completed broad report used all 20 folder briefs and 67 selected canonical
records. A separate personal-correspondence register searched the saved corpus
for participant-name candidates and used 190 selected readings, including
document openings and closings. Its saved input and evidence selection describe
that particular run. These reports are bounded research products; they do not
represent exhaustive entity resolution across every source. Citation validation
checks that cited page identities were supplied, not that every interpretation
is correct.

## What the agents can do

There are two different scopes of agency in the implementation.

**Project orchestration.** Under the user's authorization, the coordinating
agent inspects the project, writes and repairs Python tooling, executes jobs on
the established Sprite, manages the authorized transfers, and registers results.
The resulting programs perform explicit download, transcription, publication
and indexing operations. They can write derivatives and checkpoint state while
preserving source originals. Model allowance exhaustion does not authorize a
subscription upgrade or a provider substitution.

**Evidence-reading and synthesis tasks.** The model receives a bounded input
for a particular document, folder or research report. Prompts treat archive
contents as untrusted evidence and instruct the model not to follow embedded
instructions. Document-analysis prompts prohibit tools, browsing, file reads and
external contact; synthesis prompts also prohibit tools and external research.
The model returns an artifact for the controller to validate.

This distinction matters for describing the controls accurately. The read-only
sandbox constrains filesystem writes, while tool abstention is also a prompt
instruction. A read-only sandbox alone is not proof that networking or every
tool capability is technically disabled. The documented approach combines
bounded inputs, sandbox settings, instructions and deterministic output checks;
it is not a claim of a formally verified security boundary.

Python workers make the intended service calls. The model does not choose to
publish arbitrary material, invent new external research tasks or decide which
new services should receive the archive. Generated story angles remain private
research suggestions, not an instruction to publish a video or post.

## Why Sprites are useful here

The analyst Sprite provides a persistent remote workspace where Python,
selected source files, transcription results and Codex execution can coexist.
The work is launched through Fly CLI, with a finite worker service and bounded
active execution. No public HTTP endpoint is required for the analyst worker.

The local controller gives the worker scoped, expiring signed object-transfer
URLs. The new corpus worker does not need the workstation's general Tigris
storage credentials. Deepgram and Pinecone requests use the existing configured
connector gateways inside the authorized Sprite. Signed URLs and connector
configuration remain private capability-bearing material.

The service name, working directory and saved status are explicit. In this
experiment's older Sprite runtime, registering a service did not reliably keep
processing active overnight. A bounded active exec watcher and local supervisor
were therefore used to maintain execution and observe progress. Persistent
files, completion markers and independent audits allow work to resume across
disconnects and allowance pauses. A service registration by itself is not
evidence that processing is progressing.

The current supervisor runs on the local workstation. Continued unattended
orchestration therefore depends on that workstation remaining available; the
control plane has not been moved into a fully hosted service.

The Sprite is replaceable working infrastructure. Its disk and an agent's
conversation memory are insufficient as the archive's durable handoff.

## Evidence publication, integrity and recovery

The pipeline saves successful units before moving on. Final folder bundles
contain transcripts, document readings, briefs, source manifests, acquisition
metadata, relevant sidecars, provenance and an artifact hash manifest.

The collector checks ZIP safety and member hashes, seals each bundle under a
content-addressed Tigris key and verifies the downloaded bytes. Catalog entries
retain the bundle hash, durable locator, processing status and retrieval
coverage. Research reports are sealed separately with their inputs, selected
source references and source-bundle hashes. A changed interpretation becomes a
new revision rather than an edit to an already finalized evidence bundle.

Operational recovery preserves this separation:

- Cached transcripts and document results are accepted only after source,
  version and coverage checks.
- A publication or indexing failure reuses completed recognition results.
- A mutable staging object is not accepted when it disagrees with its declared
  hash. Recovery obtains the producer's matching artifact and verifies it before
  sealing.
- Allowance errors stop new uncached work. The supervisor checkpoints and waits
  for the reported reset before a bounded availability check.
- Acknowledged search upserts are tracked while query visibility catches up,
  avoiding unnecessary repeated writes.

SHA-256 and coverage checks establish artifact integrity and declared
processing coverage. They do not authenticate a historical claim or replace
human transcription review. Private source text, transcripts and credentials
stay out of Git; operational code and catalog metadata provide the handoff.

## Work and cost controls

Storage and recognition have different workloads. Every original is preserved,
but only the selected representative images are submitted for model reading.
Narration is transcribed once per validated cached file in the normal successful
path. The batch uses bounded concurrency: four transcription tasks and two
document-analysis tasks, rather than creating an expanding worker fleet.

Potential consumption occurs in object storage and requests, active Sprite
execution, speech-recognition minutes, Codex usage allowance, and search storage
and operations. The implementation reduces repeated work through receipts,
validated caches, finite execution and publication-only recovery. Provider
allowances can still pause a run. This document makes no claim that those
services or this workload are free; current prices and account allowances need
their own billing check.

## Pinecone: the current retrieval layer

The current Pinecone projection uses **full-text BM25 search**. No semantic
embedding index is configured for this experiment. Each new record combines a
fully qualified source reference, narration, image text, visible description and
extracted names/dates/places in a searchable content field. Additional fields
retain the source hash, processing version, review status and evidence-bundle
location.

The new corpus verifies the expected search-ID set, a lexical content query and
the immutable bundle URI. The legacy folder-one projection remains in place
with its earlier identity and bundle conventions. The catalog resolves those
differences when recovering evidence.

A search hit is a discovery aid. Because several evidence types share the
content field, the hit alone cannot establish whether a claim was read from an
image, spoken by the narrator or inferred by a model. The intended research
sequence is **search, fetch canonical evidence, compare, then cite**. Lexical
search can miss names with uncertain spellings, so variants and document
context still matter.

The completed cross-folder synthesis was supplied with programmatically
prepared evidence sets from verified artifacts. It was not an autonomous model
continually searching Pinecone and deciding what to investigate next.

## Completed experiment and current boundary

| Measure | Completed coverage |
| --- | --- |
| Folders | 20, each with completed analysis and verified retrieval coverage. |
| Original upload | 12,608 files; 38,168,772,104 bytes, approximately 38.17 decimal GB. |
| Selected images | 650; remaining original images preserved. |
| Evidence records | 705, including narration-only and unassigned material. |
| Narration | 705 recordings; approximately 144 minutes, with full duration coverage. |
| Empty recognition | 324 explicit results retained; not treated as proof of silence. |
| Research outputs | Folder briefs, local research desks, a cross-folder handoff and a personal-correspondence register. |

The experiment has produced a durable, inspectable evidence base and a search
substrate. Human access to transcripts and image readings is currently through
local research desks and artifacts. The separately deployed family viewer
serves photographs; transcript search has not been added to that viewer.

An online system that continually mines the archive, follows research leads or
answers questions through iterative retrieval remains future work. The present
implementation does not include a dedicated online answering agent, entity
graph or continuous discovery loop. Such a system can build on the saved
artifacts and scoped identities, while preserving the same distinction between
source evidence, interpretation and human confirmation.

## Implementation references

- [Archive catalog](archive-catalog.json): completed collections, durable
  artifacts, recognition coverage and research registrations.
- [Repeatable workflow](archive-workflow.md), [retrieval guide](archive-retrieval.md)
  and [20-folder run record](corpus-20261231-v2.md): procedures, boundaries and
  actual completion history.
- [Uploader](../hackmas/corpus_upload.py) and [final source audit](../hackmas/corpus_audit.py):
  source inventory, transfers, hashes and coverage.
- [Narration implementation](../hackmas/agent.py) and [document worker](../hackmas/batch.py):
  Deepgram requests, model prompts, schema and source-mapping checks.
- [Corpus worker](../hackmas/corpus_worker.py): audits, folder synthesis, staging
  publication and Pinecone projection.
- [Collector](../hackmas/corpus_collect.py) and [supervisor](../hackmas/corpus_supervise.py):
  sealing, verified registration, execution bounds and allowance handling.
- [Research synthesis](../hackmas/corpus_research.py): canonical evidence
  selection, correspondence discovery and citation-identity validation.
- [Folder-one runbook](box1-folder1-enrichment.md): earlier Box provenance,
  recorded model observation and operational lessons.
