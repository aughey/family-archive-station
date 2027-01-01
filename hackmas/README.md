# Archive narration analyst — Hackmas

An analysis companion to the Family Archive acquisition station. It inventories
document/page evidence, chooses finalized narration WAVs within a budget, sends
short chunks through a Fly Sprites Deepgram connector, and produces a review
report with page paths, audio time offsets and source hashes. Optional Codex
analysis turns that report into a research brief with citations and review questions.
The [Box one, folder one enrichment workflow](../docs/box1-folder1-enrichment.md)
adds full-session narration transcription, one selected image per photographed
page, structured visual analysis and a source-linked social research catalog.
Narration, OCR and analysis claims need human verification.

## Reusing the work for another folder

Read [AGENTS.md](../AGENTS.md), the [collection catalog](../docs/archive-catalog.json)
and the [repeatable workflow](../docs/archive-workflow.md) first. Current batch,
finalizer and controller scripts contain folder-one IDs, paths and titles. The
legacy search ID also omits collection/session identity from its hash. Adapt and
check those assumptions before dispatching another folder; copying the commands
below unchanged is not a multi-folder ingestion workflow. Saved transcription
and image-analysis artifacts can be retrieved without repeating inference; see
[the retrieval guide](../docs/archive-retrieval.md).

The network workflow now uses Tigris for inputs/results, Deepgram transcription
and Pinecone full-text retrieval. See [cloud usage](CLOUD-USAGE.md) for verified
status and [shared storage and processing](NETWORK-PIPELINE.md) for the broader
architecture. Box review publication is connected and opt-in per job;
shared worker coordination remains planned.

## Run locally without external services

Python 3.11+; no packages required. From the repository root:

```powershell
python hackmas/agent.py D:\archive\test-capture3\session-20261229T233809Z --output local\analysis-run-001
python -m unittest hackmas.test_agent -v
```

The output directory must be new and outside the session. Only assets with
finalized JSON sidecars enter the inventory. Originals are read, never rewritten.
No audio leaves the machine unless `--transcribe` is supplied. Use a stopped,
completed session for stable results. The script does not validate image or WAV
sidecar contents; run `station.inspect` separately for acquisition integrity.

## Sprite and connector

Provisioned 2026-12-30: `archive-analyst`, organization selected with `-o personal`
(Sprites organization `john-aughey`). It uses Sprites 1 and its URL requires Fly
authentication. Python and Codex are preinstalled. Fly CLI v0.5.44 is installed
locally, with the Fly MCP entry and Fly skills configured for Codex.

Verified 2026-12-30: Codex is signed in using ChatGPT. Deepgram connector
`CFQHyWEhKw6L-AeA3yFHHA` is enabled with the policy below and admits one Sprite.
The provider key was read from `~/family-archive-station/deepgram_key.txt` on the
Pi through the existing `hackrf` SSH alias and submitted directly to Fly. It
was not copied into this checkout or uploaded to the Sprite.

A synthetic speech demo completed transcription and Codex analysis end to end.
Results are in ignored `local/hackmas/demo-result/`, with remote copies at
`/home/sprite/archive-analyst/results/demo-001`. All five tests passed on the
Sprite; Windows passed four and skipped its symlink test. No real archive audio
or images were uploaded during verification.

Repeat the synthetic demo from this checkout (uses Deepgram credit and your
Codex subscription allowance):

```powershell
./hackmas/run-sprite.ps1 -Transcribe -Brief -MaxFiles 1 -MaxMinutes 1
```

For a deliberately selected session already uploaded to the Sprite, pass
`-RemoteSession /home/sprite/input/session`. Results download into a new ignored
`local/hackmas/run-TIMESTAMP` directory. `local/hackmas/connection.json` contains
only the gateway URL, Sprite name and organization, not the provider key.

Upload only this application's files and explicitly selected evidence. Do not
upload `.git`, credential files, `.env`, caches or the entire archive.

```powershell
fly sprites exec -o personal -s archive-analyst -- mkdir -p /home/sprite/archive-analyst
fly sprites file push -o personal -s archive-analyst hackmas/agent.py /home/sprite/archive-analyst/agent.py
```

Create a Deepgram connector in [your Fly connector dashboard](https://fly.io/dashboard/john-aughey/sprites/connectors).
Alternatively, create it using a local key file without printing its contents:

```powershell
./hackmas/connect-deepgram.ps1 -KeyFile 'C:\path\to\deepgram_key.txt'
```

Keep the provider key in the connector only. Restrict its access policy to name
prefix `archive-analyst` AND label `project:hackmas-archive`, with only
`/v1/listen` allowed. Prefixes also match longer names; the required label provides
an additional constraint. Creating/testing Deepgram connectors transcribes a
vendor sample and consumes Deepgram credit.

From inside the Sprite, set the nonsecret gateway URL from the connector detail
page and run:

```sh
export DEEPGRAM_GATEWAY_URL=https://api.sprites.dev/v1/gateway/deepgram/CONNECTION_ID
python3 /home/sprite/archive-analyst/agent.py /home/sprite/input/session \
  --output /home/sprite/results/run-001 --transcribe --max-files 3 --max-minutes 5
```

Each WAV is processed for at most five minutes by default, at most three files
per run. Files are chunked to at most 60 seconds / 16 MiB per request. Chunk
speaker IDs aren't stable between requests. Truncated files are explicitly
flagged. Failed transcriptions leave a partial review and exit nonzero. Repeating
a run uses more credit; there is no transcription cache yet.

## OpenAI subscription

Fly's public catalog describes a Codex subscription connector, but it was absent
from this organization's live connector picker and integrations page on
2026-12-30. Its OAuth API also rejected that flow. Do not assume it is enabled.
Codex was instead signed in directly with ChatGPT on the Sprite. To repeat that
setup after a future logout:

```powershell
fly sprites exec -o personal -s archive-analyst -- codex login --device-auth
```

Complete the displayed login yourself, then check `codex login status` inside the
Sprite. This fallback stores Codex credentials on the Sprite; it is different
from connector-held credentials. Do not copy local authentication files. Once
signed in, add `--brief` to an analysis run. The child Codex process runs in a
read-only sandbox with source content marked as untrusted. Use your ordinary
ChatGPT plan limits. Generic OpenAI API requests require separately billed API
credentials; a ChatGPT subscription is not a general API key.

## Event and vendor notes

[Hackmas](https://fly.io/hackmas/) runs December 26, 2026–January 1, 2027.
Build the agent during that period, run it on a Sprite, and use at least one
Sprites connector. Share a demo tagging `@flydotio`, then submit code, demo and
a short description before midnight PST January 1. This new analysis component
is the event work; the pre-existing acquisition station is its input source.
We have not published or submitted anything. Check the event page for all
eligibility restrictions and terms.

[Deepgram pricing](https://deepgram.com/pricing) advertises $200 signup credit
without a credit card. Actual remaining account credit has not been verified.
No extra Hackmas-specific Deepgram credit grant was established. The connector
creation validation and the synthetic narration test consumed a small amount
of Deepgram usage. Fly's
[Free plan](https://fly.io/pricing/) has limited usage credit; it isn't unlimited
compute. Sprites 1 cannot use the Sprites 2 CLI spend-limit command. Sleep when
idle and bounded transcription reduce usage, but do not impose an account bill cap.

References: [Fly connector catalog](https://fly.io/sprites/ecosystem/),
[connector API](https://docs.fly.io/sprites/concepts/connectors),
[Codex authentication](https://learn.chatgpt.com/docs/auth?surface=cli).
