# Archive run record template

Copy this into a collection-specific run record when another scanned folder is
ready. Fill actual values; this is a documentation template, not executable
configuration. Follow [the workflow](archive-workflow.md) and add completed,
verified runs to the private `local/private-archive/archive-catalog.json`.
Keep completed run records in ignored private storage.

## Identity and scope

- Collection ID and human title:
- Session ID(s), with one run per session unless multi-session handling is implemented:
- Source Box root ID and verified folder name:
- Local original session path:
- New local and remote output directories:
- Run ID, pipeline/prompt versions and input-manifest hash:
- User-authorized scope and expected image/audio volume:
- Review/publishing destinations:
- Previous collections/analysis versions to consult:

## Reuse readiness

- Folder-specific names, IDs, prompts, paths and service names replaced/configured:
- New search IDs include collection, session, page and processing version:
- Two-folder/two-session collision checks completed:
- Unassigned audio handling and optional supplement behavior checked:
- Frozen input and cache validation policy recorded:
- Source and upload hashes bound through import provenance:
- Source sidecars/capture/document metadata preserved:

## Inventory and coverage

| Measure | Expected | Completed | Notes |
| --- | --- | --- | --- |
| Document records | | | |
| Page records | | | |
| Image candidates | | | |
| Selected photographs | | | |
| Narration files | | | |
| Audio duration | | | |
| Narration-only pages | | | |
| Unassigned recordings | | | |
| No recognized speech | | | |
| Metadata sidecars | | | |
| Errors or incomplete capture windows | | | |

## Execution and recovery

- Actual organization, Sprite name/ID and worker paths:
- Tool versions, ASR model/settings and observed image-analysis model:
- Concurrency, request bounds and active execution deadline:
- Allowance/usage-limit handling:
- Baseline and completed checkpoint IDs:
- Completed-unit cache and finalized-output safeguards:
- Failures, interruption times, recovery actions and any repeated requests:

## Knowledge carried forward

- Prior analysis consulted, with collection/run/artifact references:
- Search terms/variants and source records fetched:
- New possible correlations and supporting/contradicting evidence:
- Uncertain names, dates, boundaries and referenced missing material:
- Human corrections, reviewer/date, evidence and superseded reading:
- Research note/annotation version and durable location:

## Delivery and discovery

- Immutable bundle filename, byte count and SHA-256:
- Artifact manifest and verified member count:
- Box file ID, URL and verified read-back receipt:
- Tigris bundle/manifest URIs and verified read-back receipt:
- Search index, namespace, explicit identity fields and version:
- Expected indexed source IDs versus returned IDs; content query checks:
- Local research desk and complete transcript/image-text access:
- Collection brief, research backlog and review status:
- Registry entry, runbook and next unresolved work updated:

## Completion state

Record `complete`, `partial` or `blocked`, and any remaining stages. Processing
completion and human review are separate. Complete processing requires all
expected evidence accounted for, saved artifacts recoverable by checksum, and
the declared retrieval coverage verified.
