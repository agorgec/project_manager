"""Tests for the asset library (no Houdini or Qt needed).

Run with:  python -m pytest tests
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from assetlib import library  # noqa: E402
from assetlib.catalog import MANAGED_KEY, Catalog, CatalogError, CatalogItem, item_uuid  # noqa: E402
from assetlib.cli import main  # noqa: E402
from assetlib.sample import make_sample_job  # noqa: E402


@pytest.fixture
def job(tmp_path):
    return make_sample_job(tmp_path)


def _settings(job):
    return json.loads((job / ".settings.json").read_text())


# ---------------------------------------------------------------- catalog
def test_catalog_has_houdini_schema(tmp_path):
    cat = Catalog(tmp_path / "x.db")
    assert cat.create() is True
    assert cat.create() is False                      # already there
    con = sqlite3.connect(cat.path)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cols = [r[1] for r in con.execute("PRAGMA table_info(items)")]
    assert {"items", "tags", "item_tags", "metadata", "item_metadata"} <= tables
    assert cols == ["id", "name", "color", "thumbnail", "creation_date", "modification_date",
                    "item_type", "item_file", "item_owns_file", "item_data", "status",
                    "marked_for_deletion", "uuid", "parent_id", "render_method"]


def test_catalog_refuses_other_sqlite_files(tmp_path):
    path = tmp_path / "other.db"
    sqlite3.connect(path).execute("CREATE TABLE x (a)").connection.commit()
    with pytest.raises(CatalogError):
        Catalog(path).create()


def test_upsert_updates_in_place(tmp_path):
    cat = Catalog(tmp_path / "x.db")
    cat.create()
    uid = item_uuid("prop/chair")
    cat.upsert(CatalogItem(uid, "chair", "hpr:asset/prop_chair/asset.usda",
                           tags=["wood"], metadata={MANAGED_KEY: "prop/chair", "status": "wip"}))
    cat.upsert(CatalogItem(uid, "chair", "hpr:asset/prop_chair/asset.usda",
                           tags=["oak", "furniture"],
                           metadata={MANAGED_KEY: "prop/chair", "status": "approved"}))
    items = cat.items()
    assert len(items) == 1
    assert items[0].tags == ["furniture", "oak"]
    assert items[0].metadata["status"] == "approved"
    assert items[0].managed and items[0].key == "prop/chair"


def test_remove_keeps_other_items(tmp_path):
    cat = Catalog(tmp_path / "x.db")
    cat.create()
    cat.upsert_many([CatalogItem("a", "a", tags=["t"]), CatalogItem("b", "b", tags=["t"])])
    assert cat.remove(["a"]) == 1
    assert [i.label for i in cat.items()] == ["b"]
    assert cat.items()[0].tags == ["t"]


# ---------------------------------------------------------------- scanning
def test_scan_reads_publishes(job):
    assets = {a.key: a for a in library.scan(job)}
    truck = assets["vehicle/truck"]
    assert truck.unit == "veh_truck"
    assert truck.file_path == "hpr:asset/veh_truck/asset.usda"
    assert {k: r.label for k, r in truck.departments.items()} == {
        "lookdev.usda": "v003", "model.usda": "v004"}
    assert truck.thumbnail is not None and truck.thumbnail.is_file()
    assert truck.tags == ["ground", "hero"]


def test_empty_starters_are_not_publishes(job):
    lamp = next(a for a in library.scan(job) if a.key == "prop/lamp")
    assert not lamp.published
    assert lamp.thumbnail is None


def test_search(job):
    assets = library.scan(job)
    keys = lambda found: sorted(a.key for a in found)  # noqa: E731
    assert keys(library.search(assets, tags=["hero"])) == ["character/hero", "vehicle/truck"]
    assert keys(library.search(assets, "tru")) == ["vehicle/truck"]
    assert keys(library.search(assets, "furniture", category="prop")) == ["prop/chair", "prop/lamp"]
    assert keys(library.search(assets, "furniture", published_only=True)) == ["prop/chair"]
    assert keys(library.search(assets, "human hero")) == ["character/hero"]


# ---------------------------------------------------------------- sync
def test_sync_writes_one_db_per_category(job):
    reports = {r.category: r for r in library.sync(job)}
    assert set(reports) == {"character", "prop", "vehicle"}
    assert all(r.created for r in reports.values())
    assert reports["prop"].written == 1                # lamp has no publish
    items = Catalog(library.catalog_path(job, "vehicle")).items()
    truck = next(i for i in items if i.label == "truck")
    assert truck.uuid == item_uuid("vehicle/truck")
    assert truck.file_path == "hpr:asset/veh_truck/asset.usda"
    assert truck.thumbnail.startswith(b"\x89PNG")
    assert truck.metadata["unit"] == "veh_truck"
    assert truck.metadata["versions"] == "lookdev v003, model v004"


def test_sync_is_repeatable_and_removes_stale_items(job):
    library.sync(job)
    path = library.catalog_path(job, "vehicle")
    Catalog(path).upsert(CatalogItem("by-hand", "hand_made"))   # added in Houdini
    settings = _settings(job)
    del settings["assets"]["vehicle"]["drone"]
    (job / ".settings.json").write_text(json.dumps(settings))
    report = library.sync(job, "vehicle")[0]
    assert not report.created and report.removed == 1
    assert sorted(i.label for i in Catalog(path).items()) == ["hand_made", "truck"]


# ---------------------------------------------------------------- settings
def test_tags_are_normalized_and_join_the_vocabulary(job):
    asset = library.set_asset_info(job, "vehicle", "truck", add_tags=["Big Truck", " RED "],
                                   remove_tags=["hero"])
    assert asset.tags == ["big_truck", "ground", "red"]
    node = _settings(job)["assets"]["vehicle"]["truck"]
    assert node["tags"] == ["big_truck", "ground", "red"]
    assert {"big_truck", "red"} <= set(library.tag_vocabulary(job))
    item = Catalog(library.catalog_path(job, "vehicle")).item(item_uuid("vehicle/truck"))
    assert item.tags == ["big_truck", "ground", "red"]


def test_status_and_description(job):
    library.set_asset_info(job, "prop", "chair", status="approved", description=" Oak chair ")
    chair = next(a for a in library.scan(job) if a.key == "prop/chair")
    assert (chair.status, chair.description) == ("approved", "Oak chair")
    with pytest.raises(ValueError):
        library.set_asset_info(job, "prop", "chair", status="done")


def test_unknown_asset(job):
    with pytest.raises(KeyError):
        library.set_asset_info(job, "prop", "sofa", add_tags=["x"])


def test_add_category_creates_its_db(job):
    path = library.add_category(job, "Furniture")
    assert path == job / "publish" / "assets" / "furniture" / "furniture.db"
    assert Catalog(path).is_valid()
    assert "furniture" in library.categories(job)
    assert _settings(job)["assets"]["furniture"] == {"user_role": "asset_type"}
    with pytest.raises(ValueError):
        library.add_category(job, "../x")


# ---------------------------------------------------------------- cli
def test_cli(job, capsys):
    assert main(["sync", str(job)]) == 0
    assert main(["list", str(job), "--tag", "hero"]) == 0
    out = capsys.readouterr().out
    assert "vehicle/truck" in out and "2 asset(s)" in out
    assert main(["tag", str(job), "prop/sofa", "--add", "x"]) == 1


# ---------------------------------------------------------------- publish fields (hio)
from hio import asset_library  # noqa: E402


def test_parse_tags():
    assert asset_library.parse_tags("Hero, ground  red,,") == ["ground", "hero", "red"]
    assert asset_library.parse_tags("") == []


def test_publish_changes_only_what_was_edited_on_the_node():
    base = {"tags": ["wood"], "description": "Chair", "status": "wip"}
    stored = {"tags": ["hero"], "description": "Oak chair", "status": "approved"}
    # untouched node of an older hip: the Library's edits stay
    assert asset_library.changes(dict(base), base, stored) == {}
    assert asset_library.changes({**base, "status": "review"}, base, stored) == {"status": "review"}
    # cleared on purpose
    assert asset_library.changes({**base, "tags": []}, base, stored) == {"tags": []}
    # one node for many assets, or no known base: only fill in what is missing
    edited = {"tags": ["set_a"], "description": "Crate", "status": "review"}
    assert asset_library.changes(edited, base, stored, fill_only=True) == {}
    assert asset_library.changes(edited, base, {}, fill_only=True) == edited
    assert asset_library.changes(base, base, {}, fill_only=True) == {}
    assert asset_library.changes(edited, None, {"tags": ["hero"]}) == {
        "description": "Crate", "status": "review"}


def test_tag_menu_lists_the_job_vocabulary(job, monkeypatch):
    monkeypatch.delenv("PROJECT_PATH", raising=False)
    assert asset_library.tag_menu() == []
    monkeypatch.setenv("PROJECT_PATH", str(job))
    menu = asset_library.tag_menu()
    assert menu[0::2] == menu[1::2]                   # token, label pairs
    assert {"hero", "wood", "air"} <= set(menu[0::2])


def test_asset_lookup(job):
    assert library.asset(job, "vehicle", "truck").unit == "veh_truck"
    with pytest.raises(KeyError):
        library.asset(job, "vehicle", "boat")


def test_rename_and_delete_tag(tmp_path):
    job = make_sample_job(tmp_path)
    library.sync(job)
    users = [a.key for a in library.scan(job) if "hero" in a.tags]
    changed = library.rename_tag(job, "hero", "Main Hero")
    assert sorted(a.key for a in changed) == sorted(users)
    tags = {a.key: a.tags for a in library.scan(job)}
    assert all("main_hero" in tags[k] and "hero" not in tags[k] for k in users)
    vocab = library.tag_vocabulary(job)
    assert "main_hero" in vocab and "hero" not in vocab
    cat = Catalog(library.catalog_path(job, "vehicle"))
    truck = next(i for i in cat.items() if i.key == "vehicle/truck")
    assert "main_hero" in truck.tags and "hero" not in truck.tags
    library.delete_tag(job, "main_hero")
    assert not any("main_hero" in a.tags for a in library.scan(job))
    assert "main_hero" not in library.tag_vocabulary(job)


def test_unit_layer_and_published_at(tmp_path):
    job = make_sample_job(tmp_path)
    truck = library.asset(job, "vehicle", "truck")
    assert truck.unit_layer(job) == Path(job) / "publish/usd/asset/veh_truck/asset.usda"
    assert truck.published_at == truck.latest.time
    assert library.asset(job, "prop", "lamp").published_at == ""


def test_has_unit_layer_reads_the_version_folder(tmp_path):
    # HPR unit layers are folders of versions (asset.usda/asset_v001.usda)
    job = make_sample_job(tmp_path)
    truck = library.asset(job, "vehicle", "truck")
    assert truck.unit_layer(job).is_dir()
    assert truck.has_unit_layer(job)
    assert truck.file_path == "hpr:asset/veh_truck/asset.usda"
    for f in truck.unit_layer(job).iterdir():
        f.unlink()
    assert not truck.has_unit_layer(job)
