# Private family archive viewer

Runs on a dedicated Fly Sprite and streams directly from Box using Fly's Box
connector. No database, Tigris mirror, rclone credentials or archive files are
stored on the viewer. Box remains private. The public page requires a secret
share link before its API will return archive contents.

The existing [local research desk](../docs/box1-folder1-results.md) exposes
transcripts and image text. This deployed viewer does not yet provide those
features or search. The [archive retrieval guide](../docs/archive-retrieval.md)
records the saved artifacts and requirements for a future extension, including
preserving collection-scoped access to derived text and search results.

## Current deployment

- Sprite: `archive-analyst-viewer`, organization `john-aughey` (CLI alias `personal`).
- Service: `http`, Gunicorn on port 8080, one worker / eight threads.
- Resources: 1 CPU, 0.5 GiB RAM maximum; five-minute idle timeout.
- URL: <https://YOUR_VIEWER_HOST/>.
- Initial link: `box1-folder1` only, Box folder ID `SOURCE_BOX_FOLDER_ID`, 90-day expiry.
  The secret link is saved in ignored `local/family-share.private.json`.
- Persistent private state: `/home/sprite/archive-viewer/private` on the Sprite.
  Share grants are small JSON files; the session signing key also persists there.
  Back up this state privately if recovering the exact links matters. Losing
  it invalidates existing links; it does not affect Box.

The initial view skips single session/documents/pages wrapper directories.
Document and page names remain the captured IDs; descriptive titles and search
are future work. Opening a document displays all its pages together in order,
with page navigation that follows the current scroll position. Each page shows
one photograph, selected nearest the capture button timestamp from `capture.json`
when available, otherwise the first available image. Existing JPEG previews are
preferred, falling back to originals. Narration players are omitted. Imports are
visible progressively; use Refresh.
Folder listings are fetched live with Box marker pagination. Uploading files
can still be incomplete; this viewer does not certify import completion.

## Access model

Links contain 32 random bytes encoded in a URL fragment. The fragment is removed
from browser history and exchanged for a Secure, HttpOnly, SameSite cookie. It
does not appear in HTTP access logs or referrers. Only a SHA-256 digest of the
token is stored in a grant file. The server checks the grant and expiry for
every folder/file request and validates Box ancestry against the allowed root.
Media responses disable caching; arbitrary JSON/config/log files are not served.
Large downloads are streamed through bounded Box Range requests, with grants
checked between chunks. Already downloaded material cannot be recalled.

Anyone who receives or is forwarded a link can use it until expiry or
revocation. This is possession-based access, without identity verification.
WorkOS is not required for this experience. The browser receives no Box or Fly
credentials. Fly's underlying Box OAuth connector has account-level read/write
scope; the viewer itself exposes only fixed read-only endpoints and folder-scopes
every request. It uses the existing project connector access policy.

## Create another link

Run on the viewer host, substituting an actual Box folder ID. Use the `archive`
folder ID `ARCHIVE_BOX_FOLDER_ID` only for a link intended to include all present and
future archives below it; use a collection ID to restrict access to one archive.

```powershell
fly sprites exec -o personal -s archive-analyst-viewer --no-port-forward --dir /home/sprite -- python3 -m archive_viewer.manage create --root-id BOX_FOLDER_ID --title 'Family Archive' --base-url https://YOUR_VIEWER_HOST --days 90 --output /home/sprite/archive-viewer/new-share.private.json
```

The command prints the share ID and saves the link privately. Read or retrieve
that private JSON only when you need to give the link to its intended recipient.
No new deployment is needed for new folders or links.

Revoke the initial link (also invalidates its existing browser sessions):

```powershell
fly sprites exec -o personal -s archive-analyst-viewer --no-port-forward --dir /home/sprite -- python3 -m archive_viewer.manage revoke --share-id c9144acc5b13b7bc414e661fe048ad2ec59638e0a4e2ff7d02802611922abee1
```

## Develop and deploy

```powershell
python -m pip install -r archive_viewer/requirements.txt
python -m unittest archive_viewer.test_app -v
```

The production app factory is `archive_viewer.app:create_app()`. Set
`BOX_GATEWAY_URL` to the connector gateway returned by
`fly sprites connectors find box -o personal -s archive-analyst-viewer --json`.
Sprites 2 uses `http://sprite.internal/v1/gateway/box/CONNECTION_ID`.
`VIEWER_STATE` optionally overrides the private state directory. Local HTTP
development cannot use the production Secure cookie; tests use HTTPS URLs.

Upload only `archive_viewer/` source, excluding caches; use `fly sprites exec
--file` to transfer a tar archive into `/home/sprite`, then extract it. Do not
upload the checkout or local state. Install `requirements.txt` on the Sprite.
The supervised service uses the installed Gunicorn executable, arguments
`archive_viewer.app:create_app(),--bind,0.0.0.0:8080,--workers,1,--threads,8,--timeout,120,--access-logfile,/dev/null`,
working directory `/home/sprite` and the gateway environment variable. Use
`sprite-env services` to inspect and restart the `http` service after updates.

Verify anonymous API access is HTTP 401, a valid link opens its root folder,
and unrelated Box folder/file IDs return HTTP 404. Check real range downloads
and the service logs. No archive files should be uploaded by deployment.

Costs are Fly compute/disk and ordinary Box API/transfer usage; there is no new
database or archive storage service. Live folder/media requests consume Box
API calls. The five-minute idle policy lets Fly suspend the viewer between visits.
