# Repository privacy

This repository publishes software and technical documentation. Family letters,
transcripts, personal research findings, private collection registries, receipts,
account billing and access capabilities belong in authorized private storage.
The two representative handwriting sample filenames `000306.png` and `000320.png`
are the only media exceptions currently approved by the owner. They are not
currently tracked. That exception does not approve other correspondence or results.

The working registry is `local/private-archive/archive-catalog.json`. Public
`docs/archive-catalog.json` is an access notice. Corpus scripts read and update
the private registry. A fresh checkout requires an authorized private copy before
research or processing; do not recreate coverage by rerunning recognition.

Original pre-scrub documents, their SHA-256 inventory and the historical audit
are preserved in ignored `local/private-archive/privacy-review-20270101/`.
Existing verified cloud bundles, source captures and local research outputs
remain private evidence. This local backup is not a substitute for durable
private storage and is not included in a clone.

Run `python scripts/check-public-content.py` before publication. CI checks common
credential/capability patterns, private paths, media and private catalog entries.
It cannot establish that arbitrary prose or an approved image is safe; manually
review names, addresses, personal circumstances and quoted or summarized evidence.
Do not include private source text in commit messages or pull request descriptions.

Cleaning current files does not remove earlier commits, forks, caches or clones.
Historical removal requires a coordinated Git history rewrite and remote update;
existing clones must be replaced or carefully rebased to avoid restoring old data.
