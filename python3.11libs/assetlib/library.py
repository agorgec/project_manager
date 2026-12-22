"""
library.py

A job's asset library: what is published, its categories and tags, and the
Asset Catalog .db files that index it. Plain Python (no hou, no Qt), so the
launcher, Houdini and the command line share it.

Where things live:

    <job>/.settings.json
        assets/<category>/<name>       tags, description, status of an asset
        library/tags                   the job's tag vocabulary
    <job>/publish/usd/asset/<unit>/... published department versions and
                                       their .records (read via utils.store)
    <job>/publish/assets/<category>/<category>.db
                                       one Asset Catalog per category

Categories are the launcher's asset types. The publish folder is the truth;
a catalog is an index that ``sync`` rebuilds from it at any time. Each
catalog item points at the asset unit's ``hpr:asset/<unit>/asset.usda``,
which always holds the latest version of every department.

Example:
    from assetlib import library
    report = library.sync(job)                       # create/refresh every .db
    found = library.search(library.scan(job), "truck", tags=["hero"])
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from assetlib.catalog import MANAGED_KEY, Catalog, CatalogItem, item_uuid
from utils import store
from utils.setman import SettingsManager
from utils.usdproject import ASSET_UNIT_TYPE, asset_unit_name

ASSETS_FOLDER = Path("publish") / "assets"
STATUSES = ("wip", "review", "approved")
DEFAULT_STATUS = "wip"
MAX_THUMBNAIL_BYTES = 4 * 1024 * 1024
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]*$")
TAG_RE = re.compile(r"[^a-z0-9_\-]+")


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #

@dataclass
class Asset:
    """One launcher asset as the library sees it."""

    category: str
    name: str
    unit: str
    tags: list[str] = field(default_factory=list)
    description: str = ""
    status: str = DEFAULT_STATUS
    departments: dict[str, store.PublishRecord] = field(default_factory=dict)  # latest real publish per layer
    thumbnail: Path | None = None

    @property
    def key(self) -> str:
        return f"{self.category}/{self.name}"

    @property
    def file_path(self) -> str:
        """What a catalog item references: the unit layer, always latest."""
        return f"hpr:{ASSET_UNIT_TYPE}/{self.unit}/{ASSET_UNIT_TYPE}.usda"

    @property
    def published(self) -> bool:
        return bool(self.departments)

    @property
    def latest(self) -> store.PublishRecord | None:
        """Newest publish of any department."""
        return max(self.departments.values(), key=lambda r: r.time, default=None)

    @property
    def published_at(self) -> str:
        """ISO time of the newest publish ("" if never published)."""
        latest = self.latest
        return latest.time if latest else ""

    def unit_layer(self, job_path) -> Path:
        """The unit layer on disk: <job>/publish/usd/asset/<unit>/asset.usda."""
        return (Path(job_path) / "publish" / "usd" / ASSET_UNIT_TYPE / self.unit
                / f"{ASSET_UNIT_TYPE}.usda")

    def has_unit_layer(self, job_path) -> bool:
        """True once the unit layer has a version. Shot Builder (HPR) layers
        are folders of versions: asset.usda/asset_v001.usda, ..."""
        layer = self.unit_layer(job_path)
        if layer.is_file():
            return True
        try:
            return any(store.VERSION_RE.match(p.name) for p in layer.iterdir() if p.is_file())
        except OSError:
            return False

    def versions_label(self) -> str:
        """e.g. "lookdev v002, model v003"."""
        return ", ".join(f"{Path(layer).stem} {rec.label}"
                         for layer, rec in self.departments.items())


@dataclass
class SyncReport:
    category: str
    path: Path
    created: bool = False
    written: int = 0
    removed: int = 0


# --------------------------------------------------------------------------- #
# Paths and names
# --------------------------------------------------------------------------- #

def catalog_path(job_path, category: str) -> Path:
    """<job>/publish/assets/<category>/<category>.db"""
    return Path(job_path) / ASSETS_FOLDER / category / f"{category}.db"


def catalog_paths(job_path) -> list[Path]:
    """Every category's .db that exists on disk."""
    return [p for p in (catalog_path(job_path, c) for c in categories(job_path)) if p.is_file()]


def normalize_tag(tag: str) -> str:
    """Lowercase, spaces to underscores, only letters, digits, _ and -."""
    tag = re.sub(r"\s+", "_", str(tag).strip().lower())
    return TAG_RE.sub("", tag).strip("_-")


def normalize_tags(tags) -> list[str]:
    return sorted({t for t in (normalize_tag(x) for x in tags or []) if t})


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def _settings(job_path) -> dict:
    return SettingsManager(Path(job_path)).load()


def _asset_types(settings: dict) -> dict[str, dict]:
    return {k: v for k, v in settings.get("assets", {}).items()
            if isinstance(v, dict) and v.get("user_role") == "asset_type"}


def _asset_nodes(type_node: dict) -> dict[str, dict]:
    return {k: v for k, v in type_node.items()
            if isinstance(v, dict) and v.get("user_role") == "asset"}


def categories(job_path, settings: dict | None = None) -> list[str]:
    """The job's asset categories (launcher asset types), sorted."""
    settings = _settings(job_path) if settings is None else settings
    return sorted(_asset_types(settings))


def tag_vocabulary(job_path, settings: dict | None = None) -> list[str]:
    """Every tag known to the job: its vocabulary plus tags in use."""
    settings = _settings(job_path) if settings is None else settings
    known = set(settings.get("library", {}).get("tags", []))
    for type_node in _asset_types(settings).values():
        for node in _asset_nodes(type_node).values():
            known.update(node.get("tags", []))
    return sorted(known)


def add_category(job_path, category: str) -> Path:
    """
    Add an asset category (launcher asset type) and create its empty catalog.
    Adding one that exists only makes sure its catalog is there.

    Returns:
        Path: The category's .db.
    """
    category = category.strip().lower()
    if not NAME_RE.match(category):
        raise ValueError(f"'{category}' is not a valid category name "
                         "(letters, digits, _ and -, starting with a letter or digit).")
    from utils.projcontrol import RESERVED_NAMES
    if category in RESERVED_NAMES:
        raise ValueError(f"'{category}' is a word the launcher uses itself; pick another name.")
    with SettingsManager(Path(job_path)).locked() as settings:
        settings.setdefault("assets", {}).setdefault(category, {"user_role": "asset_type"})
    path = catalog_path(job_path, category)
    Catalog(path).create()
    return path


def set_asset_info(job_path, category: str, name: str, *, tags=None, add_tags=None,
                   remove_tags=None, description: str | None = None,
                   status: str | None = None, sync_catalog: bool = True) -> Asset:
    """
    Change an asset's tags, description or status in .settings.json, add new
    tags to the job's vocabulary, then refresh its catalog item.

    `tags` replaces the asset's tags; `add_tags` / `remove_tags` edit them.
    """
    if status is not None and status not in STATUSES:
        raise ValueError(f"Status must be one of {', '.join(STATUSES)}.")
    with SettingsManager(Path(job_path)).locked() as settings:
        type_node = _asset_types(settings).get(category)
        node = _asset_nodes(type_node).get(name) if type_node else None
        if node is None:
            raise KeyError(f"No asset '{category}/{name}' in this job.")
        current = set(node.get("tags", []))
        if tags is not None:
            current = set(normalize_tags(tags))
        current |= set(normalize_tags(add_tags))
        current -= set(normalize_tags(remove_tags))
        node["tags"] = sorted(current)
        if description is not None:
            node["description"] = description.strip()
        if status is not None:
            node["status"] = status
        library = settings.setdefault("library", {})
        library["tags"] = sorted(set(library.get("tags", [])) | current)
    asset = _asset(job_path, category, name, node)
    if sync_catalog:
        write_assets(job_path, category, [asset])
    return asset


def rename_tag(job_path, old: str, new: str) -> list[Asset]:
    """
    Rename a tag on every asset and in the vocabulary (merging it into `new`
    if that exists), then refresh the catalogs. Returns the changed assets.
    """
    old, new = normalize_tag(old), normalize_tag(new)
    if not old or not new:
        raise ValueError("Tags cannot be empty.")
    return _edit_tag(job_path, old, new)


def delete_tag(job_path, tag: str) -> list[Asset]:
    """Remove a tag from every asset and from the vocabulary."""
    tag = normalize_tag(tag)
    if not tag:
        raise ValueError("Tags cannot be empty.")
    return _edit_tag(job_path, tag, None)


def _edit_tag(job_path, old: str, new: str | None) -> list[Asset]:
    changed: list[tuple[str, str, dict]] = []
    with SettingsManager(Path(job_path)).locked() as settings:
        for cat, type_node in _asset_types(settings).items():
            for name, node in _asset_nodes(type_node).items():
                tags = set(node.get("tags", []))
                if old not in tags:
                    continue
                tags.discard(old)
                if new:
                    tags.add(new)
                node["tags"] = sorted(tags)
                changed.append((cat, name, node))
        lib = settings.setdefault("library", {})
        vocab = set(lib.get("tags", [])) - {old}
        if new:
            vocab.add(new)
        lib["tags"] = sorted(vocab)
    assets = [_asset(job_path, cat, name, node) for cat, name, node in changed]
    for cat in sorted({a.category for a in assets}):
        write_assets(job_path, cat, [a for a in assets if a.category == cat and a.published])
    return assets


# --------------------------------------------------------------------------- #
# Scanning
# --------------------------------------------------------------------------- #

def _asset(job_path, category: str, name: str, node: dict) -> Asset:
    unit = asset_unit_name(category, name)
    departments: dict[str, store.PublishRecord] = {}
    unit_layer = f"{ASSET_UNIT_TYPE}.usda"
    for layer, records in store.unit_publishes(job_path, ASSET_UNIT_TYPE, unit).items():
        if layer == unit_layer:
            continue
        real = [r for r in records if not (r.empty or r.structural)]
        if real:
            departments[layer] = real[0]
    snapshots = sorted(((r.time, store.thumbnail_of(r.file)) for r in departments.values()),
                       key=lambda x: x[0], reverse=True)
    thumbnail = next((p for _t, p in snapshots if p), None)
    status = node.get("status", DEFAULT_STATUS)
    return Asset(category=category, name=name, unit=unit,
                 tags=normalize_tags(node.get("tags", [])),
                 description=node.get("description", ""),
                 status=status if status in STATUSES else DEFAULT_STATUS,
                 departments=departments, thumbnail=thumbnail)


def scan(job_path, category: str | None = None) -> list[Asset]:
    """Every asset of the job (or of one category), sorted by category and name."""
    settings = _settings(job_path)
    found = []
    for cat, type_node in sorted(_asset_types(settings).items()):
        if category is not None and cat != category:
            continue
        for name, node in sorted(_asset_nodes(type_node).items()):
            found.append(_asset(job_path, cat, name, node))
    return found


def asset(job_path, category: str, name: str) -> Asset:
    """One asset by category and name. Raises KeyError if the job has none."""
    type_node = _asset_types(_settings(job_path)).get(category)
    node = _asset_nodes(type_node).get(name) if type_node else None
    if node is None:
        raise KeyError(f"No asset '{category}/{name}' in this job.")
    return _asset(job_path, category, name, node)


def search(assets: list[Asset], text: str = "", tags=(), category: str | None = None,
           status: str | None = None, published_only: bool = False) -> list[Asset]:
    """
    Filter assets. Every word of `text` must appear in the name, unit,
    category, description or a tag; every tag in `tags` must be on the asset.
    """
    words = text.lower().split()
    wanted = set(normalize_tags(tags))
    out = []
    for a in assets:
        if category and a.category != category:
            continue
        if status and a.status != status:
            continue
        if published_only and not a.published:
            continue
        if not wanted <= set(a.tags):
            continue
        haystack = " ".join([a.name, a.unit, a.category, a.description, *a.tags]).lower()
        if all(w in haystack for w in words):
            out.append(a)
    return out


# --------------------------------------------------------------------------- #
# Catalogs
# --------------------------------------------------------------------------- #

def _thumbnail_bytes(path: Path | None) -> bytes:
    if path is None:
        return b""
    try:
        if path.stat().st_size > MAX_THUMBNAIL_BYTES:
            logging.warning("Thumbnail too large for the catalog, skipped: %s", path)
            return b""
        return path.read_bytes()
    except OSError:
        return b""


def to_item(asset: Asset) -> CatalogItem:
    """The catalog row of an asset."""
    latest = asset.latest
    metadata = {
        MANAGED_KEY: asset.key,
        "category": asset.category,
        "unit": asset.unit,
        "status": asset.status,
        "description": asset.description,
        "versions": asset.versions_label(),
        "published_by": latest.user if latest else "",
        "published_at": latest.time if latest else "",
    }
    return CatalogItem(uuid=item_uuid(asset.key), label=asset.name, file_path=asset.file_path,
                       thumbnail=_thumbnail_bytes(asset.thumbnail), tags=list(asset.tags),
                       metadata=metadata)


def write_assets(job_path, category: str, assets: list[Asset]) -> int:
    """Add or update these assets' items in the category's catalog."""
    cat = Catalog(catalog_path(job_path, category))
    cat.create()
    cat.upsert_many([to_item(a) for a in assets])
    return len(assets)


def sync(job_path, category: str | None = None, include_unpublished: bool = False) -> list[SyncReport]:
    """
    Bring the catalogs in line with the publish folder: create missing .db
    files, add or update every published asset, and remove items of assets
    that are gone (or no longer published). Items added by hand in Houdini
    are left alone.
    """
    reports = []
    all_assets = scan(job_path, category)
    for cat_name in categories(job_path):
        if category is not None and cat_name != category:
            continue
        path = catalog_path(job_path, cat_name)
        cat = Catalog(path)
        report = SyncReport(cat_name, path, created=cat.create())
        assets = [a for a in all_assets if a.category == cat_name
                  and (a.published or include_unpublished)]
        cat.upsert_many([to_item(a) for a in assets])
        report.written = len(assets)
        keep = {a.key for a in assets}
        stale = [i.uuid for i in cat.items() if i.managed and i.key not in keep]
        report.removed = cat.remove(stale)
        reports.append(report)
        logging.info("Catalog %s: %d written, %d removed", path, report.written, report.removed)
    return reports
