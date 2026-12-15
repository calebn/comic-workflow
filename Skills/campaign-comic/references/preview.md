# Review a work in progress on a phone

Run the preview from the hydrated campaign workspace. It sends private copies directly to DigitalOcean Spaces. The public website and its Git repository stay unchanged.

## Set up this checkout

Install Python 3.12 and ImageMagick 7. Local checks work offline once the dependencies and browsers are installed. Creating and renewing links require a dedicated credential in the login Keychain. The preview command never calls doctl or uses default AWS credentials.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python boto3==1.44.18 lxml==6.1.1 playwright==1.65.0
.venv/bin/python -m playwright install chromium webkit
```

## Prepare the edition

1. Confirm the current script has the user’s approval. Keep the publication review pending during illustration.
2. Put the lettered PNGs in `Pages`. Use zero-padded page numbers. A partial set works. Without `Read.html` the command builds a basic reader from the available pages.
3. To add supporting views, link local HTML files under `Passes` and `Studies` from `Read.html`. Link back to the reader and use unique filenames. A study named `Scale.html` takes its parent folder’s name. Use local PNG or JPEG files for artwork.
4. Review the text and the referenced images for private material. Keep transcripts, original models and raw files out of the review. The builder drops Markdown, PDF and Blender links. It strips image metadata and converts the display copies to JPEG.
5. Run the local check. It loads the reader in WebKit at phone width and Chromium at desktop width. Both browsers decode all page images and linked artwork before checking navigation, page anchors, expandable panels and horizontal overflow. Inspect the artwork and dialogue separately.

```sh
ed="Issues/001 - Example/Edition 1"
.venv/bin/python tools/comic.py preview "$ed" check
```

## Send the private preview

When the user wants a work-in-progress demo, run the following command after the local review. It includes the local check and verifies the hosted result before returning the links.

```sh
.venv/bin/python tools/comic.py preview "$ed"
```

Give the user the reader, comparisons and study links that the command returns, along with their expiration. Anyone with one link can follow it to the other views for seven days. Keep these URLs out of commits, screenshots, shared logs, and public discussions. Get separate approval before any [public release](psychopomp.md).

Each upload goes under `private/review/<snapshot>/<link-set>/` in the configured private Space. The command checks that anonymous requests to the origin fail and that the signed pages render in both browsers. Use the Space origin. Exclude unsigned templates, image hashes and expiration records under `Private/Previews` from Git. Keep these records for renewal. They stay local after the uploaded files expire.

## Renew a review

Use `list` to find the snapshot ID. Omitting `--id` selects the latest snapshot for this edition. Renewing checks each saved image against its SHA-256 hash and uploads a fresh copy alongside the newly signed pages. Earlier links keep their original expiry. For changed art, create a new preview.

```sh
.venv/bin/python tools/comic.py preview "$ed" list
.venv/bin/python tools/comic.py preview "$ed" renew --id "$snapshot"
```

Renew within seven days for uninterrupted access. After that, renewal works only while the previous copies still exist. If they are gone or their hashes have changed, create a new preview from the checkout. A failed upload leaves the previous record intact.

## Expiration and isolation

Configure a [DigitalOcean lifecycle rule](https://docs.digitalocean.com/products/spaces/how-to/configure-lifecycle-rules/) on the dedicated Space. Scope it to `private/review/`, including incomplete uploads. A 14-day expiration gives users time to renew a seven-day link. Deletion runs asynchronously. Renewal starts the clock again for its new copies. Reserve the prefix for disposable previews.

The preview command has no delete operation. It lists and renews snapshots only for the configured bucket and region.

## Configure private preview hosting

Set these environment variables in the shell that runs the command.

| Variable | Value |
| --- | --- |
| `COMIC_PREVIEW_BUCKET` | Dedicated private Space name |
| `COMIC_PREVIEW_REGION` | Space region |
| `COMIC_PREVIEW_KEYCHAIN_SERVICE` | Service name of the dedicated macOS Keychain item |

The local `check` action needs no storage configuration. The `list` action needs the bucket and region. The `create` and `renew` actions need all three values.

Create a [limited access key](https://docs.digitalocean.com/products/spaces/how-to/manage-access/) scoped to the dedicated Space with read and write access. DigitalOcean bundles delete access into that grant. Use a private ACL and keep provisioning credentials separate.

Store the pair as a generic password in macOS Keychain. Use the configured service name and the Space name as the account. Store the base64 encoding of a two-element JSON array containing the access ID followed by the secret. Pass the value through protected input and keep it out of shell arguments, history, logs and Git.

Test create and renew after rotating the key. Existing links depend on the key that signed them.
