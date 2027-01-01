# Archive storage and cost review — 2026-12-31

Recommendation: use the existing private Tigris bucket for future full capture
collections, retaining local originals and verified provenance. Standard storage
adds about $0.20/month for each additional 10 GB after the shared free allowance.
Backblaze B2 is a lower-cost alternative for bulk backup at about $0.07 per
additional 10 GB/month. Keep existing Box content available until an explicitly
authorized, verified migration preserves the current viewer and recovery paths.
This review changed no subscriptions, cloud objects, spending controls or services.

Private account inventory, billing details and balances are retained only in
`local/private-archive/privacy-review-20270101/docs/archive-storage-costs.md`.

## Published storage comparison

Prices checked against official sources on December 31, 2026. USD, excluding
tax, application compute, request charges and any paid support. Estimates below
assume one copy stored for a full month; decimal GB, 1 TB = 1,000 GB. They show
the base storage rate **before free allowances** to make growth comparable.

| Option | 10 GB/month | 100 GB/month | 1 TB/month | Allowance and access conditions |
| --- | ---: | ---: | ---: | --- |
| Tigris Standard | $0.20 | $2.00 | $20.00 | First 5 GB Standard shared per account; no egress or retrieval charge |
| Backblaze B2 | ~$0.07 | ~$0.70 | $6.95 | First 10 GB free; free downloads up to 3× average stored amount/month, then $0.01/GB |
| Cloudflare R2 Standard, new subscription from Jan 1, 2027 | ~$0.19 | $1.85 | $18.50 | First 10 GB-month free; no egress charge |
| Fly volume | $1.50 | $15.00 | $150.00 | Provisioned block capacity; not the preferred archive layer |

Tigris Standard storage-only formula, assuming the full account allowance is
available: `max(total_GB - 5, 0) * 0.02` dollars/month. Thus 20 GB total is about
$0.30/month, 100 GB is $1.90, and 1 TB is $19.90. Once the allowance is consumed,
each additional 10 GB adds $0.20/month. Two independent full cloud copies cost
more than one; include both when budgeting backup.

Tigris includes 10,000 Class A and 100,000 Class B requests/month per account;
overages are $0.005/1,000 and $0.0005/1,000 respectively. Listing, uploads,
verification and viewer reads all contribute. Another bucket does not create
another allowance. Account-wide historical request consumption was not verified.

Tigris also lists Archive storage at $0.004/GB/month, with 90-day minimum
retention and a restore workflow that incurs temporary Standard storage.
Archive Instant Retrieval adds $0.03/GB retrieval fees. These require deliberate
access/retention design; Standard is the simpler initial viewer source.

R2's current $0.015/GB-month rate changes to $0.0185 for new subscriptions on
January 1, 2027. Existing subscriptions keep $0.015 until March 15, 2027.
Request charges remain separate. Its small price advantage does not by itself
justify replacing the existing Tigris integration at this archive's current size.

Box advertises Personal Pro with 100 GB for $10/month with annual billing or
$14 monthly. This is a product comparison, not a verified in-place upgrade path
for the existing Developer enterprise account. Box Free Developer includes
10 GB and 10,000 API calls/month; the latter is separate from storage. The
current viewer streams Box through an authenticated connector, so open shared
link bandwidth limits should not automatically be applied to its traffic.

Official sources:

- [Tigris pricing and allowances](https://www.tigrisdata.com/pricing.md)
- [Backblaze B2 pricing](https://www.backblaze.com/cloud-storage/pricing)
- [Cloudflare R2 pricing and announced rate change](https://developers.cloudflare.com/r2/pricing/)
- [Fly plans, credits and Sprites pricing](https://fly.io/pricing?view=full)
- [Fly resource pricing](https://docs.fly.io/about/pricing)
- [Box plans, Developer allowance and individual plans](https://www.box.com/pricing/developer)

## Processing and search costs

Storage is only one cost category. Future folder processing also consumes
Sprite CPU/RAM and disk requests, Deepgram audio transcription, and Codex
subscription allowance or whatever model billing route is explicitly configured.
The established archive workflow uses Codex subscription login; it should not
be described as ordinary separately billed model API usage without verification.
Successful cached outputs must be reused rather than retranscribed for a storage
or indexing change.

Folder one has about 62.58 minutes of narration. Deepgram publishes usage-based
transcription prices and introductory credits, but remaining account credits,
connector billing arrangements and exact pre-recorded/add-on rates were not
verified here. Its signup credit is not evidence of this account's balance.
See [Deepgram pricing](https://deepgram.com/pricing).

The project documents Pinecone Starter and 208 indexed evidence records.
Pinecone's published Starter plan is free, but the actual current account plan
and usage were not independently checked. Do not upgrade it just to store
photographs: it holds a rebuildable text projection. See
[Pinecone pricing](https://www.pinecone.io/pricing/) and
[cost rules](https://docs.pinecone.io/guides/cost/understand-cost).

## Proposed next implementation

1. Preserve offline acquisition, local originals, all narration and all finalized
   image candidates. Keep lossless upload copies and original/upload hash binding.
2. Adapt import to publish new collections to private Tigris Standard with
   collection/session identities, immutable manifests and verified read-back.
   Do not create another whole-corpus replica on Sprite working disks by default.
3. Adapt processing and the viewer to resolve a collection's storage provider.
   The current batch fetches Box and the current viewer serves Box photographs;
   an upload to Tigris alone will not make a new collection work in either.
   Preserve existing collection-scoped grants and keep all existing Box references
   operational during transition. No viewer implementation was part of this review.
4. Keep full-size originals in archive storage; serve smaller viewing derivatives
   where appropriate. Derivatives do not replace preservation copies.
5. Set an agreed Fly spend alert and a viewer spend limit; choose a processing
   budget appropriate to a whole folder. Alerts do not enforce a cap, and the
   legacy analysis Sprite needs different budget controls or a planned migration.
6. For larger growth, consider a second independent copy in B2 plus the local
   originals. Use actual total stored copies and download volume in the budget.

Follow [the archive workflow](archive-workflow.md) before the next processing
run. This cost review authorizes no deletion, subscription change or migration.
