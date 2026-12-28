"""
shotpanel.py

The detail panel shown next to the project tree. When a shot, sequence or
asset is selected it shows a header (name, location, frame range, fps, set,
and a thumbnail), a table of its tasks with the latest saved HIO version of
each, the saved versions of the selected task, and buttons to open the task
in Houdini. A sequence's tasks cover the whole sequence (its
frame range spans all of its shots); its shots are listed below them.

Below the tasks, two tabs: HIP VERSIONS (the selected task's HIO saves) and
PUBLISHES (the item's Shot Builder unit: every department layer with its
latest published version, who published it, when and why, and its history;
read from publish/usd by utils/store.py).
"""

import logging
from datetime import datetime

from PyQt6 import QtCore
from pathlib import Path

from PyQt6.QtGui import QColor, QFont, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedLayout,
    QTabBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from launcher.widgets import tree_shape
from utils import store
from utils.projcontrol import is_publish_only
from utils.theme import icon_path, mono_font
from utils.usdproject import linked_set, unit_for_key_path, unit_key_paths

TASK_ROLE = QtCore.Qt.ItemDataRole.UserRole
COLUMNS = ["Task", "Latest", "Branch", "Updated", "By"]
VERSION_COLUMNS = ["Version", "Branch", "Saved", "By", "Comment"]
PUBLISH_COLUMNS = ["Layer", "Version", "Published", "By", "Task", "Comment"]
PUBLISH_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1   # PublishRecord of a row
RETRACTED_ROLE = QtCore.Qt.ItemDataRole.UserRole + 2  # retract note of a retracted row
WARN = QColor("#ffc14d")                              # misplaced publish
LOWER_TABS = ("HIP VERSIONS", "PUBLISHES")
MUTED = QColor("#55555a")


def publish_when(rec) -> str:
    """Publish time as shown in tables, e.g. "15 Dec 2026, 20:32"."""
    when = rec.when
    return when.strftime("%d %b %Y, %H:%M") if when else rec.time


def ago(rec) -> str:
    """Short relative time of a publish: "just now", "5m", "3h", "2d", or a date."""
    when = rec.when
    if when is None:
        return rec.time
    seconds = (datetime.now() - when).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    if seconds < 7 * 86400:
        return f"{int(seconds // 86400)}d ago"
    return when.strftime("%d %b %Y")


def QtWidgets_iter(tree):
    """Every item of a QTreeWidget, depth first."""
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())][::-1]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(item.child(i) for i in range(item.childCount() - 1, -1, -1))


def version_text(rec, short: bool = False) -> str:
    """'v002 · first publish' for a layer's first real publish, else 'v003'."""
    if store.is_first_publish(rec):
        return f"{rec.label} · first" if short else f"{rec.label} · first publish"
    return rec.label


def image_tip(lines, image=None, width: int = 320) -> str:
    """Tooltip text, with the image above it when there is one (rich text)."""
    if not image:
        return "\n".join(lines)
    import html
    body = "<br>".join(html.escape(str(line)) for line in lines)
    return (f'<img src="{html.escape(Path(image).as_uri())}" width="{width}"><br>'
            f'<span style="white-space:pre">{body}</span>')


def publish_image(rec):
    """Snapshot saved with a publish (utils/store.py), or None."""
    from utils import store
    try:
        return store.thumbnail_of(rec.file)
    except Exception:
        return None


def layer_label(rec) -> str:
    """Department name of a layer, e.g. "anim" for anim.usda."""
    name = rec.layer.rsplit(".", 1)[0]
    return f"{name}  (unit)" if rec.layer == f"{rec.unit_type}.usda" else name


def publish_menu(parent, rec, services):
    """Context menu of a published version: usdview, folder, copy paths."""
    menu = QMenu(parent)
    usdview = menu.addAction(QIcon(icon_path("task-play.svg")), f"Open {rec.label} in usdview")
    folder = menu.addAction(QIcon(icon_path("folder-open.svg")), "Open folder")
    menu.addSeparator()
    copy_hpr = menu.addAction(f"Copy Shot Builder path   {rec.hpr}")
    copy_file = menu.addAction("Copy file path")
    menu.addSeparator()
    details = menu.addAction("Source hip: " + (Path(rec.hip).name if rec.hip else "unknown"))
    details.setEnabled(False)
    menu.addSeparator()
    retract = menu.addAction(f"Retract {rec.label}…")
    if rec.empty or rec.structural:
        retract.setEnabled(False)
        retract.setText(f"Retract {rec.label}  (created by the launcher)")
    return menu, {usdview: "usdview", folder: "folder", copy_hpr: "hpr", copy_file: "file",
                  retract: "retract"}


def _redraw(services) -> None:
    """Show a retract/restore at once (the live check may not have a
    baseline yet), and let other launchers pick it up as usual."""
    launcher = services.launcher
    launcher.check_for_changes(force=True)
    if getattr(launcher.shot_panel, "key_path", None):
        launcher.shot_panel.refresh()
    if launcher._activity_tab():
        launcher.fill_activity()


def retract_publish(parent, rec, services) -> bool:
    """Ask for a reason, then move the version out of its layer (store.retract).
    True when it was retracted."""
    reason, ok = QInputDialog.getText(
        parent, "Retract version",
        f"Retract {rec.unit_type}/{rec.unit} {layer_label(rec)} {rec.label}?\n\n"
        "It is moved to publish/usd/.retracted (nothing is deleted) and the\n"
        "version before it becomes the latest. Open scenes keep it until\n"
        "they reload.\n\nReason:", QLineEdit.EchoMode.Normal, "")
    if not ok:
        return False
    job = services.launcher.proj_control.job_path
    try:
        store.retract(job, rec.file, reason=reason.strip())
    except (store.RetractError, OSError) as e:
        QMessageBox.warning(parent, "Cannot retract", str(e))
        return False
    _redraw(services)
    services.launcher.last_log.setText(
        f"Retracted {rec.unit} {layer_label(rec)} {rec.label}" + (f": {reason.strip()}" if reason.strip() else ""))
    return True


def restore_retracted(parent, note, services) -> bool:
    """Put a retracted version back (store.restore). True when restored."""
    pub = note.get("publish", {})
    name = Path(note.get("file", "")).name
    answer = QMessageBox.question(
        parent, "Restore version",
        f"Restore {name} to {pub.get('unit_type')}/{pub.get('unit')}?\n"
        f"Retracted by {note.get('retracted_by')} on {note.get('retracted_at', '').replace('T', ' ')}"
        + (f": {note['reason']}" if note.get("reason") else "") +
        "\n\nIt becomes the latest again if no newer version exists.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel)
    if answer != QMessageBox.StandardButton.Yes:
        return False
    try:
        store.restore(note)
    except (store.RetractError, OSError) as e:
        QMessageBox.warning(parent, "Cannot restore", str(e))
        return False
    _redraw(services)
    services.launcher.last_log.setText(f"Restored {pub.get('unit')} {name}")
    return True


def run_publish_action(what: str, rec, services, parent=None) -> None:
    if what == "retract":
        retract_publish(parent, rec, services)
    elif what == "usdview":
        services.open_in_usdview(rec.file)
    elif what == "folder":
        services.open_in_file_manager(Path(rec.file).parent)
    elif what == "hpr":
        QApplication.clipboard().setText(rec.hpr)
        logging.info("Copied %s", rec.hpr)
    elif what == "file":
        QApplication.clipboard().setText(rec.file)
        logging.info("Copied %s", rec.file)
THUMB_SIZE = QtCore.QSize(192, 108)  # 16:9
# Image files looked for next to a hip file (same name) or in its task folder
THUMB_SUFFIXES = (".png", ".jpg", ".jpeg")


def _chip(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "chip")
    return label


def _set_tone(widget, tone: str) -> None:
    """Change a dynamic property and re-apply the stylesheet."""
    widget.setProperty("tone", tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


KIND_LABELS = {"shot": "Shot", "sequence": "Sequence", "asset": "Asset", "set": "Set"}


def _version_time(data: dict) -> datetime | None:
    try:
        return datetime.strptime(f"{data.get('Date')} {data.get('Time')}", "%d-%m-%Y %H:%M:%S")
    except (TypeError, ValueError):
        return None


class ShotPanel(QFrame):
    """Tasks of the selected shot, sequence or asset."""

    def __init__(self, launcher, parent=None):
        super().__init__(parent)
        self.launcher = launcher
        self.services = launcher.services
        self.key_path: list[str] | None = None
        self.publish_only = False       # the shown asset has publishes, no tasks

        self.setProperty("card", True)
        self.setObjectName("shot_panel")

        self._stack = QStackedLayout(self)
        self._stack.addWidget(self._build_empty())
        self._stack.addWidget(self._build_detail())
        self.show_empty()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_empty(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch(1)
        self.empty_title = QLabel("Select a shot, sequence or asset")
        self.empty_title.setObjectName("empty_title")
        self.empty_title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.empty_text = QLabel("Its tasks and latest versions appear here.")
        self.empty_text.setProperty("role", "muted")
        self.empty_text.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_title)
        layout.addWidget(self.empty_text)
        layout.addStretch(2)
        return page

    def _build_detail(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)

        # Header: breadcrumb, name, chips
        self.breadcrumb = QLabel()
        self.breadcrumb.setProperty("role", "muted")
        self.title = QLabel()
        self.title.setObjectName("shot_title")

        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.kind_chip = _chip()
        self.range_chip = _chip()
        self.length_chip = _chip()
        self.fps_chip = _chip()
        self.set_chip = _chip()
        self.set_chip.setToolTip("Set (Shot Builder set unit) this item uses")
        for chip in (self.kind_chip, self.range_chip, self.length_chip, self.fps_chip,
                     self.set_chip):
            chips.addWidget(chip)
        chips.addStretch(1)

        self.seq_link = QPushButton()
        self.seq_link.setProperty("variant", "ghost")
        self.seq_link.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.seq_link.setToolTip("Tasks that cover the whole sequence")
        self.seq_link.clicked.connect(self._go_to_sequence)

        title_row = QHBoxLayout()
        title_row.addWidget(self.title)
        title_row.addStretch(1)
        title_row.addWidget(self.seq_link)

        header = QVBoxLayout()
        header.setSpacing(4)
        header.addWidget(self.breadcrumb)
        header.addLayout(title_row)
        header.addSpacing(4)
        header.addLayout(chips)
        header.addStretch(1)

        # Thumbnail of the latest saved version (placeholder when none)
        self.thumb = QLabel()
        self.thumb.setObjectName("thumb")
        self.thumb.setFixedSize(THUMB_SIZE)
        self.thumb.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        header_row = QHBoxLayout()
        header_row.setSpacing(16)
        header_row.addLayout(header, 1)
        header_row.addWidget(self.thumb, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header_row)

        # Task table
        self.tasks_section = QLabel("TASKS")
        self.tasks_section.setProperty("role", "section")
        layout.addWidget(self.tasks_section)

        self._mono = mono_font(QFont, 12)  # numbers: versions, dates, frames
        self.table = QTreeWidget()
        self.table.setObjectName("task_table")
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHeaderLabels([c.upper() for c in COLUMNS])
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        header_view = self.table.header()
        header_view.setStretchLastSection(False)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, len(COLUMNS)):
            header_view.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        # The task list is only as tall as its rows; the versions take the rest
        self.table.setSizeAdjustPolicy(QTreeWidget.SizeAdjustPolicy.AdjustToContents)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.table)

        # Lower tabs: the selected task's hip saves / the item's USD publishes
        self.lower_tabs = QTabBar()
        self.lower_tabs.setObjectName("detail_tabs")
        self.lower_tabs.setExpanding(False)
        self.lower_tabs.setDrawBase(False)
        for label in LOWER_TABS:
            self.lower_tabs.addTab(label)
        self.versions_section = QLabel()
        self.versions_section.setProperty("role", "section")
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(8)
        tabs_row.addWidget(self.lower_tabs)
        tabs_row.addStretch(1)
        tabs_row.addWidget(self.versions_section)
        layout.addLayout(tabs_row)

        # Saved versions of the selected task, newest first
        self.versions = QTreeWidget()
        self.versions.setObjectName("version_table")
        self.versions.setColumnCount(len(VERSION_COLUMNS))
        self.versions.setHeaderLabels([c.upper() for c in VERSION_COLUMNS])
        self.versions.setRootIsDecorated(False)
        self.versions.setUniformRowHeights(True)
        self.versions.setAllColumnsShowFocus(True)
        self.versions.setToolTip("Double-click a version to open it in Houdini")
        version_header = self.versions.header()
        version_header.setStretchLastSection(True)
        for col in range(len(VERSION_COLUMNS) - 1):
            version_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.versions.itemDoubleClicked.connect(self._open_version)
        self.versions_empty = QLabel("No saved versions yet. Open the task in Houdini and save with HIO.")
        self.versions_empty.setProperty("role", "muted")
        self.versions_empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        versions_page = QWidget()
        versions_layout = QVBoxLayout(versions_page)
        versions_layout.setContentsMargins(0, 0, 0, 0)
        versions_layout.addWidget(self.versions, 2)
        versions_layout.addWidget(self.versions_empty, 1)

        # Published USD versions of the item's Shot Builder unit
        self.publishes = QTreeWidget()
        self.publishes.setObjectName("publish_table")
        self.publishes.setColumnCount(len(PUBLISH_COLUMNS))
        self.publishes.setHeaderLabels([c.upper() for c in PUBLISH_COLUMNS])
        self.publishes.setUniformRowHeights(True)
        self.publishes.setAllColumnsShowFocus(True)
        self.publishes.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.publishes.setToolTip("Double-click to open in usdview; right-click for more")
        publish_header = self.publishes.header()
        publish_header.setStretchLastSection(True)
        for col in range(len(PUBLISH_COLUMNS) - 1):
            publish_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.publishes.itemDoubleClicked.connect(self._open_publish)
        self.publishes.customContextMenuRequested.connect(self._on_publish_menu)
        self.publishes_empty = QLabel()
        self.publishes_empty.setProperty("role", "muted")
        self.publishes_empty.setWordWrap(True)
        self.publishes_empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        publishes_page = QWidget()
        publishes_layout = QVBoxLayout(publishes_page)
        publishes_layout.setContentsMargins(0, 0, 0, 0)
        publishes_layout.addWidget(self.publishes, 2)
        publishes_layout.addWidget(self.publishes_empty, 1)

        lower = QWidget()
        self._lower_stack = QStackedLayout(lower)
        self._lower_stack.addWidget(versions_page)
        self._lower_stack.addWidget(publishes_page)
        layout.addWidget(lower, 2)
        self.lower_tabs.currentChanged.connect(self._on_lower_tab)

        # Shots of a sequence
        self.shots_section = QLabel("SHOTS")
        self.shots_section.setProperty("role", "section")
        self.shot_table = QTreeWidget()
        self.shot_table.setObjectName("shot_table")
        self.shot_table.setColumnCount(3)
        self.shot_table.setHeaderLabels(["SHOT", "FRAME RANGE", "FRAMES"])
        self.shot_table.setRootIsDecorated(False)
        self.shot_table.setUniformRowHeights(True)
        self.shot_table.setToolTip("Double-click a shot to see its tasks")
        shot_header = self.shot_table.header()
        shot_header.setStretchLastSection(False)
        shot_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2):
            shot_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.shot_table.itemDoubleClicked.connect(self._go_to_shot)
        layout.addWidget(self.shots_section)
        layout.addWidget(self.shot_table, 3)

        # Actions
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.open_latest_btn = QPushButton("Open latest")
        self.open_latest_btn.setProperty("variant", "primary")
        # Dark glyph: the button itself is orange
        self.open_latest_btn.setIcon(QIcon(icon_path("play-dark.svg")))
        self.new_scene_btn = QPushButton("New scene")
        self.folder_btn = QPushButton("Open folder")
        self.folder_btn.setIcon(QIcon(icon_path("folder-open.svg")))
        self.hint = QLabel("Double-click a task to open its latest version")
        self.hint.setProperty("role", "muted")
        for w in (self.open_latest_btn, self.new_scene_btn, self.folder_btn):
            w.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            actions.addWidget(w)
        actions.addStretch(1)
        actions.addWidget(self.hint)
        layout.addLayout(actions)

        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemSelectionChanged.connect(self._fill_versions)
        self.table.itemDoubleClicked.connect(lambda *_: self.open_latest_or_new())
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        self.open_latest_btn.clicked.connect(self.open_latest_or_new)
        self.new_scene_btn.clicked.connect(self.open_new_scene)
        self.folder_btn.clicked.connect(self.open_folder)
        return page

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def tasks(self) -> list[str]:
        """Tasks of the shown item: assets (model first) and sets (layout,
        lighting) have their own lists."""
        if self.publish_only:
            return []
        pc = self.launcher.proj_control
        kind = getattr(self, "kind", None)
        if kind == "asset":
            template = pc.asset_template or pc.component_template or {}
        elif kind == "set":
            template = getattr(pc, "set_template", None) or {"layout": {}, "lighting": {}}
        else:
            template = pc.component_template or {}
        return list(template) or list(self.launcher.tree_setter.DEFAULT_TASKS)

    def show_empty(self, title: str | None = None, text: str | None = None) -> None:
        self.key_path = None
        self.empty_title.setText(title or "Select a shot, sequence or asset")
        self.empty_text.setText(text or "Its tasks and latest versions appear here.")
        self._stack.setCurrentIndex(0)

    def show_shot(self, key_path) -> None:
        """Show the tasks of the shot, sequence or asset at `key_path`."""
        self.services.refresh_settings()
        self.key_path = list(key_path)
        node = self.services.node(self.key_path)
        self._shape = tree_shape(node)
        role = node.get("user_role")
        if role not in KIND_LABELS:
            role = {"assets": "asset", "sets": "set"}.get(self.key_path[0], "shot")
        self.kind = role
        self._show_publish_only(is_publish_only(node))

        groups = {"episodes": "Episodes", "sequences": "Sequences", "sets": "Sets",
                  "assets": "Assets"}
        crumbs = [groups.get(self.key_path[0], self.key_path[0])] + self.key_path[1:-1]
        self.breadcrumb.setText("  ›  ".join(crumbs))
        self.title.setText(self.key_path[-1])

        self.kind_chip.setText(KIND_LABELS[role])
        _set_tone(self.kind_chip, role)

        # Same range Houdini gets: a sequence spans all of its shots
        env = self.services.level_env(self.key_path)
        if "FSTART" in env and "FEND" in env:
            start, end = int(env["FSTART"]), int(env["FEND"])
            self.range_chip.setText(f"{start} – {end}")
            length = end - start + 1
            self.length_chip.setText(f"{length} frame{'s' if length != 1 else ''}")
        else:
            self.range_chip.setText("No shots yet" if role == "sequence" else "No frame range")
            self.length_chip.setText("")
        self.length_chip.setVisible(bool(self.length_chip.text()))
        fps = self.launcher.proj_control.settings.get("fps")
        self.fps_chip.setText(f"{float(fps):g} fps" if fps else "")
        self.fps_chip.setVisible(bool(fps))

        # Set: the item's own, or (for a shot) its sequence's
        set_name, inherited = linked_set(node) if role in ("shot", "sequence") else None, False
        if role == "shot" and not set_name:
            set_name, inherited = linked_set(self.services.node(self.key_path[:-1])), True
        self.set_chip.setText(
            f"set {set_name}" + ("  (sequence)" if inherited else "") if set_name else ""
        )
        self.set_chip.setVisible(bool(set_name))

        if role == "sequence":
            self.tasks_section.setText("SEQUENCE TASKS  ·  cover every shot in the sequence")
        else:
            self.tasks_section.setText("TASKS")

        # From a shot, offer a jump to its sequence's tasks
        parent = self.services.node(self.key_path[:-1]) if role == "shot" else {}
        in_sequence = parent.get("user_role") == "sequence"
        self.seq_link.setVisible(in_sequence)
        if in_sequence:
            self.seq_link.setText(f"{self.key_path[-2]} sequence tasks  ›")

        self._fill_shots(node if role == "sequence" else None)
        self._fill_table()
        self._fill_publishes()
        self._stack.setCurrentIndex(1)

    def _show_publish_only(self, on: bool) -> None:
        """An asset of a multi-asset export: its publishes, without the task
        list, hip versions and Houdini buttons."""
        self.publish_only = on
        for widget in (self.tasks_section, self.table, self.open_latest_btn, self.hint):
            widget.setVisible(not on)
        self.lower_tabs.setTabVisible(0, not on)
        if on:
            self.lower_tabs.setCurrentIndex(1)

    def _fill_shots(self, seq_node: dict | None) -> None:
        self.shot_table.clear()
        show = seq_node is not None
        self.shots_section.setVisible(show)
        self.shot_table.setVisible(show)
        if not show:
            return
        shot_icon = QIcon(icon_path("shot.svg"))
        shots = sorted(
            (name, n) for name, n in seq_node.items()
            if isinstance(n, dict) and n.get("user_role") == "shot"
        )
        for name, shot in shots:
            frange = shot.get("frange")
            row = QTreeWidgetItem([name, "", ""])
            row.setIcon(0, shot_icon)
            if isinstance(frange, (list, tuple)) and len(frange) == 2:
                start, end = int(frange[0]), int(frange[1])
                row.setText(1, f"{start} – {end}")
                row.setText(2, str(end - start + 1))
                for col in (1, 2):
                    row.setFont(col, self._mono)
            self.shot_table.addTopLevelItem(row)
        self.shots_section.setText(f"SHOTS  ·  {len(shots)}")

    def _go_to_shot(self, item, *_):
        if self.key_path and item is not None:
            self.launcher.select_tree_path(self.key_path + [item.text(0)])

    def _go_to_sequence(self):
        if self.key_path and len(self.key_path) > 1:
            self.launcher.select_tree_path(self.key_path[:-1])

    def _fill_table(self) -> None:
        selected = self.current_task()
        self.table.clear()
        # Status dot: filled when the task has saved versions, hollow when not
        done_icon = QIcon(icon_path("task-done.svg"))
        empty_icon = QIcon(icon_path("task-empty.svg"))
        for task in self.tasks():
            latest = self.services.latest_versions(self.key_path, task)
            row = QTreeWidgetItem([task, "", "", "", ""])
            row.setIcon(0, done_icon if latest else empty_icon)
            for col in (1, 3):
                row.setFont(col, self._mono)
            row.setData(0, TASK_ROLE, task)
            if latest:
                # Most recently saved branch (falls back to "main" first)
                branch, (key, data) = max(
                    latest.items(),
                    key=lambda kv: _version_time(kv[1][1]) or datetime.min,
                )
                when = _version_time(data)
                row.setText(1, key)
                more = f"  +{len(latest) - 1}" if len(latest) > 1 else ""
                row.setText(2, branch + more)
                row.setText(3, when.strftime("%d %b %Y, %H:%M") if when else data.get("Date", ""))
                row.setText(4, data.get("User", ""))
                if data.get("Comments"):
                    row.setToolTip(0, data["Comments"])
                    row.setToolTip(1, data["Comments"])
            else:
                row.setText(1, "No versions yet")
                for col in range(1, len(COLUMNS)):
                    row.setForeground(col, QColor("#55555a"))
            self.table.addTopLevelItem(row)
            if task == selected:
                self.table.setCurrentItem(row)
        # Hide Branch / Updated / By while no task has anything to show
        for col in range(2, len(COLUMNS)):
            empty = all(
                not self.table.topLevelItem(r).text(col)
                for r in range(self.table.topLevelItemCount())
            )
            self.table.setColumnHidden(col, empty)
        if self.table.currentItem() is None and self.table.topLevelItemCount():
            self.table.setCurrentItem(self.table.topLevelItem(0))
        self._update_buttons()
        self._fill_versions()

    def _task_versions(self, task: str) -> list[tuple[str, str, dict]]:
        """All saved versions of a task as (branch, key, data), newest first."""
        branches = self.services.node(list(self.key_path) + [task, "houdini"])
        rows = []
        for branch, versions in branches.items():
            if not isinstance(versions, dict):
                continue
            for key, data in versions.items():
                if key.startswith("v") and key[1:].isdigit() and isinstance(data, dict):
                    rows.append((branch, key, data))
        rows.sort(key=lambda r: (_version_time(r[2]) or datetime.min, int(r[1][1:])), reverse=True)
        return rows

    def _fill_versions(self) -> None:
        """List the selected task's versions and refresh the thumbnail."""
        self.versions.clear()
        task = self.current_task()
        rows = self._task_versions(task) if task and self.key_path else []
        for branch, key, data in rows:
            when = _version_time(data)
            item = QTreeWidgetItem([
                key,
                branch,
                when.strftime("%d %b %Y, %H:%M") if when else data.get("Date", ""),
                data.get("User", ""),
                data.get("Comments", ""),
            ])
            for col in (0, 2):
                item.setFont(col, self._mono)
            item.setData(0, TASK_ROLE, (data.get("Hip"), branch))
            if data.get("Hip"):
                item.setToolTip(0, data["Hip"])
            self.versions.addTopLevelItem(item)
        self._versions_info = f"{task}  ·  {len(rows)} saved" if task else ""
        self.versions.setVisible(bool(rows))
        self.versions_empty.setVisible(not rows)
        self._update_lower_info()
        self._set_thumbnail([data.get("Hip") for _b, _k, data in rows], task)

    # ------------------------------------------------------------------
    # Publishes
    # ------------------------------------------------------------------
    def unit(self) -> tuple[str, str] | None:
        """Shot Builder (unit type, unit name) of the shown item."""
        if not self.key_path:
            return None
        return unit_for_key_path(self.key_path, getattr(self, "kind", None))

    def _fill_publishes(self) -> None:
        """
        Layers with real publishes, latest first with older versions as
        children; the layers nothing was published to yet folded into one
        quiet line; the unit layer (asset.usda, shot.usda...) left out (it
        only stacks the others; right-click → open it in usdview).
        """
        self.publishes.clear()
        unit = self.unit()
        job = self.launcher.proj_control.job_path
        layers = store.unit_publishes(job, *unit) if unit and job else {}
        self._key_paths = unit_key_paths(self.launcher.proj_control.settings) if job else {}
        self._unit_layer_rec = None
        published, empty, tops = 0, [], {}
        for layer, records in layers.items():
            latest = records[0]
            if latest.structural:
                self._unit_layer_rec = latest
                continue
            real = [r for r in records if not r.empty]
            if not real:
                empty.append((layer, latest))
                continue
            top = self._publish_item(real[0], top=True)
            for rec in real[1:]:
                top.addChild(self._publish_item(rec))
            self.publishes.addTopLevelItem(top)
            tops[layer] = top
            published += len(real)
        if empty:
            names = ", ".join(layer_label(r) for _l, r in empty)
            group = QTreeWidgetItem([f"Not published yet", "", "", "", "", names])
            group.setToolTip(0, "Layers Shot Builder created for this item, with only the\n"
                                "launcher's empty v001. Expand to see them.")
            for col in range(len(PUBLISH_COLUMNS)):
                group.setForeground(col, MUTED)
            for layer, rec in empty:
                child = self._publish_item(rec)
                group.addChild(child)
                tops[layer] = child
            self.publishes.addTopLevelItem(group)
        # Retracted versions: struck through under their layer, right-click to restore
        retracted = store.retracted_versions(job, *unit) if unit and job else []
        for note in retracted:
            top = tops.get(Path(note.get("file", "")).parent.name)
            if top is not None:
                top.addChild(self._retracted_item(note))
        self._publish_count = published
        if unit is None:
            self.publishes_empty.setText("This item has no Shot Builder unit.")
        elif not layers:
            self.publishes_empty.setText(
                f"No Shot Builder layers yet for {unit[0]}/{unit[1]}. "
                "Open one of its tasks in Houdini once to create them.")
        else:
            self.publishes_empty.setText(
                "Nothing published yet. Publish from a task with Shot Output "
                "or Component Output."
                + (f"\nLayers ready: {', '.join(layer_label(r) for _l, r in empty)}." if empty else ""))
        show_list = bool(published or retracted)
        self.publishes.setVisible(show_list)
        self.publishes_empty.setVisible(not show_list)
        self._update_lower_info()

    def _retracted_item(self, note: dict) -> QTreeWidgetItem:
        """Muted, struck-through row of a retracted version."""
        pub = note.get("publish", {})
        when = note.get("retracted_at", "")
        try:
            when = datetime.fromisoformat(when).strftime("%d %b %Y, %H:%M")
        except ValueError:
            pass
        reason = note.get("reason") or "no reason given"
        item = QTreeWidgetItem(["", f"v{int(note.get('version', 0)):03d}", when,
                                note.get("retracted_by", ""), pub.get("task", ""),
                                f"retracted: {reason}"])
        item.setData(0, RETRACTED_ROLE, note)
        strike = QFont(self._mono)
        strike.setStrikeOut(True)
        item.setFont(1, strike)
        item.setFont(2, self._mono)
        tip = (f"Retracted by {note.get('retracted_by')} on {when}: {reason}\n"
               f"Published by {pub.get('user', '?')} ({pub.get('comment') or 'no comment'})\n"
               f"Kept in {note.get('retracted_file')}\nRight-click to restore")
        for col in range(len(PUBLISH_COLUMNS)):
            item.setForeground(col, MUTED)
            item.setToolTip(col, tip)
        return item

    def _publish_item(self, rec, top: bool = False) -> QTreeWidgetItem:
        placeholder = rec.empty or rec.structural
        comment = rec.comment
        if rec.empty:
            comment = "empty: nothing published yet"
        elif rec.structural:
            comment = "unit layer: wires the department layers together"
        item = QTreeWidgetItem([
            layer_label(rec) if (top or rec.empty) else "",
            version_text(rec),
            "" if rec.empty else publish_when(rec),
            "" if rec.empty else rec.user,
            rec.task,
            "empty placeholder" if rec.empty else comment,
        ])
        item.setData(0, PUBLISH_ROLE, rec)
        for col in (1, 2):
            item.setFont(col, self._mono)
        tip = [rec.hpr + f"  ({rec.label})", rec.file]
        if store.is_first_publish(rec):
            tip.append(f"First publish of this layer. {store.FIRST_PUBLISH_NOTE}")
        elif rec.empty:
            tip.append(store.FIRST_PUBLISH_NOTE)
        if rec.hip:
            tip.append(f"from {Path(rec.hip).name}" + (f"  ({rec.hip_version})" if rec.hip_version else ""))
        if rec.frame_range:
            tip.append(f"frames {rec.frame_range[0]} – {rec.frame_range[1]}")
        if not rec.has_record:
            tip.append("No publish record: user and time come from the file")
        warning = store.mismatch(rec, self.launcher.proj_control.job_path,
                                 getattr(self, "_key_paths", {}))
        if warning:
            tip.insert(0, f"⚠ Possibly published to the wrong place: {warning}")
            item.setText(5, f"⚠ {comment}" if comment else "⚠ check: " + warning)
        tip_text = image_tip(tip, publish_image(rec))
        for col in range(len(PUBLISH_COLUMNS)):
            item.setToolTip(col, tip_text)
            if placeholder:
                item.setForeground(col, MUTED)
        if warning:
            for col in (0, 1, 5):
                item.setForeground(col, WARN)
        if top:
            bold = QFont(item.font(0))
            bold.setWeight(QFont.Weight.DemiBold)
            item.setFont(0, bold)
        return item

    def _on_lower_tab(self, index: int) -> None:
        self._lower_stack.setCurrentIndex(index)
        self._update_lower_info()

    def _update_lower_info(self) -> None:
        """Right of the lower tabs: what the current tab lists."""
        if self.lower_tabs.currentIndex() == 0:
            self.versions_section.setText(getattr(self, "_versions_info", ""))
        else:
            unit = self.unit()
            count = getattr(self, "_publish_count", 0)
            self.versions_section.setText(
                f"Shot Builder: {unit[0]}/{unit[1]}  ·  {count} published" if unit else "")

    def _selected_publish(self, item=None):
        item = item or self.publishes.currentItem()
        return item.data(0, PUBLISH_ROLE) if item else None

    def _open_publish(self, item, *_) -> None:
        rec = self._selected_publish(item)
        if rec is not None:
            self.services.open_in_usdview(rec.file)

    def _on_publish_menu(self, pos) -> None:
        item = self.publishes.itemAt(pos)
        note = item.data(0, RETRACTED_ROLE) if item else None
        if note is not None:
            menu = QMenu(self)
            restore = menu.addAction(f"Restore {Path(note.get('file', '')).name}…")
            if menu.exec(self.publishes.viewport().mapToGlobal(pos)) == restore:
                restore_retracted(self, note, self.services)
            return
        rec = self._selected_publish(item)
        unit_rec = getattr(self, "_unit_layer_rec", None)
        if rec is None:
            if unit_rec is None:
                return
            menu, actions = QMenu(self), {}
        else:
            self.publishes.setCurrentItem(item)
            menu, actions = publish_menu(self, rec, self.services)
        unit_view = None
        if unit_rec is not None:
            menu.addSeparator()
            unit_view = menu.addAction(f"Open unit layer ({unit_rec.layer}) in usdview")
            unit_view.setToolTip("The layer that stacks all department layers of this item")
        action = menu.exec(self.publishes.viewport().mapToGlobal(pos))
        if action in actions:
            run_publish_action(actions[action], rec, self.services, self)
        elif action is not None and action == unit_view:
            self.services.open_in_usdview(unit_rec.hpr)     # sublayers resolve via hpr:

    def show_publishes(self, layer: str | None = None, version: int | None = None) -> None:
        """Switch to the PUBLISHES tab and select a layer (and version)."""
        self.lower_tabs.setCurrentIndex(1)
        if not layer:
            return
        for top in QtWidgets_iter(self.publishes):
            rec = top.data(0, PUBLISH_ROLE)
            if rec is None or rec.layer != layer or top.parent() is not None and top.parent().data(0, PUBLISH_ROLE) is not None:
                continue
            if top.parent() is not None:
                top.parent().setExpanded(True)
            target = top
            if version is not None and rec.version != version:
                for j in range(top.childCount()):
                    child = top.child(j)
                    crec = child.data(0, PUBLISH_ROLE)
                    if crec is not None and crec.version == version:
                        top.setExpanded(True)
                        target = child
                        break
            self.publishes.setCurrentItem(target)
            self.publishes.scrollToItem(target)
            return

    def _set_thumbnail(self, hips: list, task: str | None) -> None:
        """
        Show the image saved next to the newest hip file that has one (same
        name, .png/.jpg), else a thumbnail.png/.jpg in the task folder, else
        a placeholder. The whole image is shown, never cropped. `hips` is
        newest first.
        """
        candidates = []
        for hip in hips:
            if hip:
                candidates += [Path(hip).with_suffix(s) for s in THUMB_SUFFIXES]
        if task and self.key_path and self.launcher.proj_control.job_path:
            folder = self.services.folder_for(self.key_path, task)
            candidates += [folder / f"thumbnail{s}" for s in THUMB_SUFFIXES]
        for path in candidates:
            if path.is_file():
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    self.thumb.setPixmap(pixmap.scaled(
                        THUMB_SIZE,
                        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                        QtCore.Qt.TransformationMode.SmoothTransformation,
                    ))
                    self.thumb.setToolTip(str(path))
                    return
        self.thumb.setPixmap(QPixmap())
        self.thumb.setText("NO THUMBNAIL")
        self.thumb.setToolTip(
            "Save a .png/.jpg with the same name as the hip file, or "
            "thumbnail.png in the task folder, to show it here"
        )

    def _open_version(self, item, *_) -> None:
        """Open a version from the versions table in Houdini."""
        task = self.current_task()
        if not (task and self.key_path and item):
            return
        hip, branch = item.data(0, TASK_ROLE)
        self.services.launch_houdini(self.key_path, task, hip, branch)

    def refresh(self) -> None:
        """
        Re-read the shown item's tasks, hip versions, thumbnail and
        publishes (live update), keeping the selected task, the selected
        publish and every list's scroll position.
        """
        if not self.key_path:
            return
        node = self.services.node(self.key_path)
        if node and tree_shape(node) != self._shape:
            self.show_shot(self.key_path)       # its frame range, shots, set...
        lists = [w for w in (self.table, self.versions, self.publishes) if w is not None]
        scroll = [(w, w.verticalScrollBar().value()) for w in lists]
        pub = self.publishes.currentItem()
        pub_rec = pub.data(0, PUBLISH_ROLE) if pub else None
        self._fill_table()                # keeps the task; refills versions + thumbnail
        self._fill_publishes()
        if pub_rec is not None:
            # The same version, else the same layer's row (its latest changed)
            match = None
            for item in QtWidgets_iter(self.publishes):
                rec = item.data(0, PUBLISH_ROLE)
                if rec is None:
                    continue
                if rec.file == pub_rec.file:
                    match = item
                    break
                if match is None and item.parent() is None and rec.layer == pub_rec.layer:
                    match = item
            if match is not None:
                self.publishes.setCurrentItem(match)
        for widget, value in scroll:
            widget.verticalScrollBar().setValue(value)
        logging.debug("Shot panel refreshed for %s", "/".join(self.key_path))

    def current_task(self) -> str | None:
        item = self.table.currentItem() if hasattr(self, "table") else None
        return item.data(0, TASK_ROLE) if item else None

    def _update_buttons(self) -> None:
        task = self.current_task()
        has_versions = bool(task and self.key_path and self.services.latest_versions(self.key_path, task))
        self.open_latest_btn.setEnabled(bool(task))
        self.open_latest_btn.setText("Open latest" if has_versions else "Open in Houdini")
        self.new_scene_btn.setEnabled(bool(task))
        self.new_scene_btn.setVisible(has_versions)
        self.folder_btn.setEnabled(bool(task) or self.publish_only)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def open_latest_or_new(self) -> None:
        """Open the newest version of the selected task, or a new scene."""
        task = self.current_task()
        if not (task and self.key_path):
            return
        self.services.refresh_settings()
        latest = self.services.latest_versions(self.key_path, task)
        if latest:
            branch, (key, data) = max(
                latest.items(), key=lambda kv: _version_time(kv[1][1]) or datetime.min
            )
            self.services.launch_houdini(self.key_path, task, data.get("Hip"), branch)
        else:
            self.services.launch_houdini(self.key_path, task)

    def open_new_scene(self) -> None:
        task = self.current_task()
        if task and self.key_path:
            self.services.launch_houdini(self.key_path, task)

    def open_folder(self) -> None:
        task = self.current_task()
        if self.key_path and (task or self.publish_only):
            self.services.open_in_file_manager(self.services.folder_for(self.key_path, task))

    def _on_context_menu(self, pos) -> None:
        item = self.table.itemAt(pos)
        if item is None or not self.key_path:
            return
        self.table.setCurrentItem(item)
        task = item.data(0, TASK_ROLE)
        menu = QMenu(self)
        actions = {}
        actions[menu.addAction(QIcon(icon_path("task-play.svg")), "New scene in Houdini")] = (None, None)

        latest = self.services.latest_versions(self.key_path, task)
        sub = menu.addMenu("Open latest version")
        sub.setEnabled(bool(latest))
        for branch, (key, data) in latest.items():
            who = data.get("User", "")
            when = _version_time(data)
            extra = " · ".join(x for x in (when.strftime("%d %b %H:%M") if when else "", who) if x)
            act = sub.addAction(f"{branch}   {key}" + (f"   ({extra})" if extra else ""))
            actions[act] = (data.get("Hip"), branch)
        menu.addSeparator()
        folder = menu.addAction(QIcon(icon_path("folder-open.svg")), "Open folder")

        action = menu.exec(self.table.viewport().mapToGlobal(pos))
        if action in actions:
            hip, branch = actions[action]
            self.services.launch_houdini(self.key_path, task, hip, branch)
        elif action == folder:
            self.open_folder()
        logging.debug("Task menu closed for %s", task)
