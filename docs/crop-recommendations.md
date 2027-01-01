# Crop recommendations

`station.crop` is a post-processing program for individual captures or batches.
It asks a vision-language model for one bounding box per physical page or photo,
then optionally snaps each box to a nearby convex paper contour. It writes JSON,
an annotated preview, and optional full-resolution cropped PNGs into fresh
subdirectories. Originals are opened for reading only. It does not run during
acquisition or change camera/session settings.

## Model choice

The default is [Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct).
The model card describes 2D grounding and document understanding; these make it
a suitable starting point for finding whole pages rather than just text blocks.
This is a model selection based on documented capabilities, **not an accuracy
benchmark on this archive**. Test it on representative captures before accepting
recommendations automatically.

[Qwen's deployment instructions](https://github.com/QwenLM/Qwen3-VL#deployment)
and the [vLLM Qwen3-VL recipe](https://docs.vllm.ai/projects/recipes/en/stable/Qwen/Qwen3-VL.html)
document vLLM support beginning at 0.11.0. The client uses ordinary multimodal
Chat Completions with a base64 JPEG image; it needs no provider SDK or hosted
service. See [vLLM multimodal inputs](https://docs.vllm.ai/en/latest/features/multimodal_inputs/).

The model server needs hardware capable of hosting the model. Eight billion
parameters at two bytes per parameter already imply roughly 16 GB for weights,
before runtime and vision overhead. A GPU with 24 GB or more is a reasonable
starting point to evaluate this configuration, not a guaranteed fit. The Pi
and ordinary client machines can send requests to a separate local GPU server.
This implementation does not install vLLM or download model weights on the
acquisition machine.

Example on a Linux GPU host with a compatible driver and vLLM installation:

```sh
pip install 'vllm>=0.11.0'
vllm serve Qwen/Qwen3-VL-8B-Instruct \
  --host 0.0.0.0 --port 8000 \
  --max-model-len 8192 --max-num-seqs 1 \
  --limit-mm-per-prompt '{"image":1,"video":0}'
```

Binding to `0.0.0.0` makes the server accessible to other machines. Use a trusted
network and your usual service access controls. Add `--api-key` if your deployment
uses API authentication, and set `VLLM_API_KEY` in the client environment.

## Run the client

Install the separate post-processing dependencies; they are not needed by the
capture station:

```sh
python -m pip install -r requirements-crop.txt
python -m station.crop 000306.png 000320.png \
  --base-url http://GPU-SERVER:8000/v1 \
  --output local/crop-recommendations --save-crops
```

PowerShell with the virtual environment created in this workspace:

```powershell
local/crop-env/Scripts/python -m station.crop 000306.png 000320.png --base-url http://GPU-SERVER:8000/v1 --save-crops
```

Process all image originals in a captured session:

```sh
python -m station.crop /archive/session-20261230 \
  --recursive --base-url http://GPU-SERVER:8000/v1 \
  --output local/crop-recommendations
```

Directory scans skip `previews` directories and the selected output directory.
They support PNG, JPEG, TIFF, WebP, and BMP. Multi-frame inputs are rejected;
split them into individual images first. Duplicate input paths are processed
once. Shell globs can also be expanded by the shell; directory arguments work
across platforms without glob expansion.

Useful options:

| Option | Purpose |
| --- | --- |
| `--model NAME` | Model ID or served model alias; default `Qwen/Qwen3-VL-8B-Instruct`. |
| `--base-url URL` | API root including `/v1`; default `http://localhost:8000/v1`. |
| `--target TEXT` | Desired objects, e.g. `the two loose photographs, excluding the envelope`. |
| `--padding 4` | Safety margin on each side in original image pixels; use `0` for tighter boxes. |
| `--max-side 1600` | Longest side of the JPEG sent to the model. Coordinates still map to full resolution. |
| `--no-refine` | Use only model boundaries, useful for irregular objects. |
| `--save-crops` | Export one PNG derivative per recommendation. |
| `--timeout 120` | Timeout in seconds for each HTTP attempt. |
| `--retries 2` | Retry transient connection/server errors; malformed model results fail immediately. |
| `--api-key-env NAME` | Read a server key from this environment variable; default `VLLM_API_KEY`. |

`CROP_BASE_URL` and `CROP_MODEL` supply defaults. Images are sent to the endpoint
you configure. Requests run sequentially to bound GPU demand. Exit status is 1
if any input fails, and 0 if all inputs complete, including empty detections.
Each run writes a `run-*.jsonl` manifest with success/error information per file;
one failed image does not stop the batch. Reruns create new result folders.

## Output contract

```text
local/crop-recommendations/
  run-<unique>.jsonl
  000306-<unique>/
    result.json
    overlay.png
    crop-001.png       # with --save-crops
    crop-002.png       # if another page was found
```

`result.json` includes the source path, oriented image dimensions, model ID,
model input dimensions, prompt version, target, padding, raw model response, and
the `regions` array. Each region includes:

| Field | Meaning |
| --- | --- |
| `id`, `label` | Numeric preview ID and model-supplied object label. |
| `bbox` | Final `[left, top, right, bottom]` in full-resolution pixels, including padding. |
| `model_bbox_normalized` | Original model coordinates, normalized to 0–1000 on each axis. |
| `model_bbox` | Model prediction converted to full-resolution pixels before refinement/padding. |
| `boundary_method` | `model+edges` when a close contour matched; otherwise `model`. |
| `warnings` | Model uncertainty, fallback boundaries, image-edge contact, or overlapping boxes. |
| `crop` | Relative cropped PNG filename when exported. |

Boxes refer to the image **after EXIF orientation**, with exclusive right/bottom
edges, matching `PIL.Image.crop`. Exported crops use those oriented RGB pixels.
The detector does not infer reading orientation or rotate handwriting upright.
Labels are preserved as data and never used for output filenames. IDs sort by
top edge, then left edge; they are not semantic reading order.

All nonempty predictions have `status: "review_required"`, even when the edges
agree. `status: "no_objects"` means the model returned no regions; it is not a
guarantee that the source contains nothing useful. Green preview boxes have no
warnings; orange boxes have warnings. Neither color implies verified accuracy.
`result.json` is written last as a completion marker; interrupted exports can
leave partial folders without this file.

## Behavior and limits

The model locates the subject; OpenCV can only refine already proposed boxes.
Refinement requires a convex four-corner contour with at least 0.75 box IoU and
every edge within 12% of the corresponding model-box dimension. A table or mat
far outside the model proposal cannot replace the page. When edges are missing
or ambiguous, the model box remains and a warning is added. This step may still
snap to a shadow or nearby object, so review the overlay.

The program asks for separate boxes for multiple pages, including open-book
pages. It removes nearly identical duplicate boxes (IoU above 0.95) and flags
substantial overlap. Overlapping pages retain their visible bounds; the program
cannot recover concealed content. Crops are axis-aligned and do not deskew,
rectify perspective, mask nonrectangular objects, or reconstruct missing edges.
A rotated page therefore retains some background within its rectangular crop.
Malformed or out-of-range model coordinates fail visibly instead of becoming
silent full-frame crops.

On the two example captures in this workspace, the contour stage alone found
the paper boundary in `000306.png`; it did not find a matching paper contour in
`000320.png`. The latter must rely on the VLM proposal. This is a useful reason
to keep the model and fallback path rather than using contour detection alone.
Live inference quality remains to be checked against the selected server.

## Verification

```sh
python -m unittest discover -s tests -p test_crop.py -v
```

Tests cover an actual local HTTP exchange with a stub model server, scaled
image uploads, multiple crops at full resolution, EXIF orientation, source
preservation, conservative edge matching, malformed/truncated responses,
transient retries, empty detections, and continuing a batch after an error.
They verify the program contract, not model detection accuracy.
