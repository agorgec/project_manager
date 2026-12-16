"""
library_panel.py  (runs inside Houdini)

The asset library browser (assetlib/browser.py) as a Houdini Python panel
(python_panels/assetlib_browser.pypanel), with Houdini actions:

  Add to Paint Instances adds the selected assets as prototypes of the
                         selected Paint Instances LOP (Houdini 22's
                         replacement for the Layout LOP), or of a new one
                         wired after the selected LOP
  Reference into stage   an Asset Reference LOP per asset, pointing at
                         hpr:asset/<unit>/asset.usda (always the latest)
  Copy path              the hpr: path, for any file parm
  Update catalogs        rebuilds the category .db files from the publish
                         folder (assetlib.library.sync)

Dragging assets out of the grid carries their hpr: paths as text.

For Paint Instances and the stock Asset Catalog to see every category at
once, ``use_job_library`` makes husdplugins/datasources/assetlib_job.py
(all of the job's .db files) Houdini's shared Asset Catalog and layout
data source (Paint Instances reads both). pythonrc
does this at startup in sessions started from the launcher; set
ASSETLIB_LAYOUT_SOURCE=0 to keep Houdini's default catalog.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import hou
from PySide6 import QtWidgets

from assetlib import library
from assetlib.browser import AssetBrowser, stylesheet
from assetlib.catalog import Catalog, item_uuid

SOURCE_PREFIX = "assetlib:"
ENV_SWITCH = "ASSETLIB_LAYOUT_SOURCE"


# --------------------------------------------------------------------------- #
# Shared layout data source
# --------------------------------------------------------------------------- #

def job_path() -> str | None:
    return os.environ.get("PROJECT_PATH") or None


def source_id(job) -> str:
    return f"{SOURCE_PREFIX}{Path(job).as_posix()}"


def is_job_library_shared(job) -> bool:
    try:
        sources = (hou.ui.sharedLayoutDataSource(), hou.ui.sharedAssetGalleryDataSource(None))
        return all(s is not None and s.sourceIdentifier() == source_id(job) for s in sources)
    except Exception:
        return False


def use_job_library(job=None) -> bool:
    """Make every category .db of the job Houdini's shared Asset Catalog and
    layout source (Paint Instances looks items up in both)."""
    job = job or job_path()
    if not job or not hou.isUIAvailable():
        return False
    source = hou.AssetGalleryDataSource(source_id(job))
    if not source.isValid():
        logging.warning("Asset library data source not available for %s "
                        "(is husdplugins/datasources on HOUDINI_PATH?)", job)
        return False
    hou.ui.setSharedLayoutDataSource(source)
    hou.ui.setSharedAssetGalleryDataSource(source, None)
    logging.debug("Shared asset catalog and layout source: %s", source_id(job))
    return True


def reload_layout_source() -> None:
    try:
        hou.ui.reloadSharedLayoutDataSource()
        hou.ui.reloadSharedAssetGalleryDataSource(None)
    except Exception:
        logging.debug("Could not reload the layout data source", exc_info=True)


def startup() -> None:
    """pythonrc: use the job library for Asset Catalog and layout, unless switched off."""
    if os.environ.get(ENV_SWITCH, "1") == "0":
        return
    import hdefereval
    hdefereval.executeDeferred(use_job_library)


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #

def _ensure_in_catalog(job, assets) -> None:
    """Write assets missing from their category's .db (e.g. never synced)."""
    for category in {a.category for a in assets}:
        ids = {i.uuid for i in Catalog(library.catalog_path(job, category)).items()}
        missing = [a for a in assets if a.category == category and item_uuid(a.key) not in ids]
        if missing:
            library.write_assets(job, category, missing)


def _paint_instances_node(network, editor):
    """The selected Paint Instances LOP, else a new one after the selected LOP."""
    selected = hou.selectedNodes()
    for node in selected:
        if node.type().name().split("::")[0] == "paintinstances":
            return node
    previous = next((n for n in reversed(selected) if n.parent() == network), None)
    node = network.createNode("paintinstances")
    if previous is not None:
        node.setInput(0, previous)
    node.moveToGoodPosition()
    node.setSelected(True, clear_all_selected=True)
    node.setDisplayFlag(True)
    if editor is not None:
        editor.homeToSelection()
    return node


def add_to_paint_instances(job, assets):
    """Add assets as prototypes of a Paint Instances LOP. Returns the node."""
    import layout.assetlayoutinterface as ALI
    published = [a for a in assets if a.published]
    if not published:
        raise RuntimeError("Only published assets can be added.")
    _ensure_in_catalog(job, published)
    if not is_job_library_shared(job) and not use_job_library(job):
        raise RuntimeError("The job's asset library could not be made the Asset Catalog source.")
    reload_layout_source()
    source = hou.ui.sharedAssetGalleryDataSource(None)

    network, editor = _target_network()
    with hou.undos.group("Add assets to Paint Instances"):
        node = _paint_instances_node(network, editor)
        ali = ALI.instance()
        ali.setCurrentNode(node)
        for a in published:
            ali.createAsset(item_uuid(a.key), source)
    # Same as dropping on the prototype list: tell an active paint state
    try:
        import toolutils
        viewer = toolutils.sceneViewer()
        if viewer and viewer.currentState() == "sidefx_lop_paintinstances" \
                and viewer.currentNode() == node:
            viewer.runStateCommand("prototypes_added")
    except Exception:
        logging.debug("No paint state to notify", exc_info=True)
    return node


def _target_network():
    """The LOP network shown in the network editor, else /stage."""
    for tab in hou.ui.paneTabs():
        if isinstance(tab, hou.NetworkEditor) and tab.isCurrentTab():
            pwd = tab.pwd()
            if pwd.childTypeCategory() == hou.lopNodeTypeCategory():
                return pwd, tab
    return hou.node("/stage"), None


def reference_into_stage(assets) -> list:
    """One Asset Reference LOP per asset, chained below the selected LOP."""
    network, editor = _target_network()
    selected = [n for n in hou.selectedNodes() if n.parent() == network]
    previous = selected[-1] if selected else None
    created = []
    with hou.undos.group("Reference assets from the library"):
        for a in assets:
            node = network.createNode("assetreference", f"{a.name}_ref")
            node.parm("filepath").set(a.file_path)
            node.parm("primpath").set(f"/{a.name}")
            if previous is not None:
                node.setInput(0, previous)
                node.moveToGoodPosition()
            previous = node
            created.append(node)
    if created:
        created[-1].setSelected(True, clear_all_selected=True)
        created[-1].setDisplayFlag(True)
        if editor is not None:
            editor.homeToSelection()
    return created


def copy_path(assets) -> None:
    QtWidgets.QApplication.clipboard().setText("\n".join(a.file_path for a in assets))


# --------------------------------------------------------------------------- #
# Panel
# --------------------------------------------------------------------------- #

class LibraryPanel(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(stylesheet())
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        job = job_path()
        self.browser = AssetBrowser(job)
        layout.addWidget(self.browser)

        b = self.browser
        b.add_action("Add to Paint Instances",
                     lambda assets: add_to_paint_instances(b.job, assets), primary=True,
                     tooltip="Prototypes of the selected Paint Instances LOP "
                             "(or a new one after the selected LOP)")
        b.add_action("Reference into stage", reference_into_stage,
                     tooltip="Asset Reference LOP per asset, always the latest version")
        b.add_action("Copy path", copy_path, tooltip="hpr: path of the asset")
        sync = QtWidgets.QPushButton("Update catalogs")
        sync.setToolTip("Rebuild the category .db files from the publish folder")
        sync.clicked.connect(self._sync)
        b.d_buttons.addWidget(sync)
        if not job:
            pick = QtWidgets.QPushButton("Open job...")
            pick.clicked.connect(self._pick_job)
            b.d_buttons.addWidget(pick)

    def _sync(self):
        if not self.browser.job:
            return
        try:
            reports = library.sync(self.browser.job)
        except Exception as e:
            logging.exception("Asset library sync failed")
            QtWidgets.QMessageBox.warning(self, "Asset library", str(e))
            return
        reload_layout_source()
        self.browser.refresh()
        written = sum(r.written for r in reports)
        hou.ui.setStatusMessage(f"Asset library: {written} assets in {len(reports)} catalogs")

    def _pick_job(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Job folder")
        if folder:
            self.browser.set_job(folder)


def create_widget():
    """onCreateInterface of python_panels/assetlib_browser.pypanel."""
    return LibraryPanel()
