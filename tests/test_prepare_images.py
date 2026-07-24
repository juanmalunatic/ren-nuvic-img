from __future__ import annotations

import csv
from pathlib import Path
import re

import pytest

import prepare_images as app


DISH_HEADER = ["original_name", "meal_id", "image_path"]
FOOD_HEADER = ["original_name", "food_id", "image_path"]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "input").mkdir()
    return tmp_path


def write_input(root: Path, name: str, data: bytes | None = None) -> Path:
    path = root / "input" / name
    path.write_bytes(data if data is not None else f"bytes:{name}".encode())
    return path


def read_csv(path: Path) -> list[list[str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle))


def write_csv(path: Path, rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(rows)


def mapped_output(root: Path, row: list[str]) -> Path:
    return root / "output" / Path(row[2])


def test_new_dishes_are_sorted_and_copied(project: Path) -> None:
    source_20 = write_input(project, "dish_20.webp", b"twenty")
    source_3 = write_input(project, "dish_3.webp", b"three")

    summary = app.prepare_images("dish", project)

    rows = read_csv(project / "manifests/meals.csv")
    assert rows[0] == DISH_HEADER
    assert [row[1] for row in rows[1:]] == ["3", "20"]
    assert mapped_output(project, rows[1]).read_bytes() == source_3.read_bytes()
    assert mapped_output(project, rows[2]).read_bytes() == source_20.read_bytes()
    assert summary.new_mappings == 2
    assert summary.outputs_copied == 2


def test_new_ingredients_are_sorted_and_copied(project: Path) -> None:
    write_input(project, "ingredient_11.webp", b"eleven")
    write_input(project, "ingredient_2.webp", b"two")

    app.prepare_images("ingredient", project)

    rows = read_csv(project / "manifests/foods.csv")
    assert rows[0] == FOOD_HEADER
    assert [row[1] for row in rows[1:]] == ["2", "11"]
    assert mapped_output(project, rows[1]).read_bytes() == b"two"
    assert mapped_output(project, rows[2]).read_bytes() == b"eleven"


@pytest.mark.parametrize("image_type,name", [
    ("dish", "dish_1.webp"),
    ("ingredient", "ingredient_1.webp"),
])
def test_generated_basename_is_40_alphanumeric_characters(
    project: Path, image_type: str, name: str
) -> None:
    write_input(project, name)

    app.prepare_images(image_type, project)

    manifest = "meals.csv" if image_type == "dish" else "foods.csv"
    image_path = read_csv(project / "manifests" / manifest)[1][2]
    basename = image_path.split("/")[1].removesuffix(".webp")
    assert re.fullmatch(r"[A-Za-z0-9]{40}", basename)


def test_rerun_preserves_mapping_and_has_no_duplicate_rows(project: Path) -> None:
    write_input(project, "dish_8.webp")
    app.prepare_images("dish", project)
    before = (project / "manifests/meals.csv").read_bytes()

    summary = app.prepare_images("dish", project)

    assert (project / "manifests/meals.csv").read_bytes() == before
    assert len(read_csv(project / "manifests/meals.csv")) == 2
    assert summary.new_mappings == 0
    assert summary.outputs_copied == 0
    assert summary.outputs_present == 1


def test_incremental_run_keeps_old_mapping_and_adds_only_new_id(
    project: Path,
) -> None:
    write_input(project, "dish_10.webp")
    app.prepare_images("dish", project)
    old_row = read_csv(project / "manifests/meals.csv")[1]
    write_input(project, "dish_2.webp")

    summary = app.prepare_images("dish", project)

    rows = read_csv(project / "manifests/meals.csv")
    assert [row[1] for row in rows[1:]] == ["2", "10"]
    assert next(row for row in rows[1:] if row[1] == "10") == old_row
    assert summary.existing_mappings == 1
    assert summary.new_mappings == 1
    assert summary.outputs_copied == 1
    assert summary.outputs_present == 1


def test_existing_mapping_with_missing_output_uses_same_name(project: Path) -> None:
    source = write_input(project, "dish_7.webp", b"recover me")
    token = "R" * 40
    write_csv(
        project / "manifests/meals.csv",
        [DISH_HEADER, ["dish_7.webp", "7", f"meals/{token}.webp"]],
    )

    summary = app.prepare_images("dish", project)

    destination = project / "output/meals" / f"{token}.webp"
    assert destination.read_bytes() == source.read_bytes()
    assert read_csv(project / "manifests/meals.csv")[1][2] == (
        f"meals/{token}.webp"
    )
    assert summary.new_mappings == 0
    assert summary.outputs_copied == 1


def test_existing_output_is_not_overwritten(project: Path) -> None:
    source = write_input(project, "dish_4.webp", b"first")
    app.prepare_images("dish", project)
    row = read_csv(project / "manifests/meals.csv")[1]
    destination = mapped_output(project, row)
    assert destination.read_bytes() == b"first"
    source.write_bytes(b"changed input")

    summary = app.prepare_images("dish", project)

    assert destination.read_bytes() == b"first"
    assert summary.outputs_present == 1


def test_input_files_are_never_modified_or_removed(project: Path) -> None:
    dish = write_input(project, "dish_1.webp", b"dish bytes")
    ingredient = write_input(project, "ingredient_2.webp", b"food bytes")
    before = {path.name: path.read_bytes() for path in (project / "input").iterdir()}

    app.prepare_images("dish", project)

    after = {path.name: path.read_bytes() for path in (project / "input").iterdir()}
    assert after == before
    assert dish.exists()
    assert ingredient.exists()


def test_opposite_type_valid_files_are_ignored(project: Path) -> None:
    write_input(project, "dish_1.webp")
    write_input(project, "ingredient_2.webp")

    summary = app.prepare_images("dish", project)

    rows = read_csv(project / "manifests/meals.csv")
    assert [row[0] for row in rows[1:]] == ["dish_1.webp"]
    assert not (project / "manifests/foods.csv").exists()
    assert not (project / "output/foods").exists()
    assert summary.valid_inputs == 1


@pytest.mark.parametrize(
    "image_type,bad_name",
    [
        ("dish", "dish_abc.webp"),
        ("dish", "dish_4_manual_quality_medium.webp"),
        ("ingredient", "ingredient_12.jpg"),
        ("ingredient", "ingredient_.webp"),
    ],
)
def test_malformed_requested_type_fails_before_changes(
    project: Path, image_type: str, bad_name: str
) -> None:
    write_input(project, bad_name)

    with pytest.raises(app.PreparationError, match="Malformed"):
        app.prepare_images(image_type, project)

    assert not (project / "manifests").exists()
    assert not (project / "output").exists()


def test_duplicate_input_ids_fail_before_processing(project: Path) -> None:
    write_input(project, "dish_1.webp")
    write_input(project, "dish_01.webp")

    with pytest.raises(app.PreparationError, match="Duplicate.*ID"):
        app.prepare_images("dish", project)

    assert not (project / "manifests").exists()
    assert not (project / "output").exists()


def test_bad_manifest_header_fails_clearly(project: Path) -> None:
    write_input(project, "dish_1.webp")
    manifest = project / "manifests/meals.csv"
    write_csv(manifest, [["wrong", "meal_id", "image_path"]])

    with pytest.raises(app.PreparationError, match="Bad manifest header"):
        app.prepare_images("dish", project)


def test_contradictory_manifest_row_fails_clearly(project: Path) -> None:
    write_input(project, "dish_1.webp")
    write_csv(
        project / "manifests/meals.csv",
        [DISH_HEADER, ["dish_2.webp", "1", f"meals/{'A' * 40}.webp"]],
    )

    with pytest.raises(app.PreparationError, match="Contradictory original_name"):
        app.prepare_images("dish", project)


def test_duplicate_manifest_id_fails(project: Path) -> None:
    write_csv(
        project / "manifests/meals.csv",
        [
            DISH_HEADER,
            ["dish_1.webp", "1", f"meals/{'A' * 40}.webp"],
            ["dish_1.webp", "1", f"meals/{'B' * 40}.webp"],
        ],
    )

    with pytest.raises(app.PreparationError, match="Duplicate meal_id 1"):
        app.prepare_images("dish", project)


def test_duplicate_manifest_image_path_fails(project: Path) -> None:
    path = f"foods/{'C' * 40}.webp"
    write_csv(
        project / "manifests/foods.csv",
        [
            FOOD_HEADER,
            ["ingredient_1.webp", "1", path],
            ["ingredient_2.webp", "2", path],
        ],
    )

    with pytest.raises(app.PreparationError, match="Duplicate image_path"):
        app.prepare_images("ingredient", project)


def test_random_token_collision_is_retried(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_input(project, "dish_1.webp")
    collision = "A" * 40
    accepted = "B" * 40
    output_dir = project / "output/meals"
    output_dir.mkdir(parents=True)
    (output_dir / f"{collision}.webp").write_bytes(b"occupied")
    tokens = iter([collision, accepted])
    monkeypatch.setattr(app, "_random_token", lambda: next(tokens))

    app.prepare_images("dish", project)

    row = read_csv(project / "manifests/meals.csv")[1]
    assert row[2] == f"meals/{accepted}.webp"
    assert (output_dir / f"{collision}.webp").read_bytes() == b"occupied"


def test_manifest_replace_is_atomic_and_leaves_no_temporary_files(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_input(project, "dish_1.webp")
    real_replace = app.os.replace
    manifest_replace: list[tuple[Path, Path]] = []

    def recording_replace(source: str | Path, destination: str | Path) -> None:
        source_path = Path(source)
        destination_path = Path(destination)
        if destination_path.name == "meals.csv":
            assert source_path.parent == destination_path.parent
            assert source_path.exists()
            manifest_replace.append((source_path, destination_path))
        real_replace(source, destination)

    monkeypatch.setattr(app.os, "replace", recording_replace)

    app.prepare_images("dish", project)

    assert len(manifest_replace) == 1
    assert not list((project / "manifests").glob("*.tmp"))
    assert not list((project / "manifests").glob(".*.tmp"))


def test_copy_failure_cleans_partial_output_and_preserves_mapping(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_input(project, "dish_5.webp", b"complete source")

    def failing_copy(source, destination, length=0) -> None:
        destination.write(b"partial")
        raise OSError("simulated copy failure")

    monkeypatch.setattr(app.shutil, "copyfileobj", failing_copy)

    with pytest.raises(app.PreparationError, match="simulated copy failure"):
        app.prepare_images("dish", project)

    rows = read_csv(project / "manifests/meals.csv")
    assert len(rows) == 2
    destination = mapped_output(project, rows[1])
    assert not destination.exists()
    assert not list((project / "output/meals").glob("*.tmp"))
    assert not list((project / "output/meals").glob(".*.tmp"))


def test_noop_cli_summary_reports_zero_new_and_copied(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_input(project, "dish_9.webp")
    app.prepare_images("dish", project)
    monkeypatch.setattr(app, "PROJECT_ROOT", project)

    exit_code = app.main(["--type", "dish"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "New mappings added: 0" in captured.out
    assert "Outputs copied: 0" in captured.out


def test_csv_image_paths_always_use_forward_slashes(project: Path) -> None:
    write_input(project, "ingredient_3.webp")

    app.prepare_images("ingredient", project)

    image_path = read_csv(project / "manifests/foods.csv")[1][2]
    assert image_path.startswith("foods/")
    assert "\\" not in image_path
