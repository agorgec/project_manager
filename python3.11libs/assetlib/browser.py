"""
browser.py

The asset library browser widget, shared by the Houdini panel
(hio/library_panel.py, PySide6) and the launcher's LIBRARY view
(launcher/library_view.py, PyQt6); assetlib.qt picks the binding. It shows
a job's assets from assetlib.library and knows nothing about Houdini or the
launcher: hosts add their own actions with ``add_action``.

    +--------------+---------------------------------------+---------------+
    | CATEGORIES + | [search......] status  sort  [-o-] ↻  | thumbnail     |
    |  All       6 | TAGS (hero 2) (ground 1) ...    clear | vehicle › ... |
    |  vehicle   2 | +-------+ +-------+ +-------+         | truck         |
    |  prop      1 | | thumb | | thumb | | thumb |         | [unit] [WIP]  |
    |              | | truck | | drone | | chair |         | TAGS          |
    |              | +-------+ +-------+ +-------+         | DEPARTMENTS   |
    | [Sync]       | 3 of 6 assets                         | [actions]     |
    +--------------+---------------------------------------+---------------+

With ``manage=True`` (the launcher) categories can be added and tags
renamed or deleted job-wide. Any host can edit an asset's tags,
description and status ("Edit details").

Example:
    w = AssetBrowser(job_path)
    w.add_action("Reference", lambda assets: ..., primary=True)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable

from assetlib import library
from assetlib.qt import QtCore, QtGui, QtWidgets, Signal

Qt = QtCore.Qt
ASSET_KEY_ROLE = Qt.ItemDataRole.UserRole + 1
COUNT_ROLE = Qt.ItemDataRole.UserRole + 2
MIME_TYPE = "application/x-assetlib-asset"
ALL = ""                                   # category filter: every category
TILE_MIN, TILE_MAX, TILE_DEFAULT = 112, 288, 168
THUMB_ASPECT = 1.0                         # thumbnail height / width: square, like the
                                           # 512x512 Component Output renders
CARD_TEXT = 54                             # name and sub line under the thumbnail
CARD_MARGIN = 5
SORTS = (("category", "Category"), ("name", "Name"), ("newest", "Newest publish"),
         ("status", "Status"))

ACCENT = "#ff8a1f"
TEXT = "#ececec"
MUTED = "#8a8a90"
FAINT = "#55555a"
BORDER = "#2c2c30"
CARD = "#1a1a1d"
CARD_HOVER = "#202024"
THUMB_BG = "#131315"
STATUS_LABELS = {"wip": "WIP", "review": "Review", "approved": "Approved"}
STATUS_COLOURS = {"wip": "#8a8a90", "review": "#ffc14d", "approved": "#6fd18a"}
MONO = ["Space Mono", "JetBrains Mono", "DejaVu Sans Mono", "monospace"]

# Added to the launcher theme (ui/theme.qss) for the browser's own parts
EXTRA_QSS = """
QWidget#asset_browser { background-color: transparent; }
QFrame#library_card { background-color: #161618; border: 1px solid #2c2c30; border-radius: 2px; }
QWidget#library_body, QWidget#library_actions, QWidget#library_tags, QWidget#library_chips {
    background-color: transparent; }
QListWidget#library_categories { background-color: #161618; border: none; padding: 0px; }
QListView#library_grid { background-color: #161618; border: none; }
QScrollArea#library_details_scroll { background-color: transparent; border: none; }
QToolButton#tag_chip { background-color: #1c1c1f; color: #d6d6da; border: 1px solid #34343a;
    border-radius: 2px; padding: 3px 9px; font-size: 12px; }
QToolButton#tag_chip:hover { border-color: #55555a; color: #ececec; }
QToolButton#tag_chip:checked { background-color: #2a1d12; border-color: #ff8a1f; color: #ff9d40; }
QToolButton#tag_clear, QToolButton#library_add { background: transparent; border: none;
    color: #8a8a90; padding: 2px 6px;
    font-family: "Space Mono", "JetBrains Mono", "DejaVu Sans Mono", monospace; font-size: 11px; }
QToolButton#tag_clear:hover, QToolButton#library_add:hover { color: #ff8a1f; }
QToolButton#library_add { font-size: 15px; font-weight: 700; }
QLabel#library_title { font-size: 18px; font-weight: 700; }
QLabel#library_path { color: #a8a8ae; font-size: 12px;
    font-family: "Space Mono", "JetBrains Mono", "DejaVu Sans Mono", monospace; }
QLabel#library_empty { color: #8a8a90; }
QLabel[role="status"] { border-radius: 2px; padding: 1px 8px; font-size: 11px; font-weight: 700; }
QSlider#library_zoom::groove:horizontal { height: 2px; background: #2c2c30; }
QSlider#library_zoom::handle:horizontal { background: #8a8a90; width: 10px; margin: -5px 0px;
    border-radius: 5px; }
QSlider#library_zoom::handle:horizontal:hover { background: #ff8a1f; }
"""


def stylesheet() -> str:
    """The launcher theme plus the browser's additions."""
    try:
        from utils.theme import load_stylesheet
        return load_stylesheet() + EXTRA_QSS
    except Exception:
        return EXTRA_QSS


def mono(size_px: int = 11, bold: bool = False) -> QtGui.QFont:
    font = QtGui.QFont()
    font.setFamilies(MONO)
    font.setPixelSize(size_px)
    font.setBold(bold)
    return font


def initials(name: str) -> str:
    parts = [p for p in name.replace("-", "_").split("_") if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def placeholder_pixmap(width: int, height: int, asset: library.Asset | None = None,
                       text: str = "") -> QtGui.QPixmap:
    """Dark tile with the asset's initials (or `text`) for assets without a snapshot."""
    pix = QtGui.QPixmap(max(1, width), max(1, height))
    pix.fill(QtGui.QColor(THUMB_BG))
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    rect = QtCore.QRect(0, 0, width, height)
    if asset is not None:
        font = QtGui.QFont()
        font.setPixelSize(max(14, height // 4))
        font.setBold(True)
        p.setFont(font)
        p.setPen(QtGui.QColor("#2e2e33"))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, initials(asset.name))
        text = text or ("NO PUBLISH" if not asset.published else "NO THUMBNAIL")
        p.setFont(mono(max(8, min(11, height // 14))))
        p.setPen(QtGui.QColor(FAINT))
        p.drawText(rect.adjusted(0, 0, 0, -max(6, height // 12)),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, text)
    else:
        p.setFont(mono(11))
        p.setPen(QtGui.QColor(FAINT))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return pix


def fit_pixmap(path: Path | None, width: int, height: int) -> QtGui.QPixmap | None:
    """The whole image at `path`, scaled to fit width x height and centred
    on the thumbnail background (never cropped)."""
    if path is None:
        return None
    pix = QtGui.QPixmap(str(path))
    if pix.isNull():
        return None
    scaled = pix.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
    out = QtGui.QPixmap(max(1, width), max(1, height))
    out.fill(QtGui.QColor(THUMB_BG))
    p = QtGui.QPainter(out)
    p.drawPixmap((width - scaled.width()) // 2, (height - scaled.height()) // 2, scaled)
    p.end()
    return out


def thumbnail_pixmap(asset: library.Asset, width: int, height: int | None = None) -> QtGui.QPixmap:
    height = width if height is None else height
    return fit_pixmap(asset.thumbnail, width, height) or placeholder_pixmap(width, height, asset)


def ago(iso_time: str) -> str:
    """'3d ago' style age of an ISO time ("" if unknown)."""
    from datetime import datetime
    try:
        when = datetime.fromisoformat(iso_time)
    except (TypeError, ValueError):
        return ""
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    seconds = max(0, int((now - when).total_seconds()))
    for unit, size in (("y", 31536000), ("mo", 2592000), ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return "just now"


# --------------------------------------------------------------------------- #
# Small widgets
# --------------------------------------------------------------------------- #

class FlowLayout(QtWidgets.QLayout):
    """Lays widgets out left to right and wraps them onto new lines."""

    def __init__(self, parent=None, spacing: int = 4):
        super().__init__(parent)
        self._items: list = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QtCore.QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, move=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QtCore.QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def clear(self):
        while self._items:
            item = self._items.pop()
            if item.widget() is not None:
                item.widget().deleteLater()

    def _place(self, rect, move: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._spacing, 0
            if move:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


def section(text: str) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setProperty("role", "section")
    return label


def chip(text: str, tone: str | None = None, tip: str = "") -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setProperty("role", "chip")
    if tone:
        label.setProperty("tone", tone)
    label.setToolTip(tip)
    return label


def status_chip(status: str) -> QtWidgets.QLabel:
    colour = STATUS_COLOURS.get(status, MUTED)
    label = QtWidgets.QLabel(status.upper())
    label.setProperty("role", "status")
    label.setStyleSheet(f"color: {colour}; border: 1px solid {colour};")
    return label


def button(text: str, variant: str = "ghost", tip: str = "") -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setProperty("variant", variant)
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class ThumbLabel(QtWidgets.QLabel):
    """A thumbnail that fills the panel's width at a fixed aspect."""

    def __init__(self, aspect: float = THUMB_ASPECT, parent=None):
        super().__init__(parent)
        self._aspect = aspect
        self._asset: library.Asset | None = None
        self._text = ""
        self.setMinimumWidth(160)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)

    def set_asset(self, asset: library.Asset | None, text: str = "") -> None:
        self._asset, self._text = asset, text
        self._render()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return int(width * self._aspect)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = self.heightForWidth(self.width())
        if self.height() != height:
            self.setFixedHeight(height)
        self._render()

    def _render(self):
        w = max(1, self.width())
        h = self.heightForWidth(w)
        if self._asset is None:
            self.setPixmap(placeholder_pixmap(w, h, None, self._text))
        else:
            self.setPixmap(thumbnail_pixmap(self._asset, w, h))


# --------------------------------------------------------------------------- #
# Model and delegates
# --------------------------------------------------------------------------- #

class AssetModel(QtGui.QStandardItemModel):
    """
    Grid items drag as the asset's hpr: path (text), its key (MIME_TYPE) and,
    when the job is known, its unit layer folder as a file URL. The URL is
    what Houdini hands to scripts/externaldragdrop.py on a drop into a
    viewport or network editor (also from the launcher, another process),
    which makes an Asset Reference LOP (hio/library_drop.py).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.assets: dict[str, library.Asset] = {}
        self.job: str | None = None

    def mimeTypes(self):
        return ["text/plain", "text/uri-list", MIME_TYPE]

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
        if self.job:
            data.setUrls([QtCore.QUrl.fromLocalFile(str(a.unit_layer(self.job)))
                          for a in assets if a.published])
            data.setText("\n".join(a.file_path for a in assets))   # setUrls replaced it
        return data


class AssetCardDelegate(QtWidgets.QStyledItemDelegate):
    """Draws an asset as a card: thumbnail, version and status, name, category."""

    def __init__(self, browser: "AssetBrowser"):
        super().__init__(browser)
        self.browser = browser
        self._cache: dict[tuple, QtGui.QPixmap] = {}

    def clear_cache(self):
        self._cache.clear()

    def card_size(self) -> QtCore.QSize:
        w = self.browser.tile_width()
        return QtCore.QSize(w + 2 * CARD_MARGIN, int(w * THUMB_ASPECT) + CARD_TEXT + 2 * CARD_MARGIN)

    def sizeHint(self, option, index):
        return self.card_size()

    def _thumb(self, asset, w, h):
        key = (asset.key, w, h)
        if key not in self._cache:
            self._cache[key] = thumbnail_pixmap(asset, w, h)
        return self._cache[key]

    def paint(self, p, option, index):
        asset = self.browser.model.assets.get(index.data(ASSET_KEY_ROLE))
        if asset is None:
            return
        state = option.state
        selected = bool(state & QtWidgets.QStyle.StateFlag.State_Selected)
        hover = bool(state & QtWidgets.QStyle.StateFlag.State_MouseOver)
        r = QtCore.QRectF(option.rect).adjusted(CARD_MARGIN, CARD_MARGIN, -CARD_MARGIN, -CARD_MARGIN)
        tw = int(r.width())
        th = int(tw * THUMB_ASPECT)

        p.save()
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        card = QtGui.QPainterPath()
        card.addRoundedRect(r, 3, 3)
        p.fillPath(card, QtGui.QColor(CARD_HOVER if (hover or selected) else CARD))

        # thumbnail (faded when nothing is published)
        p.save()
        p.setClipPath(card)
        if not asset.published:
            p.setOpacity(0.55)
        p.drawPixmap(QtCore.QPointF(r.left(), r.top()), self._thumb(asset, tw, th))
        p.restore()
        p.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
        p.drawLine(QtCore.QPointF(r.left(), r.top() + th), QtCore.QPointF(r.right(), r.top() + th))

        # badges on the thumbnail: status (left), latest version (right)
        badge_font = QtGui.QFont(option.font)
        badge_font.setPixelSize(11)
        badge_font.setBold(True)
        p.setFont(badge_font)
        fm = QtGui.QFontMetrics(badge_font)
        colour = QtGui.QColor(STATUS_COLOURS.get(asset.status, MUTED))
        text = asset.status.upper()
        bw = fm.horizontalAdvance(text) + 18
        badge = QtCore.QRectF(r.left() + 6, r.top() + 6, bw, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(15, 15, 16, 210))
        p.drawRoundedRect(badge, 2, 2)
        p.setBrush(colour)
        p.drawEllipse(QtCore.QPointF(badge.left() + 8, badge.center().y()), 3, 3)
        p.setPen(colour)
        p.drawText(badge.adjusted(14, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
        latest = asset.latest
        if latest is not None:
            text = latest.label
            p.setFont(mono(11, bold=True))
            bw = QtGui.QFontMetrics(mono(11, bold=True)).horizontalAdvance(text) + 12
            badge = QtCore.QRectF(r.right() - 6 - bw, r.top() + 6, bw, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(15, 15, 16, 210))
            p.drawRoundedRect(badge, 2, 2)
            p.setPen(QtGui.QColor(TEXT))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

        # name, then category and departments with the age on the right
        text_rect = QtCore.QRectF(r.left() + 10, r.top() + th + 7, r.width() - 20, CARD_TEXT - 13)
        name_font = QtGui.QFont(option.font)
        name_font.setPixelSize(14)
        name_font.setBold(True)
        p.setFont(name_font)
        p.setPen(QtGui.QColor(TEXT if asset.published else MUTED))
        name = QtGui.QFontMetrics(name_font).elidedText(asset.name, Qt.TextElideMode.ElideRight,
                                                        int(text_rect.width()))
        p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, name)
        sub_font = QtGui.QFont(option.font)
        sub_font.setPixelSize(12)
        p.setFont(sub_font)
        fm = QtGui.QFontMetrics(sub_font)
        bottom = Qt.AlignmentFlag.AlignBottom
        if asset.published:
            n = len(asset.departments)
            sub = f"{asset.category} · {n} dept{'s' if n != 1 else ''}"
            age = ago(asset.published_at)
        else:
            sub, age = f"{asset.category} · not published", ""
        age_w = fm.horizontalAdvance(age) + 8 if age else 0
        if age and age_w < text_rect.width() / 2:
            p.setPen(QtGui.QColor(FAINT if not selected else MUTED))
            p.drawText(text_rect, Qt.AlignmentFlag.AlignRight | bottom, age)
        else:
            age_w = 0
        p.setPen(QtGui.QColor(MUTED))
        sub = fm.elidedText(sub, Qt.TextElideMode.ElideRight, int(text_rect.width() - age_w))
        p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | bottom, sub)

        # outline
        p.setBrush(Qt.BrushStyle.NoBrush)
        if selected:
            p.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 2))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 3, 3)
        else:
            p.setPen(QtGui.QPen(QtGui.QColor("#3a3a40" if hover else BORDER), 1))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
        p.restore()


class CategoryDelegate(QtWidgets.QStyledItemDelegate):
    """Category rows: name on the left, asset count on the right."""

    def sizeHint(self, option, index):
        return QtCore.QSize(120, 32)

    def paint(self, p, option, index):
        selected = bool(option.state & QtWidgets.QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QtWidgets.QStyle.StateFlag.State_MouseOver)
        r = option.rect
        p.save()
        if selected or hover:
            p.fillRect(r, QtGui.QColor("#232327" if selected else "#1c1c1f"))
        if selected:
            p.fillRect(QtCore.QRect(r.left(), r.top(), 2, r.height()), QtGui.QColor(ACCENT))
        font = QtGui.QFont(option.font)
        font.setPixelSize(14)
        p.setFont(font)
        p.setPen(QtGui.QColor(ACCENT if selected else TEXT))
        p.drawText(r.adjusted(14, 0, -40, 0), Qt.AlignmentFlag.AlignVCenter,
                   str(index.data(Qt.ItemDataRole.DisplayRole)))
        p.setFont(mono(12))
        p.setPen(QtGui.QColor(MUTED))
        p.drawText(r.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   str(index.data(COUNT_ROLE)))
        p.restore()


# --------------------------------------------------------------------------- #
# Edit dialog
# --------------------------------------------------------------------------- #

class AssetInfoDialog(QtWidgets.QDialog):
    """Tags, description and status of one asset."""

    def __init__(self, asset: library.Asset, vocabulary: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit {asset.name}")
        self.setMinimumWidth(440)
        form = QtWidgets.QVBoxLayout(self)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(6)
        title = QtWidgets.QLabel(asset.name)
        title.setObjectName("dialog_title")
        form.addWidget(title)
        form.addWidget(QtWidgets.QLabel(f"{asset.category}  ·  {asset.unit}"))

        form.addWidget(section("STATUS"))
        self.status = QtWidgets.QComboBox()
        for s in library.STATUSES:
            self.status.addItem(STATUS_LABELS.get(s, s.capitalize()), s)
        self.status.setCurrentIndex(max(0, self.status.findData(asset.status)))
        form.addWidget(self.status)

        form.addWidget(section("DESCRIPTION"))
        self.description = QtWidgets.QPlainTextEdit(asset.description)
        self.description.setPlaceholderText("What it is, what it's for")
        self.description.setFixedHeight(72)
        form.addWidget(self.description)

        form.addWidget(section("TAGS"))
        hint = QtWidgets.QLabel("Click to toggle. Tags are lowercase; spaces become _.")
        hint.setProperty("role", "muted")
        form.addWidget(hint)
        chips = QtWidgets.QWidget()
        self._flow = FlowLayout(chips)
        chips.setObjectName("library_chips")
        self._chips: dict[str, QtWidgets.QToolButton] = {}
        for tag in sorted(set(vocabulary) | set(asset.tags)):
            self._add_chip(tag, tag in asset.tags)
        form.addWidget(chips)
        self.new_tags = QtWidgets.QLineEdit()
        self.new_tags.setPlaceholderText("New tags, separated by commas (Enter to add)")
        self.new_tags.returnPressed.connect(self._add_typed)
        form.addWidget(self.new_tags)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addSpacing(8)
        form.addWidget(buttons)

    def _add_chip(self, tag: str, on: bool):
        if tag in self._chips:
            self._chips[tag].setChecked(True)
            return
        b = QtWidgets.QToolButton()
        b.setObjectName("tag_chip")
        b.setText(tag)
        b.setCheckable(True)
        b.setChecked(on)
        self._flow.addWidget(b)
        self._chips[tag] = b

    def _typed(self) -> list[str]:
        return library.normalize_tags(self.new_tags.text().replace(";", ",").split(","))

    def _add_typed(self):
        for tag in self._typed():
            self._add_chip(tag, True)
        self.new_tags.clear()

    def tags(self) -> list[str]:
        on = {t for t, b in self._chips.items() if b.isChecked()}
        return sorted(on | set(self._typed()))

    def values(self) -> dict:
        return {"tags": self.tags(), "description": self.description.toPlainText(),
                "status": self.status.currentData()}


# --------------------------------------------------------------------------- #
# Browser
# --------------------------------------------------------------------------- #

class AssetBrowser(QtWidgets.QWidget):
    """Browse, search and tag a job's published assets."""

    assetActivated = Signal(object)          # library.Asset (double click)
    selectionChanged = Signal(list)          # [library.Asset]
    libraryChanged = Signal()                # categories, tags or asset info edited

    def __init__(self, job_path: str | Path | None = None, parent=None, manage: bool = False,
                 editable: bool = True):
        super().__init__(parent)
        self.setObjectName("asset_browser")
        self.manage = manage
        self.editable = editable
        self._job: Path | None = Path(job_path) if job_path else None
        self._assets: list[library.Asset] = []
        self._category = ALL
        self._tags: set[str] = set()
        self._actions: list[tuple[str, Callable, bool]] = []
        self._buttons: list[QtWidgets.QPushButton] = []
        self._prefs = QtCore.QSettings("proj_launcher", "asset_library")
        self._build()
        if self._job:
            self.refresh()
        else:
            self._apply_filter()

    # ----------------------------------------------------------------- UI
    def _card(self) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
        frame = QtWidgets.QFrame()
        frame.setObjectName("library_card")
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        return frame, layout

    def _build(self):
        split = QtWidgets.QSplitter(Qt.Orientation.Horizontal, self)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)
        self.splitter = split
        split.addWidget(self._build_categories())
        split.addWidget(self._build_centre())
        split.addWidget(self._build_details())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([180, 760, 300])
        state = self._prefs.value("splitter")
        if state is not None:
            try:
                split.restoreState(state)
            except TypeError:
                pass
        split.splitterMoved.connect(lambda *_: self._prefs.setValue("splitter", split.saveState()))
        self._show_details([])

    def _build_categories(self) -> QtWidgets.QWidget:
        frame, col = self._card()
        col.setContentsMargins(0, 10, 0, 10)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(14, 0, 10, 0)
        head.addWidget(section("CATEGORIES"))
        head.addStretch(1)
        self.add_category_btn = QtWidgets.QPushButton("+")
        self.add_category_btn.setObjectName("new_btn")
        self.add_category_btn.setProperty("variant", "primary")
        self.add_category_btn.setFixedSize(28, 26)
        self.add_category_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_category_btn.setToolTip("New category (an asset type with its own catalog)")
        self.add_category_btn.clicked.connect(self._new_category)
        self.add_category_btn.setVisible(self.manage)
        head.addWidget(self.add_category_btn)
        col.addLayout(head)

        self.categories = QtWidgets.QListWidget()
        self.categories.setObjectName("library_categories")
        self.categories.setItemDelegate(CategoryDelegate(self.categories))
        self.categories.setMouseTracking(True)
        self.categories.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.categories.currentItemChanged.connect(self._on_category)
        col.addWidget(self.categories, 1)

        self.sync_btn = button("Sync catalogs", tip="Rebuild the category .db files "
                               "(Houdini's Asset Catalog) from the publish folder")
        self.sync_btn.clicked.connect(self.sync_catalogs)
        sync_row = QtWidgets.QHBoxLayout()
        sync_row.setContentsMargins(12, 0, 12, 0)
        sync_row.addWidget(self.sync_btn)
        col.addLayout(sync_row)
        frame.setMinimumWidth(150)
        return frame

    def _build_centre(self) -> QtWidgets.QWidget:
        frame, col = self._card()
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(6)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("search_lnEdit")
        self.search.setPlaceholderText("Search name, tags, description")
        self.search.setClearButtonEnabled(True)
        try:
            from utils.theme import icon_path
            self.search.addAction(QtGui.QIcon(icon_path("search.svg")),
                                  QtWidgets.QLineEdit.ActionPosition.LeadingPosition)
        except Exception:
            pass
        self.search.textChanged.connect(self._apply_filter)
        self.status = QtWidgets.QComboBox()
        self.status.addItem("Any status", "")
        for s in library.STATUSES:
            self.status.addItem(STATUS_LABELS.get(s, s.capitalize()), s)
        self.status.currentIndexChanged.connect(self._apply_filter)
        self.sort = QtWidgets.QComboBox()
        for key, label in SORTS:
            self.sort.addItem(label, key)
        self.sort.setToolTip("Sort order")
        self.sort.setCurrentIndex(max(0, self.sort.findData(self._prefs.value("sort", "category"))))
        self.sort.currentIndexChanged.connect(self._on_sort)
        self.published = QtWidgets.QCheckBox("Published only")
        self.published.setChecked(True)
        self.published.toggled.connect(lambda *_: (self._fill_categories(), self._apply_filter()))
        self.zoom = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.zoom.setObjectName("library_zoom")
        self.zoom.setRange(TILE_MIN, TILE_MAX)
        self.zoom.setFixedWidth(90)
        self.zoom.setToolTip("Thumbnail size")
        try:
            size = int(self._prefs.value("tile", TILE_DEFAULT))
        except (TypeError, ValueError):
            size = TILE_DEFAULT
        self.zoom.setValue(min(TILE_MAX, max(TILE_MIN, size)))
        self.zoom.valueChanged.connect(self._on_zoom)
        self.rescan = button("Rescan", tip="Read the publish folder again (F5)")
        self.rescan.clicked.connect(self.refresh)
        for keys, slot in (("F5", self.refresh), ("Ctrl+F", self.search.setFocus)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        self.search.setMinimumWidth(200)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.rescan)
        col.addLayout(bar)

        filters = QtWidgets.QHBoxLayout()
        filters.setSpacing(6)
        for combo in (self.status, self.sort):
            # Wide enough for the longest entry in the font the theme gives it
            longest = max(len(combo.itemText(i)) for i in range(combo.count()))
            combo.setMinimumContentsLength(longest + 2)
            combo.setSizeAdjustPolicy(
                QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        filters.addWidget(self.status)
        filters.addWidget(self.sort)
        filters.addSpacing(6)
        filters.addWidget(self.published)
        filters.addStretch(1)
        filters.addSpacing(12)
        size_label = section("SIZE")
        size_label.setStyleSheet("padding-top: 0px;")
        filters.addWidget(size_label)
        filters.addWidget(self.zoom)
        col.addLayout(filters)

        tags = QtWidgets.QHBoxLayout()
        tags.setSpacing(8)
        label = section("TAGS")
        label.setStyleSheet("padding-top: 3px;")
        tags.addWidget(label, 0, Qt.AlignmentFlag.AlignTop)
        self.tag_row = QtWidgets.QWidget()
        self.tag_row.setObjectName("library_tags")
        self.tag_layout = FlowLayout(self.tag_row)
        tags.addWidget(self.tag_row, 1)
        self.tag_clear = QtWidgets.QToolButton()
        self.tag_clear.setObjectName("tag_clear")
        self.tag_clear.setText("clear")
        self.tag_clear.setToolTip("Show assets with any tag")
        self.tag_clear.clicked.connect(self.clear_tags)
        tags.addWidget(self.tag_clear, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(tags)

        self.model = AssetModel(self)
        self.delegate = AssetCardDelegate(self)
        self.grid = QtWidgets.QListView()
        self.grid.setObjectName("library_grid")
        self.grid.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.grid.setMovement(QtWidgets.QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(0)
        self.grid.setMouseTracking(True)
        self.grid.setItemDelegate(self.delegate)
        self.grid.setGridSize(self.delegate.card_size())
        self.grid.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setDragEnabled(True)
        self.grid.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DragOnly)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.setModel(self.model)
        self.grid.doubleClicked.connect(self._on_double_click)
        self.grid.selectionModel().selectionChanged.connect(self._on_selection)

        self.empty = QtWidgets.QLabel()
        self.empty.setObjectName("library_empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.grid_stack = QtWidgets.QStackedWidget()
        self.grid_stack.addWidget(self.grid)
        self.grid_stack.addWidget(self.empty)
        col.addWidget(self.grid_stack, 1)

        self.count = QtWidgets.QLabel()
        self.count.setObjectName("library_path")
        col.addWidget(self.count)
        frame.setMinimumWidth(320)
        return frame

    def _build_details(self) -> QtWidgets.QWidget:
        frame, outer = self._card()
        outer.setContentsMargins(0, 0, 0, 12)
        self.details = frame
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("library_details_scroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        body = QtWidgets.QWidget()
        body.setObjectName("library_body")
        d = QtWidgets.QVBoxLayout(body)
        d.setContentsMargins(12, 12, 12, 4)
        d.setSpacing(6)
        self.d_thumb = ThumbLabel()
        d.addWidget(self.d_thumb)
        d.addSpacing(4)
        self.d_crumb = QtWidgets.QLabel()
        self.d_crumb.setProperty("role", "muted")
        self.d_name = QtWidgets.QLabel()
        self.d_name.setObjectName("library_title")
        self.d_name.setWordWrap(True)
        d.addWidget(self.d_crumb)
        d.addWidget(self.d_name)
        self.d_chips = QtWidgets.QWidget()
        self.d_chips.setObjectName("library_chips")
        self.d_chip_layout = FlowLayout(self.d_chips)
        d.addWidget(self.d_chips)
        self.d_desc = QtWidgets.QLabel()
        self.d_desc.setWordWrap(True)
        self.d_desc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        d.addWidget(self.d_desc)

        self.d_tags_title = section("TAGS")
        d.addWidget(self.d_tags_title)
        self.d_tags = QtWidgets.QWidget()
        self.d_tags.setObjectName("library_chips")
        self.d_tag_layout = FlowLayout(self.d_tags)
        d.addWidget(self.d_tags)

        self.d_depts_title = section("DEPARTMENTS")
        d.addWidget(self.d_depts_title)
        self.d_depts = QtWidgets.QTreeWidget()
        self.d_depts.setHeaderLabels(["DEPT", "VER", "BY", "WHEN"])
        self.d_depts.setRootIsDecorated(False)
        self.d_depts.setObjectName("publish_table")
        self.d_depts.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.d_depts.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.d_depts.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.d_depts.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        d.addWidget(self.d_depts)

        self.d_path_title = section("PATH")
        d.addWidget(self.d_path_title)
        self.d_path = QtWidgets.QLabel()
        self.d_path.setObjectName("library_path")
        self.d_path.setWordWrap(True)
        self.d_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        d.addWidget(self.d_path)
        d.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.d_actions = QtWidgets.QWidget()
        self.d_actions.setObjectName("library_actions")
        self.d_buttons = QtWidgets.QGridLayout(self.d_actions)
        self.d_buttons.setContentsMargins(12, 0, 12, 0)
        self.d_buttons.setSpacing(6)
        outer.addWidget(self.d_actions)
        self.edit_btn = button("Edit details…", tip="Tags, description and status of the asset")
        self.edit_btn.clicked.connect(self.edit_selected)
        self.edit_btn.setVisible(self.editable)
        self._layout_buttons()
        frame.setMinimumWidth(260)
        return frame

    def _layout_buttons(self):
        """Primary actions full width, the others two per row, Edit last."""
        while self.d_buttons.count():
            self.d_buttons.takeAt(0)
        row = 0
        others = []
        for b, (_label, _cb, primary) in zip(self._buttons, self._actions):
            if primary:
                self.d_buttons.addWidget(b, row, 0, 1, 2)
                row += 1
            else:
                others.append(b)
        if self.editable:
            others.append(self.edit_btn)
        for i, b in enumerate(others):
            self.d_buttons.addWidget(b, row + i // 2, i % 2)

    # ----------------------------------------------------------------- API
    @property
    def job(self) -> Path | None:
        return self._job

    def set_job(self, job_path) -> None:
        job = Path(job_path) if job_path else None
        if job != self._job:
            self._category = ALL
            self._tags.clear()
        self._job = job
        self.refresh()

    def tile_width(self) -> int:
        return self.zoom.value() if hasattr(self, "zoom") else TILE_DEFAULT

    def add_action(self, label: str, callback: Callable[[list], None], primary: bool = False,
                   tooltip: str = "") -> QtWidgets.QPushButton:
        """A button in the details panel and an entry in the right-click menu.
        `callback` gets the selected assets. The first primary action also
        runs on double click."""
        self._actions.append((label, callback, primary))
        b = button(label, "primary" if primary else "ghost", tooltip)
        b.clicked.connect(lambda: self._run(callback))
        b.setEnabled(bool(self.selected_assets()))
        self._buttons.append(b)
        self._layout_buttons()
        return b

    def selected_assets(self) -> list[library.Asset]:
        if not hasattr(self, "grid"):
            return []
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
        self.delegate.clear_cache()
        self._fill_categories()
        self._fill_tags()
        self._apply_filter()
        self.select(selected)

    def select(self, keys: list[str]) -> None:
        sel = self.grid.selectionModel()
        sel.clearSelection()
        first = None
        for row in range(self.model.rowCount()):
            index = self.model.index(row, 0)
            if index.data(ASSET_KEY_ROLE) in keys:
                sel.select(index, QtCore.QItemSelectionModel.SelectionFlag.Select)
                first = first or index
        if first is not None:
            self.grid.scrollTo(first)

    def visible_keys(self) -> list[str]:
        return [self.model.index(r, 0).data(ASSET_KEY_ROLE) for r in range(self.model.rowCount())]

    def clear_tags(self) -> None:
        self._tags.clear()
        for i in range(self.tag_layout.count()):
            w = self.tag_layout.itemAt(i).widget()
            if isinstance(w, QtWidgets.QToolButton):
                w.blockSignals(True)
                w.setChecked(False)
                w.blockSignals(False)
        self._apply_filter()

    def sync_catalogs(self) -> None:
        """Rebuild every category's .db from the publish folder."""
        if not self._job:
            return
        try:
            reports = library.sync(self._job)
        except Exception as e:
            logging.exception("Asset library sync failed")
            QtWidgets.QMessageBox.warning(self, "Asset library", str(e))
            return
        self.refresh()
        written = sum(r.written for r in reports)
        removed = sum(r.removed for r in reports)
        self.count.setText(f"Catalogs synced: {written} assets in {len(reports)} catalogs"
                           + (f", {removed} removed" if removed else ""))

    def edit_selected(self) -> None:
        assets = self.selected_assets()
        if len(assets) != 1 or not self._job:
            return
        a = assets[0]
        dialog = AssetInfoDialog(a, library.tag_vocabulary(self._job), self)
        if not dialog.exec():
            return
        try:
            library.set_asset_info(self._job, a.category, a.name, **dialog.values())
        except Exception as e:
            logging.exception("Asset library: cannot save %s", a.key)
            QtWidgets.QMessageBox.warning(self, "Asset library", str(e))
            return
        self.refresh()
        self.libraryChanged.emit()

    # ----------------------------------------------------------------- filling
    def _fill_categories(self):
        self.categories.blockSignals(True)
        self.categories.clear()
        counted = [a for a in self._assets if a.published or not self.published.isChecked()]
        counts: dict[str, int] = {}
        for a in counted:
            counts[a.category] = counts.get(a.category, 0) + 1
        try:
            cats = library.categories(self._job) if self._job else []
        except Exception:
            logging.exception("Asset library: cannot read categories of %s", self._job)
            cats = []
        entries = [(ALL, "All", len(counted))] + [(c, c, counts.get(c, 0)) for c in cats]
        current_row = 0
        for row, (key, label, n) in enumerate(entries):
            item = QtWidgets.QListWidgetItem(label)
            item.setData(ASSET_KEY_ROLE, key)
            item.setData(COUNT_ROLE, n)
            if key:
                item.setToolTip(str(library.catalog_path(self._job, key)))
            self.categories.addItem(item)
            if key == self._category:
                current_row = row
        self.categories.setCurrentRow(current_row)
        self._category = entries[current_row][0]
        self.categories.blockSignals(False)

    def _fill_tags(self):
        self.tag_layout.clear()
        counts: dict[str, int] = {}
        for a in self._assets:
            for t in a.tags:
                counts[t] = counts.get(t, 0) + 1
        self._tags &= set(counts)
        for tag in sorted(counts):
            c = QtWidgets.QToolButton()
            c.setObjectName("tag_chip")
            c.setText(f"{tag}  {counts[tag]}")
            c.setProperty("tag", tag)
            c.setCheckable(True)
            c.setChecked(tag in self._tags)
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            c.toggled.connect(lambda on, t=tag: self._toggle_tag(t, on))
            if self.manage:
                c.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                c.customContextMenuRequested.connect(lambda _pos, t=tag, w=c: self._tag_menu(t, w))
                c.setToolTip("Click to filter. Right-click to rename or delete the tag.")
            self.tag_layout.addWidget(c)
        if not counts:
            none = QtWidgets.QLabel("No tags yet. Add them in Edit details or on Component Output.")
            none.setProperty("role", "muted")
            self.tag_layout.addWidget(none)
        self.tag_clear.setVisible(bool(self._tags))

    def _sorted(self, assets: list[library.Asset]) -> list[library.Asset]:
        key = self.sort.currentData()
        if key == "name":
            return sorted(assets, key=lambda a: a.name.lower())
        if key == "newest":
            return sorted(assets, key=lambda a: (a.published_at, a.name.lower()), reverse=True)
        if key == "status":
            order = {s: i for i, s in enumerate(reversed(library.STATUSES))}
            return sorted(assets, key=lambda a: (order.get(a.status, 9), a.name.lower()))
        return sorted(assets, key=lambda a: (a.category, a.name.lower()))

    def _filtered(self) -> list[library.Asset]:
        return self._sorted(library.search(
            self._assets, self.search.text(), tags=sorted(self._tags),
            category=self._category or None, status=self.status.currentData() or None,
            published_only=self.published.isChecked()))

    def _apply_filter(self, *_):
        selected = [a.key for a in self.selected_assets()]
        self.model.clear()
        self.model.assets = {a.key: a for a in self._assets}
        self.model.job = str(self._job) if self._job else None
        shown = self._filtered()
        for a in shown:
            item = QtGui.QStandardItem(a.name)
            item.setData(a.key, ASSET_KEY_ROLE)
            item.setEditable(False)
            item.setToolTip(f"{a.file_path}\n{', '.join(a.tags) or 'no tags'}\n"
                            f"{a.versions_label() or 'not published'}")
            item.setDragEnabled(True)
            self.model.appendRow(item)
        published = sum(1 for a in self._assets if a.published)
        self.count.setText(f"{len(shown)} shown  ·  {published} published of {len(self._assets)}"
                           + (f"  ·  {self._job}" if self._job else ""))
        self.grid_stack.setCurrentWidget(self.grid if shown else self.empty)
        self.empty.setText(self._empty_text())
        self.tag_clear.setVisible(bool(self._tags))
        self.select(selected)
        self._on_selection()

    def _empty_text(self) -> str:
        if not self._job:
            return "No job open."
        if not self._assets:
            return "This job has no assets yet.\nCreate them in the launcher's ASSETS tab."
        if self.published.isChecked() and not any(a.published for a in self._assets):
            return ("Nothing is published yet.\nPublish from Component Output, "
                    "or untick Published only to see every asset.")
        return "No assets match the search and filters."

    # ----------------------------------------------------------------- events
    def _on_category(self, current, _previous):
        self._category = current.data(ASSET_KEY_ROLE) if current else ALL
        self._apply_filter()

    def _toggle_tag(self, tag: str, on: bool):
        (self._tags.add if on else self._tags.discard)(tag)
        self._apply_filter()

    def _on_zoom(self, value: int):
        self._prefs.setValue("tile", value)
        self.delegate.clear_cache()
        self.grid.setGridSize(self.delegate.card_size())
        self.grid.doItemsLayout()

    def _on_sort(self, *_):
        self._prefs.setValue("sort", self.sort.currentData())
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
        assets = self.selected_assets()
        if not assets:
            return
        menu = QtWidgets.QMenu(self)
        for label, callback, _p in self._actions:
            act = menu.addAction(label)
            act.triggered.connect(lambda _=False, cb=callback: self._run(cb))
        if self.editable:
            if self._actions:
                menu.addSeparator()
            act = menu.addAction("Edit details…")
            act.setEnabled(len(assets) == 1)
            act.triggered.connect(lambda _=False: self.edit_selected())
        if not menu.isEmpty():
            menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _new_category(self):
        if not self._job:
            return
        name, ok = QtWidgets.QInputDialog.getText(
            self, "New category", "Category (asset type) name, e.g. vehicle:")
        if not ok or not name.strip():
            return
        try:
            library.add_category(self._job, name)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "New category", str(e))
            return
        self._category = name.strip().lower()
        self.refresh()
        self.libraryChanged.emit()

    def _tag_menu(self, tag: str, widget):
        menu = QtWidgets.QMenu(self)
        rename = menu.addAction(f"Rename '{tag}'…")
        delete = menu.addAction(f"Delete '{tag}' from every asset")
        chosen = menu.exec(widget.mapToGlobal(QtCore.QPoint(0, widget.height())))
        if chosen is None or not self._job:
            return
        try:
            if chosen == rename:
                new, ok = QtWidgets.QInputDialog.getText(self, "Rename tag", f"New name for '{tag}':",
                                                         text=tag)
                if not ok or not new.strip() or library.normalize_tag(new) == tag:
                    return
                library.rename_tag(self._job, tag, new)
                if tag in self._tags:
                    self._tags.discard(tag)
                    self._tags.add(library.normalize_tag(new))
            elif chosen == delete:
                users = sum(1 for a in self._assets if tag in a.tags)
                answer = QtWidgets.QMessageBox.question(
                    self, "Delete tag", f"Remove '{tag}' from {users} asset{'s' if users != 1 else ''} "
                    "and from the job's tag list?")
                if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                    return
                library.delete_tag(self._job, tag)
                self._tags.discard(tag)
        except Exception as e:
            logging.exception("Asset library: tag edit failed")
            QtWidgets.QMessageBox.warning(self, "Asset library", str(e))
            return
        self.refresh()
        self.libraryChanged.emit()

    # ----------------------------------------------------------------- details
    def _show_details(self, assets: list):
        for b in self._buttons:
            b.setEnabled(bool(assets))
        self.edit_btn.setEnabled(len(assets) == 1)
        self.d_chip_layout.clear()
        self.d_tag_layout.clear()
        self.d_depts.clear()
        if not assets:
            self.d_thumb.set_asset(None, "SELECT AN ASSET")
            self.d_crumb.setText("Library")
            self.d_name.setText("No selection")
            self.d_desc.setText("<span style='color:#8a8a90'>Pick an asset to see its "
                                "departments and actions. Drag assets into Houdini, "
                                "double-click for the main action.</span>")
            for w in (self.d_tags_title, self.d_tags, self.d_depts_title, self.d_depts,
                      self.d_path_title, self.d_path):
                w.hide()
            return
        a = assets[0]
        self.d_thumb.set_asset(a)
        many = len(assets) > 1
        if many:
            cats = sorted({x.category for x in assets})
            self.d_crumb.setText("Library  ›  " + ", ".join(cats))
            self.d_name.setText(f"{len(assets)} assets")
            self.d_desc.setText(", ".join(x.name for x in assets))
            tags = sorted({t for x in assets for t in x.tags})
            paths = "\n".join(x.file_path for x in assets)
        else:
            self.d_crumb.setText(f"Library  ›  {a.category}")
            self.d_name.setText(a.name)
            self.d_chip_layout.addWidget(chip(a.unit, "asset", "Shot Builder unit"))
            self.d_chip_layout.addWidget(status_chip(a.status))
            latest = a.latest
            if latest is not None:
                self.d_chip_layout.addWidget(chip(f"{len(a.departments)} depts"))
                self.d_chip_layout.addWidget(chip(ago(latest.time), tip=latest.time.replace("T", " ")))
            self.d_desc.setText(a.description or "<span style='color:#8a8a90'><i>No description"
                                + (" — Edit details to add one" if self.editable else "") + "</i></span>")
            tags = a.tags
            paths = a.file_path
        for t in tags:
            self.d_tag_layout.addWidget(chip(t))
        if not tags:
            none = QtWidgets.QLabel("none")
            none.setProperty("role", "muted")
            self.d_tag_layout.addWidget(none)
        self.d_tags_title.show()
        self.d_tags.show()
        self.d_path.setText(paths)
        self.d_path_title.show()
        self.d_path.show()

        show_depts = not many and bool(a.departments)
        self.d_depts_title.setVisible(show_depts)
        self.d_depts.setVisible(show_depts)
        if show_depts:
            mono_font = mono(11)
            for layer, rec in sorted(a.departments.items()):
                when = rec.when.strftime("%d %b %y") if rec.when else rec.time[:10]
                row = QtWidgets.QTreeWidgetItem(self.d_depts, [Path(layer).stem, rec.label,
                                                               rec.user, when])
                for c in (1, 3):
                    row.setFont(c, mono_font)
                tip = f"{rec.user}, {rec.time.replace('T', ' ')}\n{rec.comment or 'no comment'}"
                for c in range(4):
                    row.setToolTip(c, tip)
            for c in range(4):
                self.d_depts.resizeColumnToContents(c)
            rows = self.d_depts.topLevelItemCount()
            header = self.d_depts.header().sizeHint().height()
            row_h = self.d_depts.sizeHintForRow(0) if rows else 24
            self.d_depts.setFixedHeight(header + rows * row_h + 6)
