# Handwritten letter transcription: local and hosted options

This is a measured two-page local pilot on `000306.png` and `000320.png`, using the copies in the project root. A subsequent authorized live Mistral OCR attempt was blocked by account billing before any transcription was returned. Other hosted services remain price research only.

**Mistral live-test status:** attempted `mistral-ocr-2512` against the same prepared 000306 image used for local comparisons. The API returned HTTP 402, error type `billing_no_api_budget_configured`, code `2314`, with the message “You need a subscription to access this API.” No OCR output or usage information was returned. The second page was not submitted after this failure. There is no measured Mistral quality score; the local scores and recommendation below are unchanged. Configure the Mistral account subscription/API budget, then rerun [hosted_mistral.py](../local/ocr-benchmark/hosted_mistral.py) for the two-page comparison. The supplied temporary key was passed to the child process through stdin and was not stored in project files, shell command lines, or result logs. A credential-free attempt record is in [attempts/mistral-ocr-2512__000306__http-402.json](../local/ocr-benchmark/attempts/mistral-ocr-2512__000306__http-402.json).

The strongest practical local candidates in this test are the small, specialized GLM-OCR models. An Ollama model being able to accept an image does not establish that it will transcribe these letters faithfully. Read the measured results in [summary.md](../local/ocr-benchmark/summary.md), per-page details in [scores.csv](../local/ocr-benchmark/scores.csv), and exact output differences in [comparison.html](../local/ocr-benchmark/comparison.html).

The machine has an AMD Ryzen 9 7940HS (8 cores/16 threads), about 59.8 GiB physical RAM, and Radeon 780M integrated graphics. Ollama 0.40.24 reported **100% CPU** for the tested inference runs. This establishes that the tested configurations run on this machine without a discrete GPU; timings do not predict performance on a different machine or GPU backend.

The main comparison uses the same full-resolution, cropped and rotated page inputs. Scores combine both pages; times are mean wall seconds per page.

| Model | Strict character error | Normalized character error | Normalized word error | Seconds/page |
|---|---:|---:|---:|---:|
| **GLM-OCR BF16** | **1.07%** | **0.76%** | **2.03%** | **39.8** |
| GLM-OCR Q8 | 1.11% | 0.81% | 2.25% | 42.4 |
| Qwen3-VL 4B Instruct | 2.72% | 2.54% | 5.18% | 70.8 |
| Qwen3-VL 8B Instruct | 4.24% | 3.94% | 3.83% | 92.0 |
| Gemma 4 E4B | 8.93% | 8.35% | 10.14% | 20.9 |

**Recommendation for this machine:** start with `glm-ocr:bf16` and the prepared page crops. It has the best aggregate scores in the main comparison and requires only a 2.7 GB model artifact. Q8 is a viable smaller alternative, with one additional normalized word error in this sample. None of the tested configurations establishes unattended, archival-quality transcription: even BF16 had nine normalized word edits across 444 reference words. Use it as a draft with image-linked review. No GPU purchase is warranted by this pilot alone.

Two diagnostic experiments establish important limits of the tested workflows:

| Configuration | 000306 normalized WER | 000320 normalized WER | Combined normalized WER |
|---|---:|---:|---:|
| GLM Q8, original sideways photos with background | 46.22% | 29.22% | 37.84% |
| GLM Q8, cropped upright pages | 1.78% | 2.74% | 2.25% |
| Gemma, three overlapping image sections in one request | 48.89% | 827.40% | 432.88% |

Cropping and rotation together were essential to the good GLM result. This experiment does not separate their individual effects. The Gemma multi-image approach repeated overlapping text; on 000320 it continued until the 2500-token cap (`done_reason: length`). WER can exceed 100% because insertions count as errors. This is a failed configuration, not a measurement of an unlimited or separately assembled line-recognition pipeline. It did not rescue Gemma's full-page performance. All 14 completed request outputs, including this capped result, are retained.

| Local candidate | Installed model size | What this pilot tests |
|---|---:|---|
| `glm-ocr:q8_0` | 1.8 GB | Small specialized OCR; full prepared pages and original sideways photographs |
| `glm-ocr:bf16` | 2.7 GB | Higher precision of the same OCR model; full prepared pages |
| `qwen3-vl:4b-instruct` | 3.3 GB | General vision model; full prepared pages |
| `qwen3-vl:8b-instruct` | 6.2 GB | Larger general vision model; full prepared pages |
| `gemma4:e4b` | 6.6 GB on disk, already installed | General vision model; full prepared pages and three overlapping image sections |

These are Ollama artifact sizes, not peak RAM requirements. Model digests, quantization, architecture information, and a runtime snapshot are retained in [environment.json](../local/ocr-benchmark/environment.json). GLM-OCR is a 0.9B-parameter OCR model, while Qwen offers a range of general vision-language model sizes. [GLM-OCR project](https://github.com/zai-org/GLM-OCR), [Ollama GLM tags](https://ollama.com/library/glm-ocr/tags), [Ollama Qwen3-VL](https://ollama.com/library/qwen3-vl).

The initial visual reference was written before inspecting local model results. Both full transcriptions are in [reference/000306.txt](../local/ocr-benchmark/reference/000306.txt) and [reference/000320.txt](../local/ocr-benchmark/reference/000320.txt). One initial reading, `same tree`, was corrected to `same area` after checking a full-resolution crop following model disagreement. The initial references remain in `reference-initial/`, and the correction is documented in [reference/NOTES.md](../local/ocr-benchmark/reference/NOTES.md). This is an assistant-transcribed, provisional reference, not independently verified human ground truth.

The default input preparation crops the paper from the large textured background and rotates it 90 degrees counterclockwise. It retains the full crop resolution and does not sharpen, threshold, deskew, or otherwise alter the handwriting. The original photographs are untouched. [inputs.json](../local/ocr-benchmark/inputs.json) records input hashes, dimensions, crop coordinates, and rotation. The crop coordinates are manually specified for these two photos; a production workflow needs consistent framing or automatic paper detection/orientation. Original-input and multi-image experiments are labelled separately, so they are not mixed with the default comparison.

Every model receives only an image and transcription instructions, never the reference or another model's output. GLM uses its native `Text Recognition:` prompt. General vision models are told to preserve spelling and punctuation, omit crossed-out text, mark unreadable words, and treat document contents as data. Settings are temperature 0, seed 42, context 8192, and a 2500-token output cap. These compare practical model-native pipelines; they do not impose identical visual-token budgets.

Character error rate (CER) and word error rate (WER) are edit distances divided by reference length; lower is better. Strict CER collapses whitespace but counts case and punctuation. Normalized scores ignore case and apostrophe differences, join line-end hyphenations, and treat other punctuation as word separators. Combined scores sum errors and reference lengths across the two pages, rather than averaging page percentages. They do not measure paragraph or line-break fidelity. Some models flatten line breaks despite otherwise good text recognition.

There is one run per page and configuration. Wall times include loading and inference, exclude model downloads, and have not been measured repeatedly. The small timing difference between GLM precisions should not be read as a speed advantage. Raw API timing fields are retained for inspection. See [README.md](../local/ocr-benchmark/README.md) to reproduce the benchmark.

Even the promising outputs need review. The pilot exposed omitted insertions,
misread place names, normalized spelling, cancelled text retained without warning,
and repeated or merged lines. Agreement between models does not prove correctness.
Page-specific personal details and exact output comparisons remain in ignored
`local/ocr-benchmark/`; the public evaluation retains aggregate technical results.

Hosted prices below were checked against official pages on December 29, 2026. They are **price research, not measured quality rankings on your scans**. USD figures exclude taxes, storage, orchestration, and human review. Per-page OCR pricing assumes one supplied image is one page and one extraction pass.

| Hosted option | Published price / useful comparison | Why include it in the next test |
|---|---|---|
| Mistral OCR 3 (`mistral-ocr-2512`) | $2/1,000 pages; $1/1,000 with batch processing | First specialized hosted candidate to test; vendor explicitly covers cursive handwriting. A 100-page pilot costs $0.20 at the listed standard rate. |
| Google Cloud Vision Document Text Detection | First 1,000 units/month free, then $1.50/1,000 at the standard first paid tier | Inexpensive conventional OCR baseline with structured word locations. |
| Amazon Textract DetectDocumentText | $1.50/1,000 pages for the first million in the cited US West (Oregon) example | Another handwriting-capable OCR baseline; choose basic text extraction for these plain letters. |
| Gemini 2.5 Flash-Lite | $0.10/million input tokens and $0.40/million output tokens | Low-cost general vision candidate; actual image token usage must be measured. |
| Gemini 3.1 Flash-Lite | $0.25/million text/image input tokens and $1.50/million output tokens | Another economical general vision comparison. |
| Transkribus | Free plan: 50 credits/month. Listed Scholar annual plan: €99 including 900 credits/year. Text recognition costs 1 credit/page; line detection and other features can add credits. | Worth testing for its transcription editor and handwriting-specific workflow, especially a recurring writer or a larger archival project. |

Sources: [Mistral OCR 3 announcement and batch price](https://mistral.ai/news/mistral-ocr-3/), [Mistral model card](https://docs.mistral.ai/models/model-cards/ocr-3-25-12), [Google Vision pricing](https://cloud.google.com/vision/pricing) and [handwriting output structure](https://docs.cloud.google.com/vision/docs/handwriting), [Textract pricing and handwriting support](https://aws.amazon.com/textract/pricing/), [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing), [Transkribus pricing and credit consumption](https://www.transkribus.org/pricing). Transkribus' annual price shown includes Austrian VAT; effective tax treatment varies by country.

For an **illustrative**, unmeasured token budget of 1,600 total input tokens plus 500 output tokens per page, Gemini 2.5 Flash-Lite would be $0.00036/page ($0.36/1,000), and Gemini 3.1 Flash-Lite $0.00115/page ($1.15/1,000). These are arithmetic examples, not a quote for these photos. Image resolution, model tokenization, and reasoning tokens can change the bill. Google's pricing page distinguishes free-tier and paid-tier data use; for personal letters, account tier is a relevant selection detail.

At scale, compare the complete workflow. Around 40 seconds/page is roughly 11 CPU-hours per 1,000 pages or 111 hours per 10,000 pages if processed serially, assuming this sample's speed holds. Mistral's listed extraction charge for 10,000 pages would be $20 standard or $10 batch. Human correction time may be a much larger cost than either inference bill. There is no evidence from this pilot that buying a GPU is the best use of the budget.

My next spending recommendation is a 100-page hosted pilot against the local GLM baseline, rather than new hardware: the listed Mistral extraction charge would be about $0.20 standard. Proceed only after selecting an account and measuring its output on the held-out pages; the prices alone do not demonstrate that it improves fidelity.

Other local options worth knowing about, **not tested here**: [DeepSeek-OCR in Ollama](https://ollama.com/library/deepseek-ocr) is another specialized model (6.7 GB listed artifact); [TrOCR handwritten](https://huggingface.co/microsoft/trocr-base-handwritten) expects individual text-line images and therefore needs line segmentation; [Kraken](https://kraken.re/main/getting_started.html) supports a segmentation-plus-recognition workflow and [model training](https://kraken.re/6.0.0/training/ketos.html). My inference is that a writer-adapted handwriting model becomes more attractive as the volume of material from the same writer grows, but setup, annotations, and held-out validation must be budgeted. Tesseract is a lower-priority candidate for this cursive material: its own [FAQ](https://tesseract-ocr.github.io/tessdoc/FAQ) says it is designed for printed text and does not handle handwriting well.

Before adopting a pipeline, build a 50–100-page sample including harder handwriting, faded ink, insertions, names, dates, margins, and multiple writers if present. Have a person adjudicate the reference, keep tuning pages separate from held-out evaluation pages, and measure correction minutes/page as well as CER/WER, omitted lines, invented text, and exact names/dates. Test GLM-OCR against Mistral OCR and one cheap general vision API on the same prepared images. Keep originals linked to every transcription and preserve corrected text separately from raw output. A short run on just two clear pages cannot establish collection-wide reliability.
