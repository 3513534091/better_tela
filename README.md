# better_tela

> Formerly [`tela_plus`](https://github.com/3513534091/Tela_plus) — renamed on 2026-12-11. The repository,
> the installation folder and the ComfyUI category follow the new name. The save node's id stays
> `TelaSaveVideo`, so workflows built against `tela_plus` keep loading unchanged.

Two small ComfyUI nodes for [`tela`](https://github.com/sfumato-ai/tela):

1. **render a video from a first and/or last frame** — the pair `tela serve` has accepted since 0.5.18
   but which no ComfyUI node exposes;
2. **file a finished render away** into `output/` with a preview — without decoding it.

## Why

`tela` ships two ComfyUI nodes of its own — `TelaVideoRender` (text-to-video, and image-to-video
through `input_reference`) and `TelaImageRender`. That leaves two gaps this package fills:

- **First/last frames are unreachable from the UI.** Since 0.5.18 `/v1/videos` accepts `first_frame`
  and `last_frame`, but the images have to be shipped as **data URIs** and only work on the FL2VA
  checkpoint. No node offers those inputs.
- **A finished render comes back as a bare path string.** Turning that into something previewable
  normally means decoding the clip into an `IMAGE` batch: hundreds of megabytes of RAM, an ffmpeg
  round trip, and a re-encode — for a file that is already encoded.

Both nodes talk HTTP to a running `tela serve`, so they get the KV cache and the warm weights that
the subprocess-based plugins throw away on every queue.

## Node 1 — `Better Tela First/Last Frame Video`

Category `better_tela`. Queues one `/v1/videos` job, polls it, pulls the MP4 down, saves it under
`output/` with a running counter and shows a video preview. Also returns the saved path as
`video_path` if you want to keep going downstream.

**What the two images mean — they are not reference images:**

| You connect | You get |
|---|---|
| `first_frame` only | image-to-video: frame 0 is exactly that picture |
| `last_frame` only | the clip resolves *into* that picture |
| both | a transition; give the same image twice for a seamless loop |

Reference images (`refs` / `input_reference`, used by the official `TelaVideoRender.ref_image`) are a
different feature: they preserve identity or material and leave the composition free.

| Input | Default | Notes |
|---|---|---|
| `server_url` | `http://127.0.0.1:8765` | upstream defaults to `8080`; this machine runs 8765 |
| `prompt` | — | what happens *between* the frames |
| `width` / `height` | 512 / 768 | must be multiples of 32; the node says so and suggests the nearest legal size |
| `frames` | 22 | tela rounds up to `17*n+5` (5, 22, 39, 56, 73, 90, 107, 124, …) |
| `seed` / `steps` / `cfg` | 0 / 20 / 0.0 | steps default 20: tela 0.5.25 warns that ~6 steps with no LoRA comes out under-denoised and suggests 20–30 (less with a turbo/distilled LoRA). `cfg = 0` means "leave it to the server" |
| `sampler` | `euler` | ten samplers as of tela 0.5.25: `euler` · `lcm` · `piflow` · `res_multistep` · `res_2s` · `er_sde` · `euler_ancestral` · `dpmpp_2m` · `dpmpp_2m_sde` · `dpmpp_3m_sde`. `pika_6` is not offered |
| `audio` | `none` | `none` (silent) or `generate` (synthesise a track). **`forced` is not offered**: it means "reuse the sound inside the input clip", and two still frames carry no sound, so tela answers *"the render needs the clip's sound (forced audio)"*. Need a clip's own audio preserved? Use a reference video with tela's `TelaVideoRender` |
| `first_frame` / `last_frame` | — | IMAGE; encoded to PNG data URI for you |
| `prompt_neg` | — | sent as `prompt_neg`; the key is **not** `negative_prompt` |
| `model` | `minimax-h3-fl2va-nvfp4.safetensors` | must be FL2VA for first/last frames; switching reloads weights (~3–4 s) |
| `shift` | `12/3` | a **string** — sending the number 12 is a 400 |
| `knots` | empty | e.g. `1.0,0.9,0.7,0.4,0.0`; empty = omitted |
| `spark` | `auto` | `auto` leaves the server default alone; `on` / `off` force it |
| `filename_prefix` | `better_tela/fl2v` | slash makes a subfolder, counter is appended, nothing is overwritten |
| `poll_interval_s` / `timeout_s` | 0.5 / 1800 | on timeout the job is cancelled on the server too |

Measured on this machine (RTX 5070 Ti Laptop, 512×768, 22 frames, 6 steps): **14.5 s** end to end
through the node — the raw HTTP request alone is 12.4 s, the rest is PNG encoding plus polling. The
result is 22 frames at 24 fps (0.92 s). Output frame 0 and the last frame land on the inputs with a
mean absolute error of 0.02 — the small residual is VAE round-tripping, not misalignment.

**Progress bar:** tela already reports a percentage on every job, so the node feeds it straight into
ComfyUI's progress bar (`comfy.utils.ProgressBar`, which throttles to 100 ms / 0.5 %). You get a real
`%` on the node the whole way through a long render. Outside ComfyUI the reporting degrades to a
no-op, so the render helper still works from a plain script.

**Advanced inputs:** sixteen knobs sit behind the node's Advanced toggle so the default view stays
short — `shift`, `knots`, `spark`, the tela 0.5.20 passthroughs, and the 0.5.25 additions below.

| Advanced input | Default | What it does |
|---|---|---|
| `window_frames` | 0 = off | renders the clip in constant-VRAM windows of this many frames (snapped to `17n+5`, min 39) instead of one pass — the lever for long clips that would otherwise swap |
| `window_overlap` | 0 | overlap frames between neighbouring windows; pair with `window_frames`, e.g. 124 + 22 |
| `window_blend` | empty | `auto` / `average` / `pin` / `warmup`, optionally parameterised: `warmup:4:5`, `pin:carry` |
| `window_rope` | empty | `local` (time resets per window) / `global` (one continuous clock) |
| `spark_reblock_reuse` | `auto` | Spark reblock reuse; `auto` = don't send the key at all |
| `spark_topk` | 0 = omit | Spark top-k fraction 0–0.95 (sent as `spark-topk`) |
| `keyframe_until` | 0 = no limit | how far into the clip the keyframes keep steering before the model is let go |
| `pins` | empty | keyframe pins, e.g. `f0,none,...`; empty = omit |
| `lora` | empty | per-request LoRA (tela 0.5.23+). Empty = keep the server's startup state; `none` unloads it; otherwise `<file.safetensors>[:strength[:branch\|fold\|ref]]`. The node sends `lora=none` first, then `lora=<spec>` in `options` |
| `step_cache` | empty | LiteCa step cache (tela 0.5.24, 1.7–1.8× faster multistep): `off` · `reuse` · `tea` · `taylor` · `reuse+tea` · `reuse+taylor`; sent as `step-cache=<v>` in `options` |
| `extra_options` | empty | raw `options` lines, one per line — the escape hatch for anything not covered above |
| `crf` | -1 = server default (16) | x264 CRF 0–51; higher = smaller and rougher |
| `pix_fmt` | `default` | `yuv444p` keeps more chroma than `yuv420p` |

Every one of them has a "leave it alone" default, so nothing silently overrides a server-side
setting. Measured on this machine (128×96, 5 frames, 1 step): `crf=51` alone cut the file from
3235 to 1746 bytes, `pix_fmt=yuv444p` alone changed the stream to yuv444p — both effects verified
independently. `window_frames=39` was accepted and rendered 39 frames end to end, but 39 frames is a
single window, so the **multi-window** path is still unverified: proving it needs a long clip.

**Verified against tela 0.5.25 (2026-12-19):** a real render with `sampler=res_multistep` and the
new default `steps=20` succeeded, `lora=none` via `options` succeeded, and these keys were accepted
(both spellings): `window_overlap` / `window-overlap`, `window_blend`, `window_rope`, `spark_topk` /
`spark-topk`, `options: ["step-cache=tea"]`. Acceptance (202) is not the same as effect for the
window/topk knobs — no multi-window or step-cache benchmark was run yet.

## Node 2 — `Better Tela Save Video`

Category `better_tela`. `TelaVideoRender` hands back a plain **string** holding the path of a
finished MP4. This node does the boring thing instead:

> copy the bytes into ComfyUI's `output` folder, then tell the frontend it's there.

Zero decode. Zero re-encode. No `opencv`, no `torch`, no `imageio-ffmpeg`, no requirements at all.

| Input | Type | Meaning |
|---|---|---|
| `video_path` | STRING, **socket only** | wire it to the `video_path` output of `TelaVideoRender`. There is deliberately no text widget: with nothing to hide when the link is made, the slot stays level with the output. |
| `filename_prefix` | STRING | destination under `ComfyUI/output`; a slash creates a subfolder (`tela/video` → `output/tela/video_00001_.mp4`) |
| `mode` | combo | `copy` · `hardlink` · `move` |

It is a **terminal node**: no output slots at all. A running counter is appended (`_00001_`, `_00002_`,
…), so **nothing is ever overwritten**, and the saved clip shows up as a normal video preview in the
ComfyUI UI straight from the node.

### Modes

- **`copy`** (default) — duplicate the file. Safe, costs disk.
- **`hardlink`** — a second name for the same bytes on the same volume. Free and instant; falls back
  to a copy automatically when the volumes differ (hardlinks cannot cross volumes).
- **`move`** — take the file away. Useful when the render went to `%TEMP%` and you only want the
  archived copy.

## Install

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/3513534091/better_tela.git
```
Restart ComfyUI. There is no `pip install` step: both nodes use only the standard library, plus the
`numpy` / `PIL` / `torch` that ComfyUI already ships.

`tela serve` must be running for both nodes:

```bash
tela serve --models D:\AI\Tela --checkpoint minimax-h3-ref2va-nvfp4.safetensors \
           --quant dit=nvfp4 --vram-budget 12gb --port 8765
```

First/last frames additionally need an **FL2VA** checkpoint in `diffusion_models/`; the node switches
to it per request via the `model` field, which costs a ~3–4 s weight reload the first time.

## Usage

```
first_frame ─┐
             ├─▶ Better Tela First/Last Frame Video ──▶ output/better_tela/fl2v_00001_.mp4 + preview
last_frame  ─┘

TelaVideoRender.video_path ──▶ Better Tela Save Video ──▶ output/tela/video_00001_.mp4 + preview
```

## Localisation

Only a **Chinese** locale ships (`locales/zh/nodeDefs.json`). When the UI language is 中文 the node
name, description and socket labels/tooltips come from there; for any other UI language the default
English text in the Python schema is shown, so there is no `locales/en`:

```
better_tela/
  locales/
    zh/nodeDefs.json   ← { "<NodeType>": { display_name, description, inputs: { <id>: {name, tooltip} } } }
```

This is a plain core feature: `server.py` serves everything under `custom_nodes/*/locales/*/`
at `/i18n` and the frontend merges it over its built-in strings.

**What actually gets translated, and what cannot be.** The node name, the node description and the
socket hover all go through the i18n store, so they follow the UI language. The right-hand *info
panel* does not: it renders whatever `/object_info` reports, so the per-input tooltip column shows the
schema strings, which are English. Those therefore stay in the Python schema — moving them into
`locales/` made the column empty instead of Chinese. Verified by removing them and watching the panel
go blank.

Codes the frontend knows: `en`, `zh`, `zh-TW`, `ja`, `ko`, `ru`, `fr`, `de`, `es`, `it`, `pt-BR`,
`tr`, `fa`, `he`, `ar`.

## Compatibility

- Modern ComfyUI (the `comfy_api.latest` / `io.ComfyNode` generation) gets **v3 nodes** with native
  `ui.PreviewVideo` results.
- Older builds automatically fall back to **classic `INPUT_TYPES` nodes** that report their result
  through the legacy `gifs` UI payload.
- Works next to `tela`'s own nodes.

## Notes

Two things the HTTP API does not offer, and therefore neither do these nodes: `sigmas` / `denoise`
(so no latent-refine second pass) and LoRA stacks (only `--lora` at launch). Live preview and AV-latent
upscaling need in-process access and belong to the subprocess/ctypes plugins instead.

Written with an AI coding agent (DeepSeek Harness) after
[`tela` #144](https://github.com/sfumato-ai/tela/issues/144) showed that a finished render can be
lost to a single transient poll error.

## License

MIT
