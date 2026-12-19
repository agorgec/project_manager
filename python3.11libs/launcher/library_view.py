"""
library_view.py

The launcher's LIBRARY view: the job's asset library (assetlib.browser, the
same widget as Houdini's Asset Library panel) with launcher actions:

- Open in usdview: the asset's unit layer (latest of every department)
- Go to asset: back to PROJECTS with the asset selected in the ASSETS tab
- Open folder: the asset's publish folder
- Copy path: the hpr: path

Categories can be added (an asset type with its own catalog .db) and tags
renamed or deleted job-wide; an asset's tags, description and status are
edited with "Edit details". The view is built on first use and follows the
launcher's project.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6 import QtWidgets

from assetlib.browser import EXTRA_QSS, AssetBrowser


class LibraryView(QtWidgets.QWidget):
    def __init__(self, launcher, parent=None):
        super().__init__(parent)
        self.launcher = launcher
        self.setStyleSheet(EXTRA_QSS)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.browser = AssetBrowser(None, manage=True)
        layout.addWidget(self.browser)

        b = self.browser
        b.add_action("Open in usdview", self.open_in_usdview, primary=True,
                     tooltip="The asset's unit layer, with the latest of every department")
        b.add_action("Go to asset", self.go_to_asset,
                     tooltip="Show the asset's tasks in the ASSETS tab")
        b.add_action("Open folder", self.open_folder, tooltip="The asset's publish folder")
        b.add_action("Copy path", self.copy_path, tooltip="hpr: path of the asset")
        b.libraryChanged.connect(self._library_changed)

    # ------------------------------------------------------------------ job
    def job_path(self) -> Path | None:
        pc = self.launcher.proj_control
        return Path(pc.job_path) if getattr(pc, "job", None) and pc.job_path else None

    def sync_job(self) -> None:
        """Show the launcher's current project (rescan if it is the same one)."""
        self.browser.set_job(self.job_path())

    # -------------------------------------------------------------- actions
    def open_in_usdview(self, assets) -> None:
        job = self.browser.job
        for a in assets:
            layer = a.unit_layer(job)
            if not a.has_unit_layer(job):
                QtWidgets.QMessageBox.warning(
                    self, "Open in usdview",
                    f"{a.name} has no unit layer yet:\n{layer}\n\nPublish it from Component Output first.")
                continue
            # by its hpr: path: the unit layer's ./<dept>.usda sublayers
            # resolve against it (to each department's latest version)
            self.launcher.services.open_in_usdview(a.file_path)

    def go_to_asset(self, assets) -> None:
        a = assets[0]
        self.launcher.show_projects_view()
        if not self.launcher.select_tree_path(["assets", a.category, a.name]):
            logging.warning("Asset %s not found in the project tree", a.key)

    def open_folder(self, assets) -> None:
        for a in assets[:4]:
            self.launcher.services.open_in_file_manager(a.unit_layer(self.browser.job).parent)

    @staticmethod
    def copy_path(assets) -> None:
        QtWidgets.QApplication.clipboard().setText("\n".join(a.file_path for a in assets))

    def _library_changed(self) -> None:
        """A category was added: the project tree and asset types follow."""
        try:
            self.launcher.services.refresh_settings()
            self.launcher.tree_setter.reload()
        except Exception:
            logging.debug("Could not refresh the project after a library change", exc_info=True)
