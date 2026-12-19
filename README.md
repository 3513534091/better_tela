# better_tela

> Formerly [`tela_plus`](https://github.com/3513534091/Tela_plus) — renamed on 2026-12-11. The repository,
> the installation folder and the ComfyUI category follow the new name. The save node's id stays
> `TelaSaveVideo`, so workflows built against `tela_plus` keep loading unchanged.

Five small ComfyUI nodes for [`tela`](https://github.com/sfumato-ai/tela):

1. **render a video from a first and/or last frame** — the pair `tela serve` has accepted since 0.5.18
   but which no ComfyUI node exposes;
2. **file a finished render away** into `output/` with a preview — without decoding it;
3. **turn a duration in seconds into a frame count** — tela renders at 24 fps and only accepts
   `17*n+5` frames (5, 22, 39, 56, 73, 90, 107, 124, …);
4. **release tela's VRAM with a button** — refuses while a job is rendering;
5. **load a ComfyUI LoRA into tela** — links the whole ComfyUI loras folder to tela's loras dir,
   outputs the spec for the first/last-frame node's `lora` socket.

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
| `seed` | 0 | with control-after-generate |
| `steps` | 20 | tela 0.5.25 warns that ~6 steps with no LoRA comes out under-denoised and suggests 20–30 (less with a turbo/distilled LoRA) |
| `cfg` | 0.0 | `0` = don't send the field at all, let the server use its default |
| `sampler` | `euler` | ten samplers as of tela 0.5.25: `euler` · `lcm` · `piflow` · `res_multistep` · `res_2s` · `er_sde` · `euler_ancestral` · `dpmpp_2m` · `dpmpp_2m_sde` · `dpmpp_3m_sde` |
| `audio` | `none` | `none` (silent) or `generate` (synthesise a track). **`forced` is not offered**: it means "reuse the sound inside the input clip", and two still frames carry no sound |
| `first_frame` / `last_frame` | — | IMAGE; encoded to PNG data URI for you |
| `prompt_neg` | — | negative prompt; sent as `prompt_neg` |
| `lora` | empty | **socket only** — connect the output of `Load LoRA (Better Tela)`. Unconnected = keep the server's startup state. The node sends `options: ["lora=none", "lora=<spec>"]` |

**Fixed, not inputs:** the model is always `minimax-h3-fl2va-nvfp4.safetensors` (the node description
says so); the file prefix is `better_tela/fl2v`, poll interval 0.5 s, timeout 1800 s. Everything
else — shift, knots, spark, windowing, keyframe pins, CRF/pix_fmt, step cache, spark_topk — is
**simply not sent**: the server default applies. For those knobs use tela's official nodes.

Measured on this machine (RTX 5070 Ti Laptop, 512×768, 22 frames, 6 steps): **14.5 s** end to end
through the node — the raw HTTP request alone is 12.4 s, the rest is PNG encoding plus polling. The
result is 22 frames at 24 fps (0.92 s). Output frame 0 and the last frame land on the inputs with a
mean absolute error of 0.02 — the small residual is VAE round-tripping, not misalignment.

**Progress bar:** tela already reports a percentage on every job, so the node feeds it straight into
ComfyUI's progress bar (`comfy.utils.ProgressBar`, which throttles to 100 ms / 0.5 %). You get a real
`%` on the node the whole way through a long render. Outside ComfyUI the reporting degrades to a
no-op, so the render helper still works from a plain script.

**Verified against tela 0.5.25 (2026-12-19):** a real render with `sampler=res_multistep` and the
default `steps=20` succeeded, and `lora=none` via `options` succeeded.

**Polling survives a temporarily unreachable tela.** During a 960×1280 / 124-frame job on
2026-12-19 the serve refused connections for about 30 s while the process was alive and the
render kept going. The poll loop now treats `TelaUnreachable` as transient: it keeps retrying
until `timeout_s` instead of failing the node and orphaning the job. If the server really is
gone the node fails at `timeout_s` with a message pointing at
`%TEMP%\tela_serve_*\vid_<job_id>.mp4`.

Loopback requests (127.0.0.1 / localhost / ::1) are sent through an explicit **no-proxy opener**, so
a system proxy left pointing at a closed VPN port can never swallow them. (With the registry's
`ProxyOverride` containing `127.*`, urllib would normally bypass anyway — this just makes it certain.)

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

## Node 3 — `视频时长` (`TelaVideoDuration` → `frames: INT`)

One input, one output.

| | |
|---|---|
| `seconds` (FLOAT, default 5.0) | requested clip length in seconds |
| `frames` (INT) | the smallest legal `17*n+5` frame count whose running time (at 24 fps) is **at least** `seconds` |

| seconds | frames | actual |
|---|---|---|
| 0.1 / 0.2 | 5 | 0.21 s |
| 0.5 | 22 | 0.92 s |
| 1 | 39 | 1.63 s |
| 3 | 73 | 3.04 s |
| 5 | 124 | 5.17 s |
| 10 | 243 | 10.13 s |
| 15 | 362 | 15.08 s |

Wire `frames` into the first/last-frame node's `frames` input. It rounds **up** because tela would
round up anyway — asking for 5 s gives 124 frames (5.17 s), not 120 (there is no 120; 107 is 4.46 s).
A request shorter than the minimum clip still returns 5 frames. Invalid input (<= 0) raises.
The Chinese UI shows this node as `视频时长`.

## Node 4 — `释放 tela 显存` (`BetterTelaFreeVRAM`, a button node)

> The id is `BetterTelaFreeVRAM`, not `TelaFreeVRAM`: tela's official pack already registers
> `TelaFreeVRAM`, so sharing the id meant the official node overwrote ours.

A node that is **not** driven by the queue. `web/free_vram.js` (served through `WEB_DIRECTORY`)
adds a **「释放显存」** button to it. Pressing it calls `POST /better_tela/free_vram` on ComfyUI
itself, which:

1. GETs tela's `/health` — if `jobs_in_progress` or `jobs_queued` is non-zero (or `/v1/videos`
   still lists a queued / in_progress job) → **409 error**, nothing is freed;
2. otherwise POSTs tela's `/free` and returns its JSON (`vram_free_mb`, …).

A busy tela shows a red toast such as `释放失败：tela 正在跑视频（进行中 1，排队 0）——等它跑完再释放显存`;
an idle one shows `已释放 tela 显存 · 当前空闲 11038 MB`.

| | |
|---|---|
| input `server_url` | `http://127.0.0.1:8765` |
| button | 释放显存 (calls the route directly, no prompt queued) |
| queued via Queue Prompt | does nothing on purpose — the button is the only trigger |

The route is registered when the package loads (`tela_free_vram.py`, only when running inside
ComfyUI); the pure helper `free_tela_vram()` raises `TelaBusyError` on a busy server.

## Node 5 — `加载 LoRA（Better Tela）` (`BetterTelaLoraLoader` → `lora: STRING`)

tela's HTTP API only takes a **bare model identifier** for a LoRA — any path separator is
rejected (`"'lora' must be a bare model identifier without path separators"`) — and then looks it
up in `<models>/loras` (here `D:\AI\Tela\loras`). ComfyUI keeps its LoRAs elsewhere
(`D:\AI\AIGC_Models\loras`, …). This node bridges the two.

| input | default | notes |
|---|---|---|
| `lora_name` | first of ComfyUI's lora list | populated from `folder_paths.get_filename_list("loras")` |
| `strength` | 1.0 | 0–5 |
| `mode` | `branch` | `branch` is required for INT4/NVFP4 checkpoints like ours; `fold` only for INT8/BF16 bases; `ref` is the CodecOPSD reference-row LoRA |

When the graph runs it makes **the whole folder** available to tela: `D:\AI\Tela\loras` becomes a
**directory link** to the ComfyUI loras directory — no file is copied, every LoRA in the folder is
visible to tela by bare filename.

- **symlink first, junction fallback.** On Windows a real symbolic link needs administrator rights
  (or Developer Mode). The node tries `os.symlink(..., target_is_directory=True)` and, when that is
  refused ("此操作需要管理员权限"), falls back to `mklink /J` — a *junction*, which needs no admin.
  Both are directory links with the same effect: the folder is attached, nothing is duplicated.
- **On this machine (v0.13.1):** `D:\AI\Tela\loras` is a `Junction` →
  `D:\AI\AIGC_Models\loras`; all 33 files in it are visible through the link.
- **Existing folder.** If `D:\AI\Tela\loras` is a plain directory it is renamed to
  `loras.old-<timestamp>` first (nothing lost), then the link is created. If the link already points
  at the same folder it is a no-op; if it points elsewhere only the link itself is replaced.
- **One target folder only.** A `loras` directory can link to exactly one ComfyUI folder. All 24
  LoRAs ComfyUI lists today live in `D:\AI\AIGC_Models\loras`, so that is fine; if H3 LoRAs are
  later put in another ComfyUI LoRA directory, move them into that folder (or re-point the link).

The node then outputs `<name>:<strength>:<mode>` for the first/last-frame node's `lora` socket.

Only MiniMax-H3 LoRAs work with tela (SD/Wan/… LoRAs are different architectures — they will list
but tela cannot use them). On this machine `minimax_h3_fl2v_turbo_8step_v1.2_768p_comfyui_bf16.safetensors`
is present and is the one the 0.5.25 under-denoise warning asks for.

## Install

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/3513534091/better_tela.git
```
Restart ComfyUI. There is no `pip install` step: all five nodes use only the standard library, plus
the `numpy` / `PIL` / `torch` that ComfyUI already ships.

`tela serve` must be running for the render and save nodes (the duration node is pure arithmetic):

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
