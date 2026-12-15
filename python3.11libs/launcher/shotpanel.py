"""
shotpanel.py

The detail panel shown next to the project tree. When a shot, sequence or
asset is selected it shows a header (name, location, frame range, fps) and a
table of its tasks with the latest saved HIO version of each, plus buttons to
open the task in Houdini. A sequence's tasks cover the whole sequence (its
frame range spans all of its shots); its shots are listed below them.
"""

import logging
from datetime import datetime

from PyQt6 import QtCore
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QStackedLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from utils.theme import icon_path

TASK_ROLE = QtCore.Qt.ItemDataRole.UserRole
COLUMNS = ["Task", "Latest", "Branch", "Updated", "By"]


def _chip(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "chip")
    return label


def _set_tone(widget, tone: str) -> None:
    """Change a dynamic property and re-apply the stylesheet."""
    widget.setProperty("tone", tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


KIND_LABELS = {"shot": "Shot", "sequence": "Sequence", "asset": "Asset"}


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
        for chip in (self.kind_chip, self.range_chip, self.length_chip, self.fps_chip):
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
        layout.addLayout(header)

        # Task table
        self.tasks_section = QLabel("TASKS")
        self.tasks_section.setProperty("role", "section")
        layout.addWidget(self.tasks_section)

        self.table = QTreeWidget()
        self.table.setObjectName("task_table")
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHeaderLabels(COLUMNS)
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        header_view = self.table.header()
        header_view.setStretchLastSection(False)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, len(COLUMNS)):
            header_view.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, 3)

        # Shots of a sequence
        self.shots_section = QLabel("SHOTS")
        self.shots_section.setProperty("role", "section")
        self.shot_table = QTreeWidget()
        self.shot_table.setObjectName("shot_table")
        self.shot_table.setColumnCount(3)
        self.shot_table.setHeaderLabels(["Shot", "Frame range", "Frames"])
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
        layout.addWidget(self.shot_table, 2)

        # Actions
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.open_latest_btn = QPushButton("Open latest")
        self.open_latest_btn.setProperty("variant", "primary")
        self.open_latest_btn.setIcon(QIcon(icon_path("task-play.svg")))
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
        template = self.launcher.proj_control.component_template or {}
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
        role = node.get("user_role")
        if role not in KIND_LABELS:
            role = "asset" if self.key_path[0] == "assets" else "shot"
        self.kind = role

        groups = {"episodes": "Episodes", "sequences": "Sequences", "assets": "Assets"}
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
            self.length_chip.setText(f"{end - start + 1} frames")
        else:
            self.range_chip.setText("No shots yet" if role == "sequence" else "No frame range")
            self.length_chip.setText("")
        self.length_chip.setVisible(bool(self.length_chip.text()))
        fps = self.launcher.proj_control.settings.get("fps")
        self.fps_chip.setText(f"{float(fps):g} fps" if fps else "")
        self.fps_chip.setVisible(bool(fps))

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
        self._stack.setCurrentIndex(1)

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
        task_icon = QIcon(icon_path("task-play.svg"))
        for task in self.tasks():
            latest = self.services.latest_versions(self.key_path, task)
            row = QTreeWidgetItem([task, "", "", "", ""])
            row.setIcon(0, task_icon)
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
                    row.setForeground(col, QtCore.Qt.GlobalColor.gray)
            self.table.addTopLevelItem(row)
            if task == selected:
                self.table.setCurrentItem(row)
        if self.table.currentItem() is None and self.table.topLevelItemCount():
            self.table.setCurrentItem(self.table.topLevelItem(0))
        self._update_buttons()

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
        self.folder_btn.setEnabled(bool(task))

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
        if task and self.key_path:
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
