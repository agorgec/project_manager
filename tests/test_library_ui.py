"""Tests for the library browser widget (offscreen Qt) and the job data
source plugin (Houdini stubbed out).

Run with:  python -m pytest tests
"""

import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python3.11libs"))

from assetlib import library  # noqa: E402
from assetlib.catalog import Catalog, item_uuid  # noqa: E402
from assetlib.sample import make_sample_job  # noqa: E402


@pytest.fixture
def job(tmp_path):
    job = make_sample_job(tmp_path)
    library.sync(job)
    return job


# ---------------------------------------------------------------- data source
class FakeGallerySource:
    """hou.AssetGalleryDataSource over a .db, read and tag through Catalog."""

    def __init__(self, path, args=None):
        self.cat = Catalog(path)

    def isValid(self):
        return self.cat.is_valid()

    def _item(self, item_id):
        return self.cat.item(item_id)

    def itemIds(self):
        return [i.uuid for i in self.cat.items()]

    def label(self, item_id):
        return self._item(item_id).label

    def filePath(self, item_id):
        return self._item(item_id).file_path

    def tags(self, item_id):
        return self._item(item_id).tags

    def addTag(self, item_id, tag):
        item = self._item(item_id)
        item.tags.append(tag)
        self.cat.upsert(item)
        return True


@pytest.fixture
def plugin(monkeypatch):
    hou = types.ModuleType("hou")
    hou.AssetGalleryDataSource = FakeGallerySource
    husd = types.ModuleType("husd")
    ds = types.ModuleType("husd.datasource")

    class DataSource:
        def __init__(self, source_identifier, args):
            pass
    ds.DataSource = DataSource
    husd.datasource = ds
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setitem(sys.modules, "husd", husd)
    monkeypatch.setitem(sys.modules, "husd.datasource", ds)
    spec = importlib.util.spec_from_file_location(
        "assetlib_job", ROOT / "husdplugins" / "datasources" / "assetlib_job.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_data_source_merges_every_category(job, plugin):
    cls = plugin.JobLibraryDataSource
    assert cls.canHandle(f"assetlib:{job}") and not cls.canHandle(f"{job}/x.db")
    src = cls(f"assetlib:{job}", None)
    ids = src.itemIds()
    labels = sorted(src.label(i) for i in ids)
    assert labels == ["chair", "crowd_a", "drone", "hero", "truck"]   # three .db files
    truck = item_uuid("vehicle/truck")
    assert src.filePath(truck) == "hpr:asset/veh_truck/asset.usda"
    assert set(src.tags("")) >= {"hero", "wood", "air"}
    assert src.addTag(truck, "red")                    # written to vehicle.db
    assert "red" in Catalog(library.catalog_path(job, "vehicle")).item(truck).tags
    assert src.label("no-such-id") == "" and src.addItem("x") == ""


def test_plugin_registers(plugin):
    names = []

    class Manager:
        def registerDataSource(self, label, cls):
            names.append((label, cls))
    plugin.registerDataSources(Manager())
    assert names and names[0][1] is plugin.JobLibraryDataSource


# ---------------------------------------------------------------- browser widget
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def browser(app, job):
    from assetlib.browser import AssetBrowser
    QtCore = pytest.importorskip("PySide6.QtCore")
    QtCore.QSettings("proj_launcher", "asset_library").clear()    # default sort and size
    w = AssetBrowser(job)
    yield w
    w.deleteLater()


def test_browser_lists_published_assets(browser):
    assert browser.visible_keys() == ["character/crowd_a", "character/hero", "prop/chair",
                                      "vehicle/drone", "vehicle/truck"]
    browser.published.setChecked(False)
    assert "prop/lamp" in browser.visible_keys()


def test_browser_filters(browser):
    browser.categories.setCurrentRow(3)                 # All, character, prop, vehicle
    assert browser.visible_keys() == ["vehicle/drone", "vehicle/truck"]
    browser.categories.setCurrentRow(0)
    browser.search.setText("hum")
    assert browser.visible_keys() == ["character/crowd_a", "character/hero"]
    browser.search.clear()
    chips = {c.property("tag"): c for c in browser.tag_row.findChildren(QtWidgets.QToolButton)}
    assert "hero" in chips
    chips["hero"].setChecked(True)
    assert browser.visible_keys() == ["character/hero", "vehicle/truck"]


def test_browser_actions_and_drag(browser):
    from assetlib.browser import MIME_TYPE
    got = []
    browser.add_action("Use", lambda assets: got.extend(a.key for a in assets), primary=True)
    browser.select(["vehicle/truck"])
    assert [a.key for a in browser.selected_assets()] == ["vehicle/truck"]
    assert browser.d_name.text() == "truck"
    assert browser.d_depts.topLevelItemCount() == 2
    index = browser.grid.selectionModel().selectedIndexes()[0]
    browser._on_double_click(index)
    assert got == ["vehicle/truck"]
    mime = browser.model.mimeData([index])
    assert mime.text() == "hpr:asset/veh_truck/asset.usda"
    assert json.loads(bytes(mime.data(MIME_TYPE)).decode())[0]["unit"] == "veh_truck"


def test_browser_refresh_keeps_selection(browser, job):
    browser.select(["prop/chair"])
    library.set_asset_info(job, "prop", "chair", add_tags=["oak"])
    browser.refresh()
    assert [a.key for a in browser.selected_assets()] == ["prop/chair"]
    assert "oak" in browser.selected_assets()[0].tags


def test_browser_sort_and_empty_state(browser, job):
    browser.sort.setCurrentIndex(browser.sort.findData("name"))
    assert browser.visible_keys() == ["prop/chair", "character/crowd_a", "vehicle/drone",
                                      "character/hero", "vehicle/truck"]
    browser.sort.setCurrentIndex(browser.sort.findData("category"))
    browser.search.setText("nothing-like-this")
    assert browser.visible_keys() == []
    assert browser.grid_stack.currentWidget() is browser.empty
    assert "No assets match" in browser.empty.text()


def test_browser_tag_chips_show_counts(browser):
    chips = {c.property("tag"): c.text() for c in browser.tag_row.findChildren(QtWidgets.QToolButton)
             if c.property("tag")}
    assert chips["hero"] == "hero  2"


def test_info_dialog_values(app, job):
    from assetlib.browser import AssetInfoDialog
    a = library.asset(job, "vehicle", "truck")
    d = AssetInfoDialog(a, library.tag_vocabulary(job))
    d.new_tags.setText("Big Truck, rusty")
    d.status.setCurrentIndex(d.status.findData("review"))
    values = d.values()
    assert values["tags"] == sorted(set(a.tags) | {"big_truck", "rusty"})
    assert values["status"] == "review"
    library.set_asset_info(job, "vehicle", "truck", **values)
    assert library.asset(job, "vehicle", "truck").status == "review"


def test_manage_browser_adds_category(app, job, monkeypatch):
    from assetlib.browser import AssetBrowser
    w = AssetBrowser(job, manage=True)
    changed = []
    w.libraryChanged.connect(lambda: changed.append(True))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *a, **k: ("Weapon", True))
    w._new_category()
    assert "weapon" in library.categories(job)
    assert library.catalog_path(job, "weapon").is_file()
    assert changed


def test_launcher_library_view_runs_with_pyqt6(job, tmp_path):
    """The launcher (PyQt6) hosts the same browser: run it in its own process."""
    pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    import subprocess
    script = tmp_path / "run.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'python3.11libs')!r})\n"
        "from PyQt6.QtWidgets import QApplication\n"
        "app = QApplication([])\n"
        "from launcher.launcher import Launcher\n"
        "from assetlib import qt\n"
        f"w = Launcher({str(Path(job).parent)!r})\n"
        f"w.project_combo.setCurrentIndex(w.project_combo.findText({Path(job).name!r}))\n"
        "w.show_library_view()\n"
        "b = w.library_view.browser\n"
        "assert qt.BINDING == 'PyQt6'\n"
        "assert 'vehicle/truck' in b.visible_keys(), b.visible_keys()\n"
        "b.select(['character/hero'])\n"
        "w.library_view.go_to_asset(b.selected_assets())\n"
        "assert w.view_tabs.currentIndex() == 0\n"
        "assert w.shot_panel.key_path == ['assets', 'character', 'hero'], w.shot_panel.key_path\n"
        "print('OK')\n")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                         timeout=120, env=env)
    assert "OK" in out.stdout, out.stderr[-2000:]
