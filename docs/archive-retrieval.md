# Reusing the archive's accumulated knowledge

Start with the private catalog at `local/private-archive/archive-catalog.json`
(the [public catalog notice](archive-catalog.json) explains access), not remembered facts
from an earlier conversation. Only registered completed coverage is known to be
available. A newly scanned folder is not automatically transcribed or searchable.

## What is available now

| Material or capability | Where to find it |
| --- | --- |
| Narration, word times, confidence and source hashes | Bundle `transcripts/<audio-sha256>.json` |
| Image transcription, visual description, narrated summary and uncertainty | Bundle `documents/<document-id>.json`, within its `pages` array |
| Source-to-result lookup | `source-manifest.json` and `page-catalog.csv` |
| Acquisition context | `capture-metadata.json` and `source-sidecars.json` |
| Prior interpretations and research leads | `collection-brief.md`, `review.md`, `story-candidates.csv` |
| Exact artifact integrity | Bundle SHA in the registry, then `artifact-manifest.json` member hashes |
| Searchable human view | Local `research-desk.html`, with all narration and image readings |
| Programmatic discovery | Existing Pinecone full-text BM25 projection |

The deployed `archive_viewer/` family viewer streams source photographs. It does
not yet expose transcripts or search. The research desk is local; do not describe
it as a deployed multi-folder service. No dedicated question-answering agent,
entity graph or semantic embedding index has been implemented.

Pinecone's existing `content` field combines narration, image text, description
and names/dates/places. A hit alone does not tell which evidence type supports a
claim. Its `source_path` is a session/page path. Its `transcript_uri` currently
points to the whole Box result ZIP for legacy folder one, despite the field name.
New v2 corpus entries use fully qualified collection/session/page `source_path`
values, distinct IDs and a Tigris result location. The registry's verified sealed
bundle is the preferred recovery target; the worker's result staging URI may
also appear in search records. Resolve both through
the catalog and fetch the canonical artifact before quoting or asserting facts.

## Recover a prior run when the local copy is missing

1. Resolve the collection's Box ZIP or Tigris URI in the registry. Use authorized
   local/connected access and the existing project's credential workflow.
2. Verify the ZIP's SHA-256 against the registry **before** extracting. Check that
   archive paths remain inside the chosen output directory. Verify every member
   listed in `artifact-manifest.json` and preserve the untouched bundle.
3. Read `source-manifest.json` to map pages to audio hashes. For narration, load
   the corresponding `transcripts/<hash>.json`; for image text, find the page in
   its document JSON. Use the sidecars for acquisition timing and orientation.
4. Treat local paths and Sprite paths as convenient replicas. The verified
   Box/Tigris bundle is the durable recovery path; reprocessing is unnecessary.

For the existing local folder-one copy, these read-only commands work from the
repository root without external service calls:

```powershell
rg -n -i '<authorized-search-term>' local/hackmas/box1-folder1-review/documents local/hackmas/box1-folder1-review/transcripts
```

Programmatic Pinecone calls must originate inside the authorized Sprite. This
read-only example uses the existing connection file without printing credentials:

```powershell
fly sprites exec -o personal -s archive-analyst --no-port-forward --dir /home/sprite/archive-analyst -- python3 -c "import json; from pathlib import Path; import cloud; s=json.loads(Path('connection.json').read_text(encoding='utf-8')); print(json.dumps(cloud.pinecone(s['pinecone_gateway_url'],'search',{'top_k':5,'score_by':[{'type':'text','fields':['content'],'query':'<authorized-search-term>'}],'include_fields':['source_path','transcript_uri','verification_status']}),indent=2))"
```

This example is for the registered existing Sprite. The local `cloud.py search`
CLI assumes a different relative connection-file layout; do not assume it works
unchanged in the flat remote workspace. Search can wake an idle Sprite; it does
not need to start the batch worker or repeat inference.

## How to investigate a question or a possible connection

1. Establish which collections are covered and relevant. Search across all
   authorized, registered collections needed for the question, not just the most
   recently scanned folder. If coverage is incomplete, state that limitation.
2. Search the question's terms, spelling variants, initials, date ranges and
   related phrases. Current retrieval is lexical; an absent match may reflect OCR
   uncertainty or different wording. Search prior research summaries as leads too.
3. Fetch the full matching page evidence and surrounding document context. Keep
   the source collection, session, page path, asset hash, artifact path, pipeline
   version and review status with every extracted observation.
4. Distinguish what is visible, what the narrator says and what a prior model
   inferred. Confirm uncertain readings against the original image when available.
   Audio word times are relative to their source WAV, not the whole session.
5. Compare supporting and contradicting sources. A matching name, signature or
   place is a candidate link, not proof of a person's identity. Record date/name
   conflicts rather than smoothing them into a single confident story.
6. Assemble a source-cited answer. Use references such as
   `box1-folder1/session-20261230T220007Z/documents/document-000001/pages/page-000002`
   plus the appropriate transcript time or image-text excerpt. Current image
   analysis has page-level text, not OCR word bounding boxes.
7. Save useful new research as a separate, versioned note. Record the question,
   search scope/queries, source references, conclusion, alternatives and unresolved
   questions. Keep reusable name variants as sourced possibilities. A human
   correction needs reviewer/provenance information and should supersede, not
   erase, the previous machine reading.

New correlations should retain `hypothesis`, `human-confirmed` or `rejected`
status with evidence references and revision history. A prior model's confident
language does not promote an assertion to human-confirmed. Keep these private
research notes with the collection/research outputs and register their durable
version when publishing a new analysis package; don't put private source text
into the repository's operational documentation.

## Preserve options for a future viewer and agent

When the user requests that work, build on the canonical artifacts and scoped
identities. A future viewer needs every narration transcript and image reading,
source images, uncertainty, document context, collection/session filters and
source-linked search results. It must distinguish no recognized speech, no
photograph, unassigned audio, pending processing and failed processing.

A future answering agent can use the same discover → search → fetch → compare →
cite workflow. Start with read-only tools over saved evidence. Summaries and
search snippets are discovery aids; full sources support the answer. Do not
introduce a new database or agent framework solely to preserve this handoff.

Preserve the current viewer's collection-scoped grants when extending it. Search
snippets and derived text need the same source authorization as photographs.
The analysis ZIP is stored in a separate Box review folder; joining that bundle
to a permitted source page must not silently grant access to other collections
or broaden existing family share links. See [the viewer's access model](../archive_viewer/README.md).
