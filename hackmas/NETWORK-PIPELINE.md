# Shared archive storage and processing

## Goal and current status

Move completed capture sessions into private network storage. Workers pull
selected inputs, coordinate processing, and publish durable results there.
The acquisition SSD remains the capture copy and local backup; a Sprite's disk
is working space rather than the only location holding analysis results.

The first network slice is now deployed and verified with synthetic narration:
private Tigris storage, Deepgram transcription, Codex analysis and Pinecone
full-text retrieval. See [cloud usage and verified status](CLOUD-USAGE.md).
Box is now connected for opt-in review-brief publication, verified by an upload
and checksum-matched download. The shared job ledger and semantic embeddings
remain planned. Sprites 2 is enabled for new workers; the verified worker is still on
Sprites 1.

## Proposed service roles

| Service | Responsibility | Initial scope |
| --- | --- | --- |
| Tigris object storage through Fly.io | Canonical network copies of originals, manifests and generated artifacts | A dedicated private archive bucket; do not repurpose the existing unrelated bucket |
| Box | Human browsing and review of selected documents and generated reports | Free Developer account; project folder for small review packages |
| Pinecone | Searchable text and metadata derived from approved transcripts and later OCR | Free Starter project; source references back to object storage |
| Shared transactional job ledger | Job claims, leases, retries, completion and publication status | PostgreSQL is the recommended implementation; choose and provision its host separately |
| Fly Sprites | Execute analysis jobs using a bounded local working directory | Reuse `archive-analyst` first; add workers after leases are implemented |
| Deepgram and Codex | Transcription and source-linked analysis | Existing configuration |

```mermaid
flowchart LR
    A[Completed capture session] --> B[Uploader: hash and verify]
    B --> C[Private Tigris object storage]
    B --> D[Shared job ledger]
    D --> E[Sprite worker claims a lease]
    C --> E
    E --> F[Deepgram and Codex]
    F --> E
    E --> C
    E --> D
    D --> G[Publication jobs]
    G --> H[Box review packages]
    G --> I[Pinecone search index]
```

## Object and identity layout

Use stable collection, session, document and page IDs from capture metadata.
Identify binary content by SHA-256, while preserving original relative paths
in manifests. A storage URI is a durable locator; expiring download URLs are
transport details and must not become the stored identity.

Example bucket layout:

```text
objects/sha256/<hash>
collections/<collection-id>/sessions/<session-id>/manifest.json
collections/<collection-id>/sessions/<session-id>/READY.json
runs/<job-id>/<attempt-id>/transcript.json
runs/<job-id>/<attempt-id>/review.md
runs/<job-id>/<attempt-id>/brief.md
runs/<job-id>/<attempt-id>/result-manifest.json
```

Originals and outputs use separate prefixes. Outputs carry source hashes,
document/page IDs, tool and model identifiers, parameters, timestamps and
verification status. Never overwrite originals when reprocessing a session.

## Publication protocol

1. Select a stopped capture session and validate it locally. Build an explicit
   manifest; do not recursively upload the repository, credentials or caches.
2. Upload immutable content objects and verify their recorded size and checksum
   using the storage provider's supported integrity mechanisms. Do not assume an
   S3 ETag is a SHA-256 or a reliable multipart content hash.
3. Upload the session manifest, then publish `READY.json` last. Consumers ignore
   sessions without that marker. The marker identifies the manifest hash.
4. Register idempotent jobs in the shared ledger. Reconcile ready manifests
   periodically so a crash between storage publication and job registration
   cannot permanently lose work.
5. A Sprite claims a job transactionally, downloads only its declared inputs,
   verifies hashes, and processes them within file, duration and retry budgets.
6. Upload output objects and publish `result-manifest.json` last. Mark the job
   successful only after that manifest is durable and its references verified.
7. Record Box publication and Pinecone indexing as retryable downstream jobs.
   A temporary search or sharing failure should not trigger another paid
   transcription. Local download of results is optional.

## Coordination rules

The queue is a shared service, not a JSON file stored independently on each
Sprite. Job records need `job_id`, `idempotency_key`, `input_manifest_uri`,
`input_manifest_sha256`, `operation`, `pipeline_version`, `status`, `attempt`,
`lease_owner`, `lease_token`, `lease_expires_at`, `next_attempt_at`,
`result_manifest_uri` and an error summary.

Derive the idempotency key from the input manifest hash, operation, pipeline
version and normalized parameters. Enforce uniqueness in the ledger. Claim
work atomically; heartbeat long jobs; retry expired leases with bounded backoff.
Use a new lease token for every attempt. Only the current token may record
completion, preventing an old worker from overwriting a newer attempt's status.
These rules provide retryable processing, not an exactly-once guarantee for
vendor API calls: a crash after a provider accepted a request can still result
in a repeated, billable call.

## Box and Pinecone boundaries

Box review packages should contain reports, transcripts and selected previews.
Fly's Box connector currently limits uploads to 50 MiB including multipart
overhead and does not support chunked uploads; downloads are limited to 64 MiB
per response, with Range available for larger files. Keep long recordings and
full capture sets in object storage. The Box connector requests account-level
file read/write access, not a folder-only OAuth grant. A dedicated project
account is a useful boundary.

Pinecone stores searchable text chunks, embeddings or searchable document
fields, plus metadata such as collection ID, page ID, source hash, source URI,
time range, run ID and review status. It is a derived index that can be rebuilt
from durable artifacts. Search results must retain citations and distinguish
machine output from human-verified corrections. It does not coordinate jobs or
store the original WAV/PNG archive.

## Setup sequence

1. Create Box Free Developer and Pinecone Starter accounts.
2. Authorize Box through Fly's OAuth connector; create a Pinecone project key
   and store it in a Fly connector. Limit Sprite access to this project.
3. Confirm the dedicated private Tigris bucket, account, storage location and
   usage budget; provision bucket-scoped credentials and a storage connector.
4. Choose a shared job-ledger host and its plan before creating it.
5. Implement and test upload, manifest publication, worker leases and result
   publication using synthetic data, then add Box and Pinecone projections.
6. Select a real capture session and its upload budget for the first ingestion.

## Published plan information checked December 30, 2026

- [Box Free Developer](https://www.box.com/pricing/developer): 10 GB storage,
  10,000 API calls/month and a 2 GB service-level upload limit. The Fly connector
  imposes its smaller limits described above.
- [Pinecone Starter](https://www.pinecone.io/pricing/): a free plan for small
  applications; check the chosen index type and current included usage in the
  account before ingestion.
- [Tigris](https://www.tigrisdata.com/pricing.md): a published free allowance of
  5 GB standard storage, 10,000 Class A and 100,000 Class B requests/month.
  The allowance is account-level, not a new allowance for every bucket. Usage
  beyond included amounts is metered; Fly-provisioned usage is billed through
  Fly. Verify the account's actual allowance and existing usage.

Connector behavior: [Fly's provider catalog](https://fly.io/sprites/ecosystem/).
Object storage integration: [Fly object storage](https://fly.io/object-storage/).
