"""
browser.py

The asset library browser widget (PySide6), shared by the Houdini panel
(hio/library_panel.py) and, later, the launcher. It shows a job's assets
from assetlib.library and knows nothing about Houdini: hosts add their own
actions with ``add_action``.

    +-------------+--------------------------------------+---------------+
    | Categories  | [search........] [status] [x] publ.  |  thumbnail    |
    |  All     6  | tags: (hero) (ground) (wood) ...     |  name         |
    |  vehicle 2  |  +-----+ +-----+ +-----+             |  category ... |
    |  prop    1  |  |thumb| |thumb| |thumb|             |  tags         |
    |             |  +-----+ +-----+ +-----+             |  departments  |
    |             |   truck   drone   chair              |  [actions]    |
    +-------------+--------------------------------------+---------------+

Example:
    w = AssetBrowser(job_path)
    w.add_action("Reference", lambda assets: ..., primary=True)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from assetlib import library

ASSET_KEY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
MIME_TYPE = "application/x-assetlib-asset"
ICON_SIZE = 128
DETAIL_THUMB = 256
ALL = ""                                   # category filter: every category
STATUS_COLOURS = {"wip": "#8a8a90", "review": "#ffc14d", "approved": "#6fd18a"}

# Added to the launcher theme (ui/theme.qss) for the browser's own parts
EXTRA_QSS = """
QListWidget#library_categories { background-color: #161618; border: none;
    border-right: 1px solid #2c2c30; padding: 8px 0px; }
QListWidget#library_categories::item { padding: 6px 12px; }
QListWidget#library_categories::item:selected { background-color: #26262a;
    color: #ff8a1f; border-left: 2px solid #ff8a1f; }
QFrame#library_details { background-color: #161618; border-left: 1px solid #2c2c30; }
QFrame#library_details QWidget { background-color: transparent; }
QFrame#library_details QPushButton { background-color: #1f1f22; }
QToolButton#tag_chip { background-color: #1f1f22; border: 1px solid #2c2c30;
    border-radius: 2px; padding: 2px 8px; }
QToolButton#tag_chip:hover { background-color: #26262a; }
QToolButton#tag_chip:checked { background-color: #7a4410; border-color: #ff8a1f; color: #ececec; }
QListView#library_grid { background-color: #121214; border: 1px solid #2c2c30; }
"""


def stylesheet() -> str:
    """The launcher theme plus the browser's additions."""
    try:
        from utils.theme import load_stylesheet
        return load_stylesheet() + EXTRA_QSS
    except Exception:
        return EXTRA_QSS


def placeholder_pixmap(size: int, text: str = "no publish") -> QtGui.QPixmap:
    """Grey square for assets without a snapshot."""
    pix = QtGui.QPixmap(size, size)
    pix.fill(QtGui.QColor("#1f1f22"))
    painter = QtGui.QPainter(pix)
    painter.setPen(QtGui.QColor("#55555a"))
    painter.drawText(pix.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return pix


def thumbnail_pixmap(asset: library.Asset, size: int) -> QtGui.QPixmap:
    if asset.thumbnail is not None:
        pix = QtGui.QPixmap(str(asset.thumbnail))
        if not pix.isNull():
            return pix.scaled(size, size, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                              QtCore.Qt.TransformationMode.SmoothTransformation)
    return placeholder_pixmap(size, "no publish" if not asset.published else "no thumbnail")


class AssetModel(QtGui.QStandardItemModel):
    """Grid items that drag as the asset's file path (text) plus its key."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.assets: dict[str, library.Asset] = {}

    def mimeTypes(self):
        return ["text/plain", MIME_TYPE]

    def mimeData(self, indexes):
        keys = []
        for index in indexes:
            key = index.data(ASSET_KEY_ROLE)
            if key and key not in keys:
                keys.append(key)
        data = QtCore.QMimeData()
        assets = [self.assets[k] for k in keys if k in self.assets]
        data.setText("\n".join(a.file_path for a in assets))
        payload = [{"key": a.key, "unit": a.unit, "file": a.file_path} for a in assets]
        data.setData(MIME_TYPE, QtCore.QByteArray(json.dumps(payload).encode("utf-8")))
        return data


class AssetBrowser(QtWidgets.QWidget):
    """Browse, search and tag a job's published assets."""

    assetActivated = QtCore.Signal(object)          # library.Asset (double click)
    selectionChanged = QtCore.Signal(list)          # [library.Asset]

    def __init__(self, job_path: str | Path | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("asset_browser")
        self._job: Path | None = Path(job_path) if job_path else None
        self._assets: list[library.Asset] = []
        self._category = ALL
        self._tags: set[str] = set()
        self._actions: list[tuple[str, Callable, bool]] = []
        self._pixmaps: dict[str, QtGui.QPixmap] = {}
        self._build()
        if self._job:
            self.refresh()

    # ----------------------------------------------------------------- UI
    def _build(self):
        split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, self)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)

        # categories
        self.categories = QtWidgets.QListWidget()
        self.categories.setObjectName("library_categories")
        self.categories.currentItemChanged.connect(self._on_category)
        split.addWidget(self.categories)

        # centre: filters, tag chips, grid
        centre = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(centre)
        col.setContentsMargins(8, 8, 8, 8)
        col.setSpacing(8)
        bar = QtWidgets.QHBoxLayout()
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("search_lnEdit")
        self.search.setPlaceholderText("Search name, tags, description")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        self.status = QtWidgets.QComboBox()
        self.status.addItem("Any status", "")
        for s in library.STATUSES:
            self.status.addItem(s.capitalize(), s)
        self.status.currentIndexChanged.connect(self._apply_filter)
        self.published = QtWidgets.QCheckBox("Published only")
        self.published.setChecked(True)
        self.published.toggled.connect(lambda *_: (self._fill_categories(), self._apply_filter()))
        self.rescan = QtWidgets.QPushButton("Rescan")
        self.rescan.setToolTip("Read the publish folder again")
        self.rescan.clicked.connect(self.refresh)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status)
        bar.addWidget(self.published)
        bar.addWidget(self.rescan)
        col.addLayout(bar)

        self.tag_row = QtWidgets.QWidget()
        self.tag_layout = QtWidgets.QHBoxLayout(self.tag_row)
        self.tag_layout.setContentsMargins(0, 0, 0, 0)
        self.tag_layout.setSpacing(4)
        tag_scroll = QtWidgets.QScrollArea()
        tag_scroll.setWidget(self.tag_row)
        tag_scroll.setWidgetResizable(True)
        tag_scroll.setFixedHeight(36)
        tag_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        tag_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tag_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        col.addWidget(tag_scroll)

        self.model = AssetModel(self)
        self.proxy_keys: list[str] = []
        self.grid = QtWidgets.QListView()
        self.grid.setObjectName("library_grid")
        self.grid.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.grid.setMovement(QtWidgets.QListView.Movement.Static)
        self.grid.setIconSize(QtCore.QSize(ICON_SIZE, ICON_SIZE))
        self.grid.setGridSize(QtCore.QSize(ICON_SIZE + 24, ICON_SIZE + 40))
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setDragEnabled(True)
        self.grid.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DragOnly)
        self.grid.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.setModel(self.model)
        self.grid.doubleClicked.connect(self._on_double_click)
        self.grid.selectionModel().selectionChanged.connect(self._on_selection)
        col.addWidget(self.grid, 1)
        self.count = QtWidgets.QLabel()
        self.count.setObjectName("bar_label")
        col.addWidget(self.count)
        split.addWidget(centre)

        # details
        self.details = QtWidgets.QFrame()
        self.details.setObjectName("library_details")
        d = QtWidgets.QVBoxLayout(self.details)
        d.setContentsMargins(12, 12, 12, 12)
        d.setSpacing(8)
        self.d_thumb = QtWidgets.QLabel()
        self.d_thumb.setFixedSize(DETAIL_THUMB, DETAIL_THUMB)
        self.d_thumb.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.d_name = QtWidgets.QLabel()
        self.d_name.setObjectName("shot_title")
        self.d_sub = QtWidgets.QLabel()
        self.d_sub.setObjectName("page_subtitle")
        self.d_status = QtWidgets.QLabel()
        self.d_desc = QtWidgets.QLabel()
        self.d_desc.setWordWrap(True)
        self.d_tags = QtWidgets.QLabel()
        self.d_tags.setWordWrap(True)
        self.d_depts = QtWidgets.QTreeWidget()
        self.d_depts.setHeaderLabels(["Department", "Version", "Published"])
        self.d_depts.setRootIsDecorated(False)
        self.d_depts.setObjectName("publish_table")
        self.d_depts.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.d_buttons = QtWidgets.QVBoxLayout()
        for w in (self.d_thumb, self.d_name, self.d_sub, self.d_status, self.d_desc, self.d_tags):
            d.addWidget(w)
        d.addWidget(self.d_depts, 1)
        d.addLayout(self.d_buttons)
        split.addWidget(self.details)

        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        self.details.setMinimumWidth(DETAIL_THUMB + 24)
        split.setSizes([170, 640, DETAIL_THUMB + 40])
        self._show_details([])

    # ----------------------------------------------------------------- API
    @property
    def job(self) -> Path | None:
        return self._job

    def set_job(self, job_path) -> None:
        self._job = Path(job_path) if job_path else None
        self.refresh()

    def add_action(self, label: str, callback: Callable[[list], None], primary: bool = False,
                   tooltip: str = "") -> QtWidgets.QPushButton:
        """A button in the details panel and an entry in the right-click menu.
        `callback` gets the selected assets. The first primary action also
        runs on double click."""
        self._actions.append((label, callback, primary))
        button = QtWidgets.QPushButton(label)
        button.setToolTip(tooltip)
        if primary:
            button.setObjectName("new_btn")
        button.clicked.connect(lambda: self._run(callback))
        self.d_buttons.addWidget(button)
        return button

    def selected_assets(self) -> list[library.Asset]:
        keys = [i.data(ASSET_KEY_ROLE) for i in self.grid.selectionModel().selectedIndexes()]
        return [self.model.assets[k] for k in keys if k in self.model.assets]

    def assets(self) -> list[library.Asset]:
        return list(self._assets)

    def refresh(self) -> None:
        """Read the job's assets again and keep the current filters."""
        selected = [a.key for a in self.selected_assets()]
        try:
            self._assets = library.scan(self._job) if self._job else []
        except Exception:
            logging.exception("Asset library: cannot read %s", self._job)
            self._assets = []
        self._pixmaps.clear()
        self._fill_categories()
        self._fill_tags()
        self._apply_filter()
        self.select(selected)

    def select(self, keys: list[str]) -> None:
        sel = self.grid.selectionModel()
        sel.clearSelection()
        for row in range(self.model.rowCount()):
            index = self.model.index(row, 0)
            if index.data(ASSET_KEY_ROLE) in keys:
                sel.select(index, QtCore.QItemSelectionModel.SelectionFlag.Select)

    def visible_keys(self) -> list[str]:
        return [self.model.index(r, 0).data(ASSET_KEY_ROLE) for r in range(self.model.rowCount())]

    # ----------------------------------------------------------------- filling
    def _fill_categories(self):
        self.categories.blockSignals(True)
        self.categories.clear()
        counted = [a for a in self._assets if a.published or not self.published.isChecked()]
        counts: dict[str, int] = {}
        for a in counted:
            counts[a.category] = counts.get(a.category, 0) + 1
        cats = library.categories(self._job) if self._job else []
        entries = [(ALL, "All", len(counted))] + [(c, c, counts.get(c, 0)) for c in cats]
        current_row = 0
        for row, (key, label, n) in enumerate(entries):
            item = QtWidgets.QListWidgetItem(f"{label}   {n}")
            item.setData(ASSET_KEY_ROLE, key)
            self.categories.addItem(item)
            if key == self._category:
                current_row = row
        self.categories.setCurrentRow(current_row)
        self._category = entries[current_row][0]
        self.categories.blockSignals(False)

    def _fill_tags(self):
        while self.tag_layout.count():
            w = self.tag_layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        known = sorted({t for a in self._assets for t in a.tags})
        self._tags &= set(known)
        label = QtWidgets.QLabel("TAGS")
        label.setObjectName("bar_label")
        self.tag_layout.addWidget(label)
        for tag in known:
            chip = QtWidgets.QToolButton()
            chip.setText(tag)
            chip.setCheckable(True)
            chip.setChecked(tag in self._tags)
            chip.setObjectName("tag_chip")
            chip.toggled.connect(lambda on, t=tag: self._toggle_tag(t, on))
            self.tag_layout.addWidget(chip)
        self.tag_layout.addStretch(1)

    def _filtered(self) -> list[library.Asset]:
        return library.search(self._assets, self.search.text(), tags=sorted(self._tags),
                              category=self._category or None,
                              status=self.status.currentData() or None,
                              published_only=self.published.isChecked())

    def _apply_filter(self, *_):
        selected = [a.key for a in self.selected_assets()]
        self.model.clear()
        self.model.assets = {a.key: a for a in self._assets}
        shown = self._filtered()
        for a in shown:
            pix = self._pixmaps.get(a.key)
            if pix is None:
                pix = self._pixmaps[a.key] = thumbnail_pixmap(a, ICON_SIZE)
            item = QtGui.QStandardItem(QtGui.QIcon(pix), a.name)
            item.setData(a.key, ASSET_KEY_ROLE)
            item.setEditable(False)
            item.setToolTip(f"{a.key}\n{', '.join(a.tags)}\n{a.versions_label() or 'not published'}")
            item.setDragEnabled(True)
            self.model.appendRow(item)
        self.count.setText(f"{len(shown)} of {len(self._assets)} assets"
                           + (f"  ·  {self._job}" if self._job else ""))
        self.select(selected)
        self._on_selection()

    # ----------------------------------------------------------------- events
    def _on_category(self, current, _previous):
        self._category = current.data(ASSET_KEY_ROLE) if current else ALL
        self._apply_filter()

    def _toggle_tag(self, tag: str, on: bool):
        (self._tags.add if on else self._tags.discard)(tag)
        self._apply_filter()

    def _on_selection(self, *_):
        assets = self.selected_assets()
        self._show_details(assets)
        self.selectionChanged.emit(assets)

    def _on_double_click(self, index):
        asset = self.model.assets.get(index.data(ASSET_KEY_ROLE))
        if asset is None:
            return
        self.assetActivated.emit(asset)
        primary = next((cb for _l, cb, p in self._actions if p), None)
        if primary is not None:
            self._run(primary, [asset])

    def _run(self, callback, assets=None):
        assets = self.selected_assets() if assets is None else assets
        if not assets:
            return
        try:
            callback(assets)
        except Exception as e:
            logging.exception("Asset library action failed")
            QtWidgets.QMessageBox.warning(self, "Asset library", str(e))

    def _context_menu(self, pos):
        if not self.selected_assets() or not self._actions:
            return
        menu = QtWidgets.QMenu(self)
        for label, callback, _p in self._actions:
            menu.addAction(label, lambda cb=callback: self._run(cb))
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _show_details(self, assets: list):
        enabled = bool(assets)
        for i in range(self.d_buttons.count()):
            w = self.d_buttons.itemAt(i).widget()
            if w is not None:
                w.setEnabled(enabled)
        self.d_depts.clear()
        if not assets:
            self.d_thumb.setPixmap(placeholder_pixmap(DETAIL_THUMB, "select an asset"))
            for w in (self.d_name, self.d_sub, self.d_status, self.d_desc, self.d_tags):
                w.clear()
            return
        a = assets[0]
        if len(assets) > 1:
            self.d_name.setText(f"{len(assets)} assets")
        else:
            self.d_name.setText(a.name)
        self.d_thumb.setPixmap(thumbnail_pixmap(a, DETAIL_THUMB))
        self.d_sub.setText(f"{a.category}  ·  {a.unit}")
        colour = STATUS_COLOURS.get(a.status, "#8a8a90")
        self.d_status.setText(f"<span style='color:{colour}'>● {a.status.upper()}</span>")
        self.d_desc.setText(a.description or "<i>No description</i>")
        self.d_tags.setText("Tags: " + (", ".join(a.tags) or "none"))
        for layer, rec in a.departments.items():
            when = rec.when.strftime("%d %b %Y") if rec.when else rec.time
            row = QtWidgets.QTreeWidgetItem(self.d_depts, [Path(layer).stem, rec.label, when])
            tip = f"{rec.user}, {when}\n{rec.comment or 'no comment'}"
            for c in range(3):
                row.setToolTip(c, tip)
        for c in range(3):
            self.d_depts.resizeColumnToContents(c)
