# Runtime

Use Python 3.12 for lettering and preview. From the repository root:

```sh
uv venv --python 3.12 .venv
uv pip sync --python .venv/bin/python --require-hashes runtime/lettering.lock
.venv/bin/python -m playwright install chromium webkit
.venv/bin/python runtime/smoke.py ENGINE_DIR EDITION_DIR 09
```

The smoke check renders a page into a temporary directory and compares it pixel-for-pixel with `Pages/09.png`. It needs the edition's inputs and fonts, ImageMagick `magick` and Poppler `pdftoppm` on PATH. Matching versions and fonts matter: different rasterizers can change pixels. The verified machine used Python 3.12.16, ImageMagick 7.1.2-36 and pdftoppm 26.11.0. Install Chromium and WebKit separately as above for browser previews. Cloud preview workflows also require their own credentials and services.

Blender staging uses a separate Python 3.13 environment. Its lock targets Apple Silicon macOS; resolve a platform-specific lock for other platforms. It is large and independent of the lettering environment:

```sh
uv venv --python cpython-3.13-macos-aarch64-none .venv-blender
uv pip sync --python .venv-blender/bin/python --require-hashes runtime/blender.lock
```

The `.in` files declare direct pins; regenerate locks with `uv pip compile --generate-hashes`, specifying the Python version and platform used by the existing lock. The campaign launcher requests native Apple Silicon Python even when uv runs under Rosetta. If an earlier failed install left an Intel environment, move Studio/.blender aside and run `./comic blender` again. Both that command and `./comic doctor` check that the interpreter can actually load Blender. Run a blocking shot separately to verify the renderer.

## ComfyUI and Flux GGUF

The ComfyUI runtime uses `runtime/comfy.json` and the hash-locked `runtime/comfy.lock` for Apple Silicon Python 3.12. It installs `.comfy`, clones pinned `ComfyUI` and `ComfyUI-GGUF` commits under `.comfyui`, writes `extra_model_paths.yaml`, and caches verified model files under `~/.cache/comic-workflow/comfy-models` or `COMIC_COMFY_MODELS`.

```sh
./comic comfy setup --profile flux-schnell-gguf
./comic comfy status
./comic comfy smoke --out /tmp/comfy-smoke
```

Pass `--skip-models` to `setup` to install the Python environment and repositories without downloading weights. Set `HF_TOKEN` only when downloading gated models. The `status` command reports `runtime_ready` and `models_ready` for the selected profile. It exits `1` when the runtime is incomplete or any profile model file is missing or has the wrong size. The `smoke` command starts a local ComfyUI server, verifies `UnetLoaderGGUF`, generates a PNG, and writes `smoke-receipt.json` in the output directory. During ComfyUI startup, an optional `comfy_angle` warning from `nodes_glsl.py` is expected and does not affect Flux generation.

## MPFB2 character runtime

The MPFB2 runtime uses `runtime/mpfb.json` to pin the MPFB2 addon commit and nine CC0 MakeHuman asset packs. It clones MPFB2 under `.mpfb/repo`, links `.mpfb/scripts/addons/mpfb`, and caches verified pack archives and extracted data under `~/.cache/comic-workflow/mpfb-assets` or `COMIC_MPFB_ASSETS`.

```sh
./comic mpfb setup
./comic mpfb status
```

Pass `--skip-assets` to `setup` to install the addon without downloading asset packs. Run `./comic mpfb assets` to download, verify, and unpack the asset packs into `data`. The `status` command reports `repo_ready` and `assets_ready` and exits `1` when the addon link, commit, or any verified pack is missing. Set `BLENDER_USER_SCRIPTS` to `Studio/.mpfb/scripts` when invoking Blender to load the MPFB2 addon.

## MLX Z-Image runtime

The Apple Silicon MLX runtime uses `runtime/mflux.json` to pin Python `>= 3.12`, `mflux==0.25.0`, `mlx==0.32.5`, `pillow==13.0.0`, the default `mflux-community/z-image-turbo-mflux-q8` model (`guidance=0.0`, `default_steps=9`), and the four `z_image_turbo` attention LoRA targets (`to_q`, `to_k`, `to_v`, `to_out.0`, blocks `0..30`, rank `16`, alpha `16.0`). It installs a dedicated `venv` under `~/.cache/comic-workflow/mflux` or `COMIC_MFLUX_HOME` (overridable with `--root`) and writes `install-receipt.json`.

```sh
python3 runtime/mflux.py install
python3 runtime/mflux.py status
python3 runtime/mflux.py smoke
```

The `install` command is idempotent and checks `mflux-train` and `mflux-generate-z-image-turbo` in `venv/bin`. The `status` command checks Python version, pinned packages, required binaries, and the local HuggingFace cache (`HF_HUB_CACHE` or `HF_HOME`), exiting `1` when the runtime is incomplete (a missing HuggingFace cache alone still exits `0`). The `smoke` command verifies `mflux`, `mlx.core`, `PIL.Image`, and Metal GPU availability. Both `runtime/mflux.json` and the inference tools enforce `bake_lora: false` (`--no-bake-lora`) because baking LoRA deltas into 8-bit quantized weights truncates approximately 44% of LoRA updates.

## Asset transfer

The campaign launcher installs the hash-locked `assets.lock` with Python 3.12 in a separate `.assets` environment. DVC and the preview client have independent S3 library requirements. DVC runs without source control inside Studio. The campaign tracks only three directory pointers in the single atomic manifest `Campaign/assets.lock`. Run `./comic save` from the campaign root to upload before changing those pointers.

Preview storage is configured separately. A preview credential must never have access to the production bucket. The workflow does not delete cloud objects. Keep historical file versions and test recovery before applying any retention policy.
