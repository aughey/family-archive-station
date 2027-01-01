# Tigris, Deepgram and Pinecone: verified network workflow

Verified December 30, 2026 with synthetic narration. Originals and results now
live in the private Tigris bucket `family-archive-hackmas-john-aughey`. A Sprite
downloads selected inputs, transcribes them through the existing Deepgram
connector, generates a Codex brief, uploads results to Tigris and indexes the
transcript in Pinecone. Local result download is optional.

## Current resources

- Tigris: private bucket, created through Fly with default organization-wide
  key permissions disabled. Bootstrap credentials remain in ignored local
  storage. Sprite transfers use one-hour presigned URLs rather than storage keys.
- Pinecone: separate `archive-narration` document index in AWS `us-east-1`,
  namespace `archive`, using full-text BM25 search. The existing `test-index`
  was left untouched. Semantic embeddings are not configured yet.
- Fly: a restricted Custom API connector supplies the Pinecone key to the
  index host. The built-in Pinecone connector rejected validation although the
  same key successfully listed indexes against Pinecone directly. The custom
  connector allows only archive-namespace document upsert and search.
- Deepgram: the existing connector performs speech recognition; its provider
  key remains outside the Sprite.
- Box: OAuth connector enabled for the project's Sprite name prefix and label.
  The `Family Archive Analyst` folder holds review briefs. A synthetic brief was
  uploaded and downloaded through the connector; SHA-256 checks matched.
- Sprites 2: enabled by the owner. New workers may use it. The verified existing
  `archive-analyst` remains on Sprites 1 and retains its Codex login.

## Commands from the repository root

Install local upload dependencies:

```powershell
python -m pip install -r hackmas/requirements-network.txt
python -m hackmas.cloud prepare local/hackmas/demo/session --plan local/hackmas/new-plan.json
fly sprites file push -o personal -s archive-analyst local/hackmas/new-plan.json /home/sprite/archive-analyst/new-plan.json
fly sprites exec -o personal -s archive-analyst --timeout 10m -- python3 /home/sprite/archive-analyst/cloud.py work /home/sprite/archive-analyst/new-plan.json
```

`prepare` requires the ignored local bootstrap credential capture and connection
configuration created during setup. It publishes an input manifest and verifies
uploaded content by reading it back and comparing SHA-256. The transfer plan
contains expiring access URLs: keep it out of Git and public reports. Existing
plan files are not overwritten.

The initial worker attempts one audio file, at most one minute, per job. It
downloads inputs into temporary working space, checks hashes, uploads artifacts,
commits a result manifest, and then indexes the narration. Preparation is bounded
to 64 MiB per object and 256 MiB per job. This is a bounded prototype, not a bulk
archive uploader. Long recordings need an expanded streaming transfer path.

Pinecone calls through Fly must run inside the authorized Sprite. Search the
index's `content` field with the Documents API through the configured gateway.
Successful verification searched for `picnic` and returned the synthetic
transcript, its original audio path, Tigris transcript URI and
`machine-unverified` status.

## Durable outputs and remaining work

### Optional Box review publication

Add `--publish-box` to `python -m hackmas.cloud prepare ... --plan ...` to publish
the generated brief into Box after Tigris publication and Pinecone indexing.
This is opt-in per transfer plan. Box OAuth credentials stay in Fly's connector;
the local connection file contains only its gateway URL and project folder ID.

To publish an existing review from inside the authorized Sprite:

```sh
BOX_GATEWAY_URL=https://api.sprites.dev/v1/gateway/box/CONNECTION_ID \
  python3 /home/sprite/archive-analyst/box_publish.py /path/to/brief.md \
  --folder-id REVIEW_BOX_FOLDER_ID
```

The helper uses unique filenames, limits files to 49 MiB, and checks downloaded
content against the original SHA-256. The connector's total multipart limit is
50 MiB. The worker policy restricts which Sprites and endpoint families may use
the connector; Box's underlying `root_readwrite` grant is account-level, not
folder-scoped. The upload endpoint does not enforce a parent-folder restriction.
The application selects the project folder. No public sharing link was created.

Review folder: https://app.box.com/folder/REVIEW_BOX_FOLDER_ID

Verified run: `5baf941e-82fa-40eb-99f5-146125325d5f`.

```text
s3://YOUR_PRIVATE_BUCKET/runs/<run-id>/input-manifest.json
s3://YOUR_PRIVATE_BUCKET/runs/<run-id>/transcript-0001.json
s3://YOUR_PRIVATE_BUCKET/runs/<run-id>/inventory.json
s3://YOUR_PRIVATE_BUCKET/runs/<run-id>/review.md
s3://YOUR_PRIVATE_BUCKET/runs/<run-id>/brief.md
s3://YOUR_PRIVATE_BUCKET/runs/<run-id>/result-manifest.json
```

This command processes one explicitly dispatched job. Shared leases, automatic
discovery, retries and index-only replay are not implemented yet. Do not dispatch
the same plan to several workers; rerunning can repeat paid transcription.
If indexing fails after publication, Tigris artifacts remain available.

Next work: a shared job ledger, idempotent processing and indexing, semantic
retrieval, and deployment of a Sprites 2 worker with separately authorized
Codex login. No private archive originals were uploaded for this verification.
