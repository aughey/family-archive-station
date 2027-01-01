# Video content index and new-chat handoff

Snapshot: January 1, 2027. Repository: `C:\sandbox\johnl`.

**Start here when developing a social video about the family-archive experiment:
what we built, why, how it works, what happened and what comes next.** This is
the routing document for that work, not a script. Follow the links for the
specific topic being developed; there is no need to rediscover the project by
searching the repository.

## Starter instruction for a new chat

> Read `C:\sandbox\johnl\docs\video-content-index.md` as the entry point for
> developing video content about this experiment. Follow its recommended reading
> order, then use the topic and evidence maps as needed. Distinguish implemented
> behavior, verified results, research hypotheses and future work. Ground
> technical claims in the implementation and completed run records. Keep private
> source material private. Help develop the video from these sources; the
> technical overview and older project descriptions are reference material,
> not an already approved script or final creative brief.

If the new chat has the same project filesystem, this single file is sufficient
to locate the material. If it does not, the links alone do not grant access:
provide the linked documents or reconnect the project. Private results under
`local/` are ignored by Git and will not appear in a fresh checkout.

## Read these first, in this order

| Order | Source | What to get from it |
| --- | --- | --- |
| 1 | [Post-capture reconciliation and analysis](post-capture-reconciliation-and-analysis.md) | Main technical explanation: data flow, Sprites, Deepgram, Codex, agent scope, Tigris, Pinecone, controls and current limits. Includes a Mermaid architecture diagram. |
| 2 | [20-folder run record](corpus-20261231-v2.md), especially its completion record | What actually ran, scale, source preservation, verified publication, interruptions and recovery. Earlier progress entries are historical snapshots. |
| 3 | [Private folder research index](../local/hackmas/corpus-20261231-v2/research-index.md) | All 20 folder briefs and research desks, plus the two completed research reports. This is the entry point for examples and family-history content. |
| 4 | [Archive retrieval guide](archive-retrieval.md) | How to turn a research lead into source-backed content; evidence types, citations and uncertainty. |
| As needed | [Acquisition README](../README.md), [measured validation](validation.md) and [performance measurements](performance.md) | Capture workflow, actual hardware observations and engineering context. Use these when the video includes the acquisition station. |

The [archive catalog](archive-catalog.json) is the authoritative locator and
coverage register. The index above is easier to browse; the catalog supplies
exact local paths, durable artifact locations, hashes and processing versions.

## Topic-to-source map

| Video topic or writing question | Go directly to | Use and qualification |
| --- | --- | --- |
| Why build this? What problem were we addressing? | [Project mission](../archive-acquisition-epd.md#1-mission-and-scope), [initial experiment framing](../HACKMAS.md) | Preserving family documents together with spoken context; moving from capture to source-linked research. The EPD is a design brief, and the Hackmas framing describes an earlier stage. |
| What does the operator actually do during capture? | [README](../README.md), [document/page contracts](contracts.md#document-and-page-workflow) | Document handling, narration, controls, local files and dashboard. Check current workflow rather than relying on the original independent-collectors design alone. |
| What equipment and performance can we honestly describe? | [Measured validation](validation.md), [Pi capture measurements](performance.md), [audio setup](audio-devices.md) | Separate tested hardware and measured performance from EPD targets. Do not present an uncompleted hardware acceptance check as passed. |
| What does “reconciliation and analysis” mean? | [Technical overview](post-capture-reconciliation-and-analysis.md#purpose-and-scope) | Inventory/source reconciliation, evidence separation, coverage checks, document analysis, folder briefs and cross-folder synthesis. |
| What is the overall architecture? | [Data-flow diagram and component table](post-capture-reconciliation-and-analysis.md#architecture-and-data-flow) | The preferred diagram source for the video. Adapt it into a visual if useful; retain the local-controller and canonical-storage distinctions. |
| Why Sprites? What runs there? | [Sprite execution explanation](post-capture-reconciliation-and-analysis.md#why-sprites-are-useful-here), [supervisor code](../hackmas/corpus_supervise.py) | Remote Python and Codex workspace, connector calls, persistent checkpoints, bounded execution and a local supervisor. |
| How are spoken notes transcribed? | [Deepgram explanation](post-capture-reconciliation-and-analysis.md#2-transcribe-narration-with-deepgram), [implementation](../hackmas/agent.py) | `nova-3`, chunked audio, word timing/confidence, diarization limitations and explicit empty results. |
| How are handwriting and photographs read? | [Document analysis explanation](post-capture-reconciliation-and-analysis.md#3-read-images-and-analyze-documents-with-codex), [document worker](../hackmas/batch.py) | Selected image attachments plus narration, structured model output, separate evidence fields and coverage validation. |
| Which language model was used? | [Model provenance discussion](post-capture-reconciliation-and-analysis.md#3-read-images-and-analyze-documents-with-codex), [recorded runtime observation](box1-folder1-enrichment.md) | Codex used its configured default and existing ChatGPT login. The recorded model observation is not a hard-coded model guarantee. No training or fine-tuning was performed. |
| What are agents allowed to do? | [Agent scope and controls](post-capture-reconciliation-and-analysis.md#what-the-agents-can-do), [project instructions](../AGENTS.md) | Distinguish the coordinating agent and Python orchestration from bounded model-reading tasks. Prompt prohibitions and a read-only sandbox are different controls. |
| Why Tigris, and what happened to Box? | [Storage and run details](corpus-20261231-v2.md#storage-and-identity), [dated capacity/cost review](archive-storage-costs.md) | New full-corpus originals and verified artifacts use Tigris; earlier Box imports and the photograph viewer remain. Pricing and account balances are dated observations. |
| What is Pinecone doing? | [Retrieval explanation](post-capture-reconciliation-and-analysis.md#pinecone-the-current-retrieval-layer), [index implementation](../hackmas/corpus_worker.py) | BM25 full-text search projection; no configured semantic embeddings. Search is not canonical evidence or an autonomous research loop. |
| How did the experiment grow from one folder to 20? | [First-folder results](box1-folder1-results.md), [first-folder runbook](box1-folder1-enrichment.md), [20-folder run](corpus-20261231-v2.md) | Prototype, adaptations for distinct identities, expanded storage, preserved successful recognition and final completion. |
| What went wrong, and how did we recover? | [Operational history](corpus-20261231-v2.md), [recovery explanation](post-capture-reconciliation-and-analysis.md#evidence-publication-integrity-and-recovery) | Allowance pauses, inactive legacy Sprite execution, staging/hash disagreement, source-ID normalization, search visibility and the final research-preparation bug. Each was handled without discarding verified prior work. |
| How do we control repeated work and consumption? | [Work and cost controls](post-capture-reconciliation-and-analysis.md#work-and-cost-controls) | Representative images, bounded concurrency, receipts, validated caches, finite execution and publication-only recovery. Avoid claiming exactly-once provider calls. |
| What did we learn about the family material? | [Personal-correspondence register](../local/hackmas/corpus-20261231-v2/correspondence/corpus-research.md), [combined research report](../local/hackmas/corpus-20261231-v2/research/corpus-research.md) | Source-cited findings, possible identities, reciprocity, military chronology and contradictions. Treat interpretations as machine-unverified. |
| What is still future work? | [Current boundary](post-capture-reconciliation-and-analysis.md#completed-experiment-and-current-boundary), [retrieval guide](archive-retrieval.md), [viewer README](../archive_viewer/README.md) | Online iterative mining/answering, shared transcript search, entity resolution and further human review. Do not present these as deployed. |

## Verified facts for the writer's fact sheet

These describe the completed run, not a forecast. Check the catalog if the
project has changed since this snapshot.

| Fact | Recorded result | Evidence location |
| --- | --- | --- |
| Completed folder analyses | 20 | Catalog `collections[].processing_status`; run completion record. |
| Originals uploaded and verified | 12,608 files; 38,168,772,104 bytes, approximately 38.17 decimal GB | Run record; catalog `ingest_runs` and its final audit locator. |
| Images selected for analysis | 650 | Catalog per-collection counts; originals beyond the selection remain preserved. |
| Evidence records | 705, including narration-only and unassigned records | Catalog counts and completion registration. These are not 705 unique historical documents. |
| Narration processed | 705 recordings; approximately 144 minutes | Catalog `narration_coverage`. |
| Empty recognition results retained | 324 | Catalog `narration_coverage`; not proof that the audio is silent. |
| Broad synthesis inputs | 20 folder briefs and 67 selected canonical records | Private `research/research-input.json` and `research/evidence-selection.json`. |
| Personal-correspondence register inputs | 190 selected readings following corpus-wide candidate discovery | Private `correspondence/research-input.json` and `correspondence/evidence-selection.json`. |
| Completed research publications | Broad handoff plus personal-correspondence register | Catalog `research_runs`; private publication receipts. |

The dated [storage review](archive-storage-costs.md) predates the full upload.
Its tiny Tigris inventory and invoice preview are not the final corpus size or
the total cost of the completed experiment. Recheck prices and billing before
using present-tense pricing or a final dollar claim in the video.

## Research content and the exact evidence behind it

All paths below are relative to the repository root unless linked otherwise.
The private run root is `local/hackmas/corpus-20261231-v2/`.

| Material needed | Exact entry point |
| --- | --- |
| Browse all folders and their briefs/desks | [research-index.md](../local/hackmas/corpus-20261231-v2/research-index.md). |
| Main cross-folder findings and military chronology | [research/corpus-research.md](../local/hackmas/corpus-20261231-v2/research/corpus-research.md). |
| Personal letters, directions, dates, identities and reciprocity | [correspondence/corpus-research.md](../local/hackmas/corpus-20261231-v2/correspondence/corpus-research.md). This is the more detailed personal-correspondence source. |
| User-confirmed research focus and its limits | [research-focus.json](../local/hackmas/corpus-20261231-v2/research-focus.json). Do not promote later model hypotheses to user confirmations. |
| Focused re-analysis of the first folder | [prior-folder1/focus-brief-v1.md](../local/hackmas/corpus-20261231-v2/prior-folder1/focus-brief-v1.md). |
| First-folder evidence and research desk | [First-folder results directory](../local/hackmas/box1-folder1-review/) and [research desk](../local/hackmas/box1-folder1-review/research-desk.html). |
| Later folders' exact evidence directories | Catalog `collections[]`: select `collection_id`, then use `local.results_directory` or `local.research_desk`. The all-folder index links the briefs and desks directly. |
| Evidence selection and citation validation for either report | Its adjacent `research-input.json`, `evidence-selection.json` and `research-validation.json`. |
| Cloud publication verification for either report | Its adjacent `publication-receipt.json`; durable locators also appear under catalog `research_runs`. |
| Overall completion proof | [completion-verification.json](../local/hackmas/corpus-20261231-v2/completion-verification.json), [completion-receipt.json](../local/hackmas/corpus-20261231-v2/completion-receipt.json), and catalog `completion_runs`. |

Select any family-history example privately from the authorized research reports.
Source content and subject-to-folder mappings require separate publication review.

### Follow a citation without searching

1. Copy the fully qualified collection/session/page citation from the report.
2. Find that collection's entry in `local/private-archive/archive-catalog.json` and open its
   `local.results_directory`.
3. Open `documents/<document-id>.json` and locate the cited page in its `pages`
   array. It separates image transcription, description, narration summary and
   uncertainty. Use canonical JSON for exact wording; CSV views may contain
   spreadsheet formula escaping.
4. In `source-manifest.json`, the same page identifies its image path and audio
   assets. An audio asset's SHA-256 selects `transcripts/<sha256>.json`, containing
   full recognized narration and word times. Unassigned audio has its own record
   and must not be assigned to a letter or historical speaker.
5. For an image or original recording, use the manifest's path beneath
   `D:/archive/<collection>/<session>/`. The local research desk can also expose
   the selected photograph alongside the readings. Check original context before
   turning an uncertain reading into a video assertion.
6. If local derivatives are missing, use the catalog's durable bundle locator
   and hash, then follow the [recovery procedure](archive-retrieval.md#recover-a-prior-run-when-the-local-copy-is-missing).
   Recovery does not require another model-analysis pass.

## Visual and demonstration source map

| Possible video element | Where to prepare it | What exists and what still needs production |
| --- | --- | --- |
| Architecture graphic | Mermaid diagram in the technical overview | Diagram source exists; animation or a video-ready render is a production task. |
| Acquisition interface | README, current `dashboard/` application, document/page contracts | Software exists. Hardware footage or a recorded operator demonstration is not indexed here as an already produced clip. |
| Folder-to-document-to-page organization | Private folder research index and selected research desk | Suitable for a prepared walkthrough. Preserve collection/page labels while avoiding private paths or records on screen unintentionally. |
| Photograph beside derived reading | Selected folder's research desk and canonical JSON | Existing evidence supports this comparison; choose and review the exact page before recording. |
| Spoken context becoming text | Source manifest, original WAV and its transcript JSON | Source audio and word timing exist. No edited audio/video excerpt is implied. |
| Search demonstration | Retrieval guide and `hackmas/cloud.py`; index details in `corpus_worker.py` | Programmatic full-text search exists. There is no deployed transcript-search interface to film as though already built. |
| Verification/recovery graphic | Run record, catalog, artifact manifests and completion proof | Use sanitized counts/statuses or a recreated illustration. Private logs and configuration can contain capabilities or sensitive material. |
| Family-history example | Cited correspondence or military report entry and its source page | Findings and photographs exist; selection, factual review, redaction and inclusion in the video remain editorial work. |

Do not expose signed transfer URLs, connector configuration, authentication
state or viewer share tokens in screenshots. Review addresses, signatures,
government/service identifiers, medical details and third-party testimony in
any personal document selected for public display. Existing private access does
not itself establish publication rights or factual verification.

## Claims and boundaries to preserve

- Capture is offline; cloud transfer and inference happen afterward.
- The orchestrating agent and Python code perform authorized operations. The
  evidence-reading model receives bounded tasks; its prompt restrictions and
  sandbox settings should be described accurately.
- The Sprite is working infrastructure; verified object-storage bundles and the
  catalog are the durable record.
- Pinecone uses full-text BM25 here. It is not a configured semantic vector
  index, and the current reports did not come from a continuous online miner.
- The deployed family viewer serves photographs. Transcript/search views are
  local, and the proposed online mining/answering system is future work.
- Completed processing, verified bytes and valid citation identities do not
  imply perfect OCR, proven historical interpretation or human approval.
- Distinguish the 20-folder corpus from earlier limited tests. The EPD,
  `HACKMAS.md`, `hackmas/README.md` and `hackmas/NETWORK-PIPELINE.md` contain useful
  historical framing or proposals; use the completed run record and technical
  overview for current implementation claims.

## Creative decisions for the next stage

The user has requested preparation for a social video about this experiment,
with its technical approach explained. A final audience, platform, duration,
tone, narrator format, call to action and balance of family story versus
engineering have not been fixed in this handoff. Those are the next creative
decisions. No final script, storyboard, selected public excerpts or edited video
is registered here.

## Produced video assets — v1

The supplied eight-scene Hack-mas storyboard now has a local production package
at `local/video/hackmas-2026-v1/`. Start with its `index.html` review gallery and
`README.md` editor guide. A portable delivery ZIP is at
`local/video/family-archive-video-assets-v1.zip`.

The package contains two animated title cards, the capture/architecture/results/
iteration graphics, five alpha overlays, prepared saved-evidence inserts, a
labeled future-interface concept and a recording of the actual dashboard with
explicitly simulated inputs. MP4 inserts are 1080p/24 fps; animated overlays are
ProRes 4444 MOV with transparent PNG stills. Editable HTML Canvas sources,
provenance, media validation and delivery hashes accompany the renders.

The primary research graphic is generic. A separate optional correspondence
example quotes selected canonical greetings/closings with full page references;
it remains a machine-unverified research lead, not an approved historical
discovery. Editorial selection, narration recording, original camera footage and
the final combined video edit remain separate production steps. Private source
excerpts and all rendered media stay in ignored `local/` rather than Git.

Use this file to assemble the narrative and its source-backed examples. When
new video artifacts are created, add their paths and review status here so this
remains the single entry point for subsequent chats.

## Public project page and technical articles

The companion website is authored in the separate checkout
`C:/sandbox/augheywebsite/`. The stable public route is
`https://aughey.com/projects/family-archive/`. The website was committed and
pushed under explicit user authorization, and GitHub Pages deployment was
verified. The landing page is
`projects/family-archive/index.html` in that checkout, with companion articles
under `capture/`, `architecture/`, and `evidence/`.

The page tells the first-person project story, reports the completed experiment,
and links its technical notes and public source code. The homepage and project
index link to it. A social preview image and metadata accompany the page.
Published films can be added to `projects/family-archive/videos.json`; see the
adjacent `README.md` for maintenance instructions. No private archive images,
letters, narration or research excerpts were copied into the website.

Local website review screenshots and focused browser/link checks are saved in
`local/website-family-archive/`. The pages passed desktop/mobile layout checks
and empty/published/unavailable video-list checks.

## Complete Fly.io technical films — v1

Two complete narrated technical films are published at the project page's
`#films` section, with written transcripts at
`https://aughey.com/projects/family-archive/films/`:

- **How the Family Archive uses Fly.io** — approximately 3:55; the capture /
  controller / Sprite / Deepgram / Codex / Tigris / Pinecone architecture.
- **Sprites connectors and recoverable archive processing** — approximately
  2:52; gateway calls, the Pinecone custom API connector, scoped Tigris
  transfers, Codex login, the earlier Box workflow and recovery semantics.

The complete private production run is `local/video/fly-integration-v1/`:
`index.html` reviews the films, `README.md` explains deliverables, and `source/`
holds editable Canvas layouts and render/assembly scripts. The portable package
is `local/video/family-archive-flyio-technical-films-v1.zip`. Captioned and clean
1080p/24 fps masters, narration MP3s, English subtitle files, chapter text and
transcripts are retained under the run's `final/` directory.

Narration was generated through the user's configured **ElevenLabs MCP** using
its existing OAuth connection: the professional library voice **Frank — Deep
Documentary Narrator**, with **eleven_v4**. Provider-default alternate takes
were retained and a take was selected autonomously under the user's request to
produce the complete films without further help. Selected audio was transcribed
through ElevenLabs Scribe for word-timed captions. Paid calls are checkpointed;
the original archive's recognition jobs were not repeated.

The films contain original conceptual graphics and source-derived relative
request paths. No private family evidence, signed object URLs, connector IDs,
or credentials were published. Provider receipts may contain expiring media
capabilities and stay in ignored local storage; they are excluded from the
portable ZIP and website.

Website commit `cb3aff2` published the initial project pages. Commit `cc729a6`
published both films, caption tracks, native players and transcripts. GitHub
Pages run `53199080550` completed successfully. Public HTML/JSON/JS/VTT content
was matched to the checkout, and both public MP4s were verified by full SHA-256
comparison and HTTP 206 byte-range responses. Local media checks fully decoded
all four masters; integrated narration loudness measured approximately
−16.15 / −16.09 LUFS. Playback, seeking, captions, fallback links and responsive
layouts passed website checks. See the run's `validation.json` and
`website-deployment.json` for the saved verification.

## Complete AI analysis / agent-pattern film — v1

The third companion film, **Inside the AI analysis pipeline: Codex, prompts,
and bounded agents**, is approximately **5:34**. Its separate production run is
`local/video/ai-analysis-v1/`, with captioned and clean masters under `final/`,
an editable Canvas viewer in `source/player.html`, and a portable package at
`local/video/family-archive-ai-analysis-v1.zip`.

The film explains scripted fan-out/fan-in document processing and hierarchical
synthesis, rather than implying model-driven delegation or an agent SDK. It
shows ordered image/narration inputs, verified prompt excerpts, an abridged
Codex CLI invocation, the JSON fields, controller-side coverage/source checks,
folder briefs and the bounded 67-/190-record research selections. It keeps
coordinator operations, reading-task instructions, sandbox controls, saved
artifacts and historical review distinct.

Prompt excerpts and fields were checked against `hackmas/batch.py`,
`hackmas/corpus_worker.py` and `hackmas/corpus_research.py` at archive source
commit `a7a2624221c01795f730abf2aee4a1034e7fa0ae`. Source file hashes and
transcript checks are saved in the media run's `provenance.json`. The film uses
the same ElevenLabs MCP voice/model and caption workflow as the preceding
technical films. No private family material or provider capabilities are
included in the film, public site, or portable package.

Website commit `3e19ab4` adds the new film as the first native player and its
transcript at `/projects/family-archive/films/#analysis`, including source links
pinned to the archive implementation revision. Full decoding, duration, frame
rate, captions and loudness checks passed for both masters; website checks
passed across four widths and all three native players. GitHub Pages run
`53200582145` completed successfully. Public transcript/JSON/VTT content matched
the checkout; the new public MP4 matched its source SHA-256, returned HTTP 206
byte ranges, and passed browser playback/seeking with English captions showing.
The live deployment receipt is `local/video/ai-analysis-v1/website-deployment.json`.
