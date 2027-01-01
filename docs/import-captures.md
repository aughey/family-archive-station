# Import captures to Box

Run `scripts/import-capture.ps1` from PowerShell after a capture has stopped.
The entire folder is copied, including session metadata, images, audio, logs,
hidden files, and empty directories. PNGs are losslessly recompressed in a
separate local staging directory before upload. Originals remain unchanged on
the capture drive; every other file is copied byte for byte.
For `D:\archive\box1-folder1`, the default destination is
`box:archive/box1-folder1`, with the session folder underneath it.

## One-time setup

Install [rclone](https://rclone.org/downloads/), or pass `-RclonePath` with
the location of `rclone.exe`. This checkout also discovers a single executable
under the ignored `local/tools/rclone/` directory.
Python 3.12 or later must also be available as `python`, or passed using
`-PythonPath`. No Python packages are required.

Run `rclone config`, create a remote named `box`, select the `box` storage type,
and complete the browser sign-in. Defaults normally suffice. See the
[official Box setup instructions](https://rclone.org/box/).
The Box chat connector and rclone have separate authentication; connecting the
chat connector does not authorize a standalone script.
Keep credentials in rclone's user configuration, outside Git. To use a separate
configuration file, run `rclone config --config <path>` and pass the same path
to the import script with `-ConfigPath`.

## Each capture

From the repository root:

```powershell
.\scripts\import-capture.ps1 -Source 'D:\archive\box1-folder1' -DryRun
.\scripts\import-capture.ps1 -Source 'D:\archive\box1-folder1'
.\scripts\import-capture.ps1 -Source 'D:\archive\box1-folder2'
```

Use `-DestinationRoot 'box:another/path'` if the archive belongs somewhere else.
The source folder name is always appended to that root.

## Lossless upload copies

`prepare-capture.py` builds copies under the ignored
`local/import-staging/<source-folder>/`. Use `-StagingRoot 'C:\another\location'`
to select a different staging root. It must be a separate tree from the source.
Allow approximately the original capture size in free space for staging.
Copies remain there for verification and repeat runs.

PNG compression uses zlib level 6 with up to eight workers. The helper validates
every PNG chunk's CRC, preserves all non-IDAT chunks byte for byte, and checks
that decompressed IDAT data is identical before accepting an optimized copy.
This retains the exact filtered image bytes, image dimensions, color information,
and embedded metadata. If recompression would enlarge a file, its original
bytes are copied instead. Names and directory structure remain the same.
The recorded acquisition settings in JSON remain unchanged; they describe the
original capture encoder.

An added `_import-provenance.json` in the uploaded capture root records original
and upload SHA-256 hashes and sizes, lossless image verification, and compression
settings. No files are omitted. The script hashes every source file again before
upload and after successful remote verification to confirm that source contents
and their inventory remain unchanged. A dry run prepares and verifies local
copies, then previews the upload without sending capture files to Box.

Restart state is stored beside the staging folder. Rerunning verifies and reuses
completed copies, repairs incomplete staged files, and refuses sources that have
changed since preparation. `-CompressionWorkers` controls parallelism;
`-CompressionLevel` accepts 1 through 9. Choose a fresh staging root if changing
compression level for an already prepared capture. Level 9 can take much longer.

## Upload and verification

When the remote reports its quota, the script checks that missing files fit
after compression and before starting the upload. Existing destination paths
are accounted for on retries. Files already present with different content
still cause failure.

The script uses [rclone copy](https://rclone.org/commands/rclone_copy/) with
checksums and immutable destination files. Rerunning skips identical files and
retries missing files; conflicting existing files cause failure instead of
replacement. No source or destination files are deleted. An interrupted upload
may need to retransmit the current file when rerun.

After copying, [rclone check](https://rclone.org/commands/rclone_check/) compares
file sizes and hashes with Box. Extra files already in Box are left alone.
These remote checks compare Box with the verified upload copies, whose PNG
file hashes can differ from the source originals despite identical image data.
The final check also compares the local upload copies against their provenance
hashes to detect any changes during the transfer.
Success is reported only after verification. Logs go into ignored
`local/import-logs/`. Treat the source as read-only throughout the transfer.
Session metadata without an end time is refused; completed sessions with
capture errors are copied with a warning, preserving that metadata unchanged.
Windows symbolic links/junctions are refused rather than silently skipped.
