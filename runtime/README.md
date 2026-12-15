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

## Asset transfer

The campaign launcher installs the hash-locked `assets.lock` with Python 3.12 in a separate `.assets` environment. DVC and the preview client have independent S3 library requirements. DVC runs without source control inside Studio. The campaign tracks only three directory pointers in the single atomic manifest `Campaign/assets.lock`. Run `./comic save` from the campaign root to upload before changing those pointers.

Preview storage is configured separately. A preview credential must never have access to the production bucket. The workflow does not delete cloud objects. Keep historical file versions and test recovery before applying any retention policy.
