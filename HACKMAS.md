# Family Archive Analyst — built with Fly.io

Family Archive Analyst is our [Fly.io Hackmas](https://fly.io/hackmas/) project:
a personal agent that turns recorded archive narration and document photographs
into source-linked research and an editorial story backlog. It runs on a **Fly Sprite** and calls Deepgram through a
**Sprites connector**, putting Fly.io at the center of the analysis workflow.

## From capturing history to understanding it

The Family Archive acquisition station records document photographs and spoken
notes on a Raspberry Pi. Those recordings preserve valuable context, but a
growing collection also needs a way to find relevant narration, identify gaps,
and decide what to investigate next.

For Hackmas, we added an analysis companion. It inventories a selected capture
session, transcribes finalized narration, and uses Codex to prepare a research
brief. The brief distinguishes narrated claims from recorded metadata, cites
source paths, and suggests questions for human review.

The acquisition station is the existing foundation. **The Sprite-hosted
narration analyst and connector integration are the new event work.**

## Where Fly.io fits

```mermaid
flowchart TD
    A[Selected archive session] --> B[Fly Sprite: archive-analyst]
    B --> C[Sprites connector gateway]
    C --> D[Deepgram speech recognition]
    D --> B
    B --> E[Codex running on the Sprite]
    E --> F[Source-linked research brief]
    B --> G[Inventory and timestamped transcripts]
```

| Technology | How we use it |
| --- | --- |
| [Fly Sprites](https://fly.io/sprites/) | The persistent Linux environment that runs our Python analyst and Codex. The working files and results remain available between runs. |
| [Sprites connectors](https://docs.fly.io/sprites/concepts/connectors) | The Deepgram credential lives in Fly's connector store. The Sprite calls the gateway without receiving the provider key. |
| Connector access policies | Access requires the project's Sprite name prefix and label, and permits only Deepgram's transcription endpoint. |
| Fly CLI | We provision the Sprite, transfer selected inputs and application files, execute analysis, retrieve results, and create checkpoints. |
| Sprite checkpoints | We save verified working states of the analysis environment. |
| Deepgram | Speech recognition returns narration text and word timestamps through the Fly connector. |
| OpenAI Codex | Runs inside the Sprite using our ChatGPT subscription to turn the narration report into a research brief. This uses a direct Codex login, separate from the Deepgram connector. |

## Why build this on Sprites?

Sprites give this project a dedicated computer for analysis without moving the
capture station's responsibilities into the cloud. We can keep the analysis
software and its working state together, run jobs through the CLI, and retrieve
the resulting files for review.

The connector gateway is especially useful for an agent workflow: the agent
needs to transcribe audio, but it does not need possession of the Deepgram key.
Fly holds that credential and enforces which Sprites and API paths may use it.
Our current connector policy admits one Sprite.

That combination—persistent agent compute, credential mediation, access
policies, and checkpoints—is the Fly.io stack we are demonstrating at Hackmas.

## What works today

The network workflow now also uses a private Tigris bucket for inputs and
published results, plus a Pinecone index for full-text narration search. A
synthetic end-to-end run verified Tigris downloads, Deepgram transcription,
Codex analysis, Tigris result publication and Pinecone retrieval with source
references. See [cloud workflow details](hackmas/CLOUD-USAGE.md). Semantic
embeddings and shared worker scheduling remain future work.

Verified on December 30, 2026:

- One Fly Sprite, `archive-analyst`, runs the analysis application.
- One Deepgram Sprites connector handles transcription requests.
- Codex is authenticated on the Sprite using ChatGPT.
- An end-to-end demo transcribed approximately 12 seconds of synthetic
  narration and generated a source-linked research brief.
- All five application tests passed on the Sprite.
- A local inventory run processed 31 archive pages without external transcription.

The application writes an inventory, transcript JSON with timestamps and source
hashes, a narration review, and an optional Codex brief. Audio processing has
explicit file and duration limits. Results go into a new directory outside the
source session, preserving captured originals.

The December 30 cloud demo used synthetic speech. The December 31 enrichment run
processes the real `box1-folder1` archive directly from private Box storage:
208 complete narration recordings (62.6 minutes), 172 selected photographs from
563 burst candidates, and 35 document records. All narration has been transcribed;
document-level visual transcription and interpretation run as resumable tasks.
Lossless import provenance connects original PNG hashes to recompressed Box
copies, with independent decompressed-content verification. Outputs include a
source-linked page catalog, research brief, editorial backlog and local research
browser. A completion controller audits coverage, publishes a checksum-verified
Box package and projects completed text into Pinecone. See the
[full runbook](docs/box1-folder1-enrichment.md) for commands, retained resources,
verification, recovery and the private Tigris result-mirroring workflow.

## Try the event demo

With the configured Sprite and connector, run from the repository root:

```powershell
./hackmas/run-sprite.ps1 -Transcribe -Brief -MaxFiles 1 -MaxMinutes 1
```

This repeats the synthetic demo and downloads its results into a new local run
directory. It uses Deepgram usage credit and the authenticated Codex account's
allowance. See the [technical setup and usage guide](hackmas/README.md) for
configuration, input selection, and operating details.

Our Hackmas implementation demonstrates both required technical elements:
**an agent running on a Fly Sprite and using a Sprites connector.** The next
event deliverable is a shareable demo and submission linking to the code.
