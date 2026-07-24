# Nuvic image export utility

This repository prepares final Nuvic food images for a separate Cloudflare R2
upload step. It gives every image a stable, opaque object key, copies the bytes
unchanged, and records the relationship to the Nuvic business ID in CSV.

It does **not** upload files, contact Cloudflare, construct public URLs, update a
database, or process image contents.

## Directory structure

```text
.
├── input/
├── output/
│   ├── meals/
│   └── foods/
├── manifests/
│   ├── meals.csv
│   └── foods.csv
├── prepare_images.py
├── tests/
├── README.md
├── pytest.ini
└── .gitignore
```

Generated image files and CSV manifests are ignored by Git. The script creates
`manifests/meals.csv` and `manifests/foods.csv` locally as needed, along with
missing `output/` and `manifests/` directories.

## Usage

Requires Python 3.11 or newer. Put production-named WebP files in `input/`:

```text
input/dish_123.webp
input/ingredient_45.webp
```

From PowerShell, prepare either type:

```powershell
python prepare_images.py --type dish
python prepare_images.py --type ingredient
```

The dish command writes `manifests/meals.csv`:

```csv
original_name,meal_id,image_path
dish_123.webp,123,meals/A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0.webp
```

The ingredient command writes `manifests/foods.csv`:

```csv
original_name,food_id,image_path
ingredient_45.webp,45,foods/Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2H1g0.webp
```

These CSV files are final delivery artifacts and must not be committed to this
public repository. They contain the business-ID-to-object-key mapping.
Publishing that mapping would defeat the protection against trivial URL
enumeration provided by the opaque object names.

`image_path` is the R2 object key to use during upload, not a full public URL.
Each basename is a cryptographically secure random 40-character alphanumeric
token. Opaque names prevent trivial enumeration; they are not access control.
Configure access restrictions separately in the system serving the objects.

## Incremental runs

The manifests are persistent mappings and are the source of truth. On later
runs, existing business IDs keep their exact object keys. Only newly discovered
IDs receive mappings, and only missing output files are copied. A completed
rerun does not rewrite the manifest or overwrite output files.

Input files are copied, never renamed, moved, deleted, decoded, or recompressed.
If a copy is interrupted after its mapping is saved, run the same command again:
the missing output is recreated under the already assigned name.

## Verify a run

Read the command summary and compare its `Valid input files` count with the
number of current source files. In PowerShell, counts can also be checked with:

```powershell
@(Get-ChildItem input -File | Where-Object {
    $_.Name -cmatch '^dish_[1-9][0-9]*\.webp$'
}).Count
(Import-Csv manifests/meals.csv).Count
(Get-ChildItem output/meals -File -Filter '*.webp').Count
```

For ingredients:

```powershell
@(Get-ChildItem input -File | Where-Object {
    $_.Name -cmatch '^ingredient_[1-9][0-9]*\.webp$'
}).Count
(Import-Csv manifests/foods.csv).Count
(Get-ChildItem output/foods -File -Filter '*.webp').Count
```

A manifest can contain more rows than the current input set because valid prior
mappings are deliberately retained.

## Tests

Tests use temporary directories and synthetic bytes; no real images or external
services are needed:

```powershell
python -m pytest
```
