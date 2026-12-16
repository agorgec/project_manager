"""
catalog.py

Reads and writes Houdini Asset Catalog databases (.db, SQLite) with plain
Python, so the launcher can create and update them without Houdini.

The schema below is the one Houdini 22.0 writes (``hou.AssetGalleryDataSource``
on a new file). A file written here opens in the stock Asset Catalog pane, the
Paint Instances and ``hou.AssetGalleryDataSource`` with its labels, file paths,
tags and metadata. Checked against Houdini 22.0.466.

Items this module writes carry the metadata key ``MANAGED_KEY`` (the asset's
"<category>/<name>"), and their uuid is derived from it, so a rescan updates
the same row instead of adding a new one. Items added by hand in Houdini
(no ``MANAGED_KEY``) are never changed or removed.

Metadata values are stored as text (type "string"), the form verified to
round-trip through Houdini.
"""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

MANAGED_KEY = "assetlib_key"
UUID_NAMESPACE = uuid.UUID("5f0c3a4e-8d2b-4b7a-9a51-6a1f2f0e7c11")
BUSY_TIMEOUT = 10.0          # seconds to wait on a locked database
RETRIES = 3                  # extra attempts after a timeout

SCHEMA = [
    "CREATE TABLE items (  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, color TEXT, "
    "thumbnail BLOB, creation_date DATETIME, modification_date DATETIME, item_type TEXT, "
    "item_file TEXT, item_owns_file INTEGER, item_data BLOB, status TEXT, "
    "marked_for_deletion INTEGER DEFAULT 0, uuid TEXT DEFAULT NULL, "
    "parent_id TEXT DEFAULT NULL, render_method TEXT)",
    "CREATE TABLE tags (  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)",
    "CREATE TABLE item_tags (  id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, "
    "tag_id INTEGER, FOREIGN KEY (item_id) REFERENCES items (id) ON DELETE CASCADE, "
    "FOREIGN KEY (tag_id) REFERENCES tags (id) ON DELETE CASCADE)",
    "CREATE TABLE metadata (  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, class TEXT)",
    "CREATE TABLE item_metadata (  id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, "
    "metadata_id INTEGER, type TEXT, value BLOB, "
    "FOREIGN KEY (item_id) REFERENCES items (id) ON DELETE CASCADE, "
    "FOREIGN KEY (metadata_id) REFERENCES metadata (id) ON DELETE CASCADE)",
    "CREATE INDEX uuid_index ON   items(uuid)",
    "CREATE INDEX parent_id_index ON   items(parent_id)",
]
TABLES = ("items", "tags", "item_tags", "metadata", "item_metadata")


def item_uuid(key: str) -> str:
    """Stable uuid of a managed item, from its "<category>/<name>" key."""
    return str(uuid.uuid5(UUID_NAMESPACE, key))


@dataclass
class CatalogItem:
    """One row of a catalog, with its tags and metadata."""

    uuid: str
    label: str
    file_path: str = ""
    item_type: str = "asset"
    thumbnail: bytes = b""
    status: str = ""
    parent_id: str = ""
    created: str = ""
    modified: str = ""
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def managed(self) -> bool:
        return MANAGED_KEY in self.metadata

    @property
    def key(self) -> str:
        return self.metadata.get(MANAGED_KEY, "")


class CatalogError(RuntimeError):
    """The file is not an Asset Catalog database, or cannot be written."""


class Catalog:
    """
    One Asset Catalog .db file.

    Example:
        cat = Catalog(path)
        cat.create()                      # no-op if it exists
        cat.upsert(CatalogItem(...))
        for item in cat.items(): ...
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    # ------------------------------------------------------------ connection
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT)
        con.execute("PRAGMA foreign_keys = ON")
        return con

    @contextmanager
    def _write(self):
        """A write transaction that takes the lock up front, retried if busy."""
        last_error = None
        for attempt in range(RETRIES + 1):
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as e:
                con.close()
                last_error = e
                logging.warning("Catalog %s is busy (attempt %d): %s", self.path, attempt + 1, e)
                time.sleep(0.5 * (attempt + 1))
                continue
            try:
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()
            return
        raise CatalogError(f"{self.path} stayed locked: {last_error}")

    # ------------------------------------------------------------ structure
    def exists(self) -> bool:
        return self.path.is_file()

    def is_valid(self) -> bool:
        """True if the file has every Asset Catalog table."""
        if not self.exists():
            return False
        try:
            con = self._connect()
            try:
                names = {r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
            finally:
                con.close()
        except sqlite3.DatabaseError:
            return False
        return all(t in names for t in TABLES)

    def create(self) -> bool:
        """Create an empty catalog. Returns False if a valid one was already there."""
        if self.exists():
            if self.is_valid():
                return False
            raise CatalogError(f"{self.path} exists but is not an Asset Catalog database")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._write() as con:
            for statement in SCHEMA:
                con.execute(statement)
        logging.info("Created asset catalog %s", self.path)
        return True

    # ------------------------------------------------------------ reading
    def items(self) -> list[CatalogItem]:
        """Every item not marked for deletion, sorted by label."""
        if not self.exists():
            return []
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT id, uuid, name, item_file, item_type, thumbnail, status, parent_id, "
                "creation_date, modification_date FROM items "
                "WHERE marked_for_deletion = 0 OR marked_for_deletion IS NULL").fetchall()
            tags: dict[int, list[str]] = {}
            for item_id, tag in con.execute(
                    "SELECT item_tags.item_id, tags.name FROM item_tags "
                    "JOIN tags ON tags.id = item_tags.tag_id"):
                tags.setdefault(item_id, []).append(tag)
            meta: dict[int, dict[str, str]] = {}
            for item_id, name, value in con.execute(
                    "SELECT item_metadata.item_id, metadata.name, item_metadata.value "
                    "FROM item_metadata JOIN metadata ON metadata.id = item_metadata.metadata_id"):
                meta.setdefault(item_id, {})[name] = _text(value)
        finally:
            con.close()
        out = [
            CatalogItem(uuid=r[1] or "", label=r[2] or "", file_path=r[3] or "",
                        item_type=r[4] or "", thumbnail=r[5] or b"", status=r[6] or "",
                        parent_id=r[7] or "", created=str(r[8] or ""), modified=str(r[9] or ""),
                        tags=sorted(tags.get(r[0], [])), metadata=meta.get(r[0], {}))
            for r in rows
        ]
        return sorted(out, key=lambda i: i.label.lower())

    def item(self, item_uuid_: str) -> CatalogItem | None:
        return next((i for i in self.items() if i.uuid == item_uuid_), None)

    # ------------------------------------------------------------ writing
    def upsert(self, item: CatalogItem) -> None:
        """Add the item, or update the row with the same uuid. Tags and
        metadata are replaced by the item's."""
        self.upsert_many([item])

    def upsert_many(self, items: list[CatalogItem]) -> None:
        with self._write() as con:
            for item in items:
                _upsert(con, item)

    def remove(self, uuids: list[str]) -> int:
        """Delete items (and their tags and metadata). Returns how many went."""
        if not uuids:
            return 0
        with self._write() as con:
            ids = [r[0] for u in uuids for r in con.execute(
                "SELECT id FROM items WHERE uuid = ?", (u,))]
            for item_id in ids:
                con.execute("DELETE FROM item_tags WHERE item_id = ?", (item_id,))
                con.execute("DELETE FROM item_metadata WHERE item_id = ?", (item_id,))
                con.execute("DELETE FROM items WHERE id = ?", (item_id,))
        return len(ids)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return "" if value is None else str(value)


def _upsert(con: sqlite3.Connection, item: CatalogItem) -> None:
    row = con.execute("SELECT id FROM items WHERE uuid = ?", (item.uuid,)).fetchone()
    if row is None:
        con.execute(
            "INSERT INTO items (name, color, thumbnail, creation_date, modification_date, "
            "item_type, item_file, item_owns_file, item_data, status, marked_for_deletion, "
            "uuid, parent_id, render_method) "
            "VALUES (?, '', ?, COALESCE(NULLIF(?, ''), datetime('now')), "
            "COALESCE(NULLIF(?, ''), datetime('now')), ?, ?, 0, ?, ?, 0, ?, ?, '')",
            (item.label, item.thumbnail, item.created, item.modified, item.item_type,
             item.file_path, b"", item.status, item.uuid, item.parent_id))
        item_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
    else:
        item_id = row[0]
        con.execute(
            "UPDATE items SET name = ?, thumbnail = ?, item_type = ?, item_file = ?, status = ?, "
            "parent_id = ?, marked_for_deletion = 0, "
            "modification_date = COALESCE(NULLIF(?, ''), datetime('now')) WHERE id = ?",
            (item.label, item.thumbnail, item.item_type, item.file_path, item.status,
             item.parent_id, item.modified, item_id))

    con.execute("DELETE FROM item_tags WHERE item_id = ?", (item_id,))
    for tag in sorted(set(item.tags)):
        con.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                    (item_id, _tag_id(con, tag)))

    con.execute("DELETE FROM item_metadata WHERE item_id = ?", (item_id,))
    for name, value in sorted(item.metadata.items()):
        con.execute("INSERT INTO item_metadata (item_id, metadata_id, type, value) "
                    "VALUES (?, ?, 'string', ?)", (item_id, _metadata_id(con, name), str(value)))


def _tag_id(con: sqlite3.Connection, tag: str) -> int:
    row = con.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()
    if row:
        return row[0]
    return con.execute("INSERT INTO tags (name) VALUES (?)", (tag,)).lastrowid


def _metadata_id(con: sqlite3.Connection, name: str) -> int:
    row = con.execute("SELECT id FROM metadata WHERE name = ?", (name,)).fetchone()
    if row:
        return row[0]
    return con.execute("INSERT INTO metadata (name, class) VALUES (?, 'text')", (name,)).lastrowid
