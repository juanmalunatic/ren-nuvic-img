"""Prepare Nuvic WebP files and stable R2 object-key manifests."""

from __future__ import annotations

import argparse
import csv
import os
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
from typing import Sequence


PROJECT_ROOT = Path(__file__).resolve().parent
TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
TOKEN_LENGTH = 40

TYPE_SPECS = {
    "dish": {
        "prefix": "dish",
        "id_column": "meal_id",
        "manifest": Path("manifests/meals.csv"),
        "output": Path("output/meals"),
        "object_prefix": "meals",
    },
    "ingredient": {
        "prefix": "ingredient",
        "id_column": "food_id",
        "manifest": Path("manifests/foods.csv"),
        "output": Path("output/foods"),
        "object_prefix": "foods",
    },
}


class PreparationError(Exception):
    """A validation or file preparation failure suitable for CLI display."""


@dataclass(frozen=True)
class ManifestRow:
    original_name: str
    business_id: int
    image_path: str


@dataclass(frozen=True)
class Summary:
    image_type: str
    valid_inputs: int
    existing_mappings: int
    new_mappings: int
    outputs_copied: int
    outputs_present: int
    manifest_path: Path
    output_path: Path


def _random_token() -> str:
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))


def _discover_inputs(input_dir: Path, image_type: str) -> list[tuple[int, Path]]:
    spec = TYPE_SPECS[image_type]
    prefix = str(spec["prefix"])
    pattern = re.compile(rf"^{re.escape(prefix)}_([0-9]+)\.webp$")

    if not input_dir.is_dir():
        raise PreparationError(f"Input directory does not exist: {input_dir}")

    malformed: list[str] = []
    matches: list[tuple[int, Path]] = []
    for path in sorted(input_dir.iterdir(), key=lambda item: item.name):
        if not path.is_file():
            continue
        match = pattern.fullmatch(path.name)
        if match:
            matches.append((int(match.group(1)), path))
        elif path.name.startswith(f"{prefix}_"):
            malformed.append(path.name)

    if malformed:
        raise PreparationError(
            f"Malformed {image_type} input filename(s): {', '.join(malformed)}"
        )

    names_by_id: dict[int, list[str]] = {}
    for business_id, path in matches:
        names_by_id.setdefault(business_id, []).append(path.name)
    duplicates = {
        business_id: names
        for business_id, names in names_by_id.items()
        if len(names) > 1
    }
    if duplicates:
        details = "; ".join(
            f"{business_id}: {', '.join(names)}"
            for business_id, names in sorted(duplicates.items())
        )
        raise PreparationError(f"Duplicate {image_type} business ID(s): {details}")

    noncanonical = [
        path.name
        for business_id, path in matches
        if business_id < 1 or path.name != f"{prefix}_{business_id}.webp"
    ]
    if noncanonical:
        raise PreparationError(
            "Input IDs must be positive canonical integers in filename(s): "
            + ", ".join(noncanonical)
        )

    return sorted(matches, key=lambda item: item[0])


def _load_manifest(
    manifest_path: Path, image_type: str
) -> tuple[dict[int, ManifestRow], bool]:
    spec = TYPE_SPECS[image_type]
    id_column = str(spec["id_column"])
    expected_header = ["original_name", id_column, "image_path"]
    if not manifest_path.exists():
        return {}, False
    if not manifest_path.is_file():
        raise PreparationError(f"Manifest is not a file: {manifest_path}")

    try:
        with manifest_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            rows = list(reader)
    except (OSError, UnicodeError, csv.Error) as exc:
        raise PreparationError(f"Could not read manifest {manifest_path}: {exc}") from exc

    actual_header = rows[0] if rows else []
    if actual_header != expected_header:
        raise PreparationError(
            f"Bad manifest header in {manifest_path}; expected "
            + ",".join(expected_header)
        )

    prefix = str(spec["prefix"])
    object_prefix = str(spec["object_prefix"])
    image_pattern = re.compile(
        rf"^{re.escape(object_prefix)}/[A-Za-z0-9]{{40}}\.webp$"
    )
    manifest_rows: dict[int, ManifestRow] = {}
    used_paths: set[str] = set()

    for line_number, fields in enumerate(rows[1:], start=2):
        if len(fields) != 3:
            raise PreparationError(
                f"Malformed manifest row {line_number} in {manifest_path}"
            )
        original_name, id_text, image_path = fields
        if not re.fullmatch(r"[1-9][0-9]*", id_text):
            raise PreparationError(
                f"Invalid {id_column} at row {line_number} in {manifest_path}: "
                f"{id_text!r}"
            )
        business_id = int(id_text)
        expected_name = f"{prefix}_{business_id}.webp"
        if original_name != expected_name:
            raise PreparationError(
                f"Contradictory original_name at row {line_number} in "
                f"{manifest_path}; expected {expected_name}"
            )
        if not image_pattern.fullmatch(image_path):
            raise PreparationError(
                f"Invalid image_path at row {line_number} in {manifest_path}: "
                f"{image_path!r}"
            )
        if business_id in manifest_rows:
            raise PreparationError(
                f"Duplicate {id_column} {business_id} in {manifest_path}"
            )
        if image_path in used_paths:
            raise PreparationError(
                f"Duplicate image_path {image_path!r} in {manifest_path}"
            )

        row = ManifestRow(original_name, business_id, image_path)
        manifest_rows[business_id] = row
        used_paths.add(image_path)

    return manifest_rows, True


def _write_manifest_atomic(
    manifest_path: Path, image_type: str, rows: dict[int, ManifestRow]
) -> None:
    id_column = str(TYPE_SPECS[image_type]["id_column"])
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            prefix=f".{manifest_path.name}.",
            suffix=".tmp",
            dir=manifest_path.parent,
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["original_name", id_column, "image_path"])
            for business_id in sorted(rows):
                row = rows[business_id]
                writer.writerow(
                    [row.original_name, str(row.business_id), row.image_path]
                )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, manifest_path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _copy_atomic(source: Path, destination: Path) -> None:
    temporary_path: Path | None = None
    try:
        with source.open("rb") as source_handle:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f".{destination.name}.",
                suffix=".tmp",
                dir=destination.parent,
                delete=False,
            ) as destination_handle:
                temporary_path = Path(destination_handle.name)
                shutil.copyfileobj(source_handle, destination_handle)
                destination_handle.flush()
                os.fsync(destination_handle.fileno())
        os.replace(temporary_path, destination)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def prepare_images(image_type: str, root: Path = PROJECT_ROOT) -> Summary:
    """Validate, assign stable mappings, and copy missing outputs."""
    spec = TYPE_SPECS[image_type]
    root = Path(root)
    inputs = _discover_inputs(root / "input", image_type)
    manifest_path = root / Path(spec["manifest"])
    output_path = root / Path(spec["output"])

    rows, manifest_existed = _load_manifest(manifest_path, image_type)
    existing_mapping_count = len(rows)

    output_path.mkdir(parents=True, exist_ok=True)
    used_image_paths = {row.image_path for row in rows.values()}
    new_mapping_count = 0

    for business_id, source in inputs:
        if business_id in rows:
            existing = rows[business_id]
            if existing.original_name != source.name:
                raise PreparationError(
                    f"Manifest mapping for ID {business_id} has original_name "
                    f"{existing.original_name!r}, not {source.name!r}"
                )
            continue

        while True:
            token = _random_token()
            image_path = f"{spec['object_prefix']}/{token}.webp"
            destination = output_path / f"{token}.webp"
            if image_path not in used_image_paths and not destination.exists():
                break

        rows[business_id] = ManifestRow(source.name, business_id, image_path)
        used_image_paths.add(image_path)
        new_mapping_count += 1

    if not manifest_existed or new_mapping_count:
        _write_manifest_atomic(manifest_path, image_type, rows)

    copied_count = 0
    present_count = 0
    for business_id, source in inputs:
        row = rows[business_id]
        filename = row.image_path.rsplit("/", 1)[1]
        destination = output_path / filename
        if destination.exists():
            if not destination.is_file():
                raise PreparationError(
                    f"Mapped output exists but is not a file: {destination}"
                )
            present_count += 1
            continue
        try:
            _copy_atomic(source, destination)
        except OSError as exc:
            raise PreparationError(
                f"Could not copy {source.name} to {row.image_path}: {exc}"
            ) from exc
        copied_count += 1

    return Summary(
        image_type=image_type,
        valid_inputs=len(inputs),
        existing_mappings=existing_mapping_count,
        new_mappings=new_mapping_count,
        outputs_copied=copied_count,
        outputs_present=present_count,
        manifest_path=Path(spec["manifest"]),
        output_path=Path(spec["output"]),
    )


def _print_summary(summary: Summary) -> None:
    print(f"Type: {summary.image_type}")
    print(f"Valid input files: {summary.valid_inputs}")
    print(f"Existing manifest mappings: {summary.existing_mappings}")
    print(f"New mappings added: {summary.new_mappings}")
    print(f"Outputs copied: {summary.outputs_copied}")
    print(f"Outputs already present: {summary.outputs_present}")
    print(f"Manifest: {summary.manifest_path.as_posix()}")
    print(f"Output: {summary.output_path.as_posix()}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare Nuvic image files and stable CSV mappings."
    )
    parser.add_argument("--type", required=True, choices=("dish", "ingredient"))
    args = parser.parse_args(argv)

    try:
        summary = prepare_images(args.type, PROJECT_ROOT)
    except (PreparationError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
