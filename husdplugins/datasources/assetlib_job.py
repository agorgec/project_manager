"""
Asset Catalog data source for a whole job: every category's .db at once.

Houdini's stock Asset Catalog and Paint Instances show one .db at a time. This
data source answers for all of a job's catalogs together, so every category
is in one list:

    hou.AssetGalleryDataSource("assetlib:/path/to/job")

Items are the category catalogs' own items (their ids are unique uuids), and
every call is passed on to the .db the item lives in, so tags, stars and
colours set in Houdini are saved in that category's .db. New items can't be
added here: publish them, or add them to a category's .db directly.

Houdini loads this module from husdplugins/datasources on HOUDINI_PATH (the
launcher puts its folder first). Note: Houdini 22.0.466 does not keep a
Python (or .db) source set with hou.ui.setSharedAssetGalleryDataSource, so
hio/library_panel.py passes each asset's category .db to Paint Instances
directly; this source is for scripts and the Asset Catalog pane.
"""

import logging

import hou
import husd.datasource

PREFIX = "assetlib:"


class JobLibraryDataSource(husd.datasource.DataSource):
    def __init__(self, source_identifier, args):
        super().__init__(source_identifier, args)
        self._job = source_identifier[len(PREFIX):]
        self._sources = {}           # category -> hou.AssetGalleryDataSource
        self._owner = {}             # item id -> hou.AssetGalleryDataSource
        try:
            from assetlib import library
            for category in library.categories(self._job):
                path = library.catalog_path(self._job, category)
                if path.is_file():
                    source = hou.AssetGalleryDataSource(str(path))
                    if source.isValid():
                        self._sources[category] = source
        except Exception:
            logging.exception("Asset library: cannot open the catalogs of %s", self._job)
        self._index()

    def _index(self):
        self._owner = {}
        for source in self._sources.values():
            for item_id in source.itemIds():
                self._owner[item_id] = source

    def _src(self, item_id):
        source = self._owner.get(item_id)
        if source is None:
            self._index()                     # an item added since we last looked
            source = self._owner.get(item_id)
        return source

    def _call(self, item_id, method, *args, default=None):
        source = self._src(item_id)
        if source is None:
            return default
        try:
            return getattr(source, method)(item_id, *args)
        except Exception:
            logging.debug("Asset library: %s(%s) failed", method, item_id, exc_info=True)
            return default

    # ----------------------------------------------------------- identity
    @staticmethod
    def canHandle(source_identifier):
        return str(source_identifier).startswith(PREFIX)

    def isValid(self):
        return bool(self._job)

    def isReadOnly(self):
        return False

    def isItemReadOnly(self, item_id):
        return self._src(item_id) is None

    def infoHtml(self):
        categories = ", ".join(sorted(self._sources)) or "none yet"
        return ("<html><body><p align='center'>Asset library of {}<br>Categories: {}"
                "</p></body></html>").format(self._job, categories)

    # ----------------------------------------------------------- items
    def itemIds(self):
        self._index()
        return list(self._owner)

    def updatedItemIds(self):
        ids = []
        for source in self._sources.values():
            try:
                ids += list(source.updatedItemIds())
            except Exception:
                pass
        return ids

    def childItemIds(self, item_id):
        if not item_id:
            return [i for i in self._owner if not self.parentId(i)]
        return list(self._call(item_id, "childItemIds", default=()) or ())

    def sourceTypeName(self, item_id):
        # The item's own source type: Houdini picks the asset class that
        # builds prototypes (Paint Instances) by this name
        return self._call(item_id, "sourceTypeName", default="sidefx_usd_database_source")

    def typeName(self, item_id):
        return self._call(item_id, "typeName", default="asset")

    def renderMethod(self, item_id):
        return ""

    def label(self, item_id):
        return self._call(item_id, "label", default="")

    def thumbnail(self, item_id):
        return self._call(item_id, "thumbnail", default=b"")

    def creationDate(self, item_id):
        return self._call(item_id, "creationDate", default=0)

    def modificationDate(self, item_id):
        return self._call(item_id, "modificationDate", default=0)

    def isStarred(self, item_id):
        return self._call(item_id, "isStarred", default=False)

    def colorTag(self, item_id):
        return self._call(item_id, "colorTag", default="")

    def tags(self, item_id):
        if not item_id:
            found = set()
            for source in self._sources.values():
                for i in source.itemIds():
                    found.update(source.tags(i))
            return sorted(found)
        return list(self._call(item_id, "tags", default=()) or ())

    def metadata(self, item_id):
        return self._call(item_id, "metadata", default={}) or {}

    def filePath(self, item_id):
        return self._call(item_id, "filePath", default="")

    def ownsFile(self, item_id):
        return False

    def blindData(self, item_id):
        return self._call(item_id, "blindData", default=b"")

    def status(self, item_id):
        return self._call(item_id, "status", default="")

    def parentId(self, item_id):
        return self._call(item_id, "parentId", default="")

    def prepareItemForUse(self, item_id):
        return self._call(item_id, "prepareItemForUse", default="")

    # ----------------------------------------------------------- writes
    def setLabel(self, item_id, label):
        return self._call(item_id, "setLabel", label, default=False)

    def setThumbnail(self, item_id, thumbnail):
        return self._call(item_id, "setThumbnail", thumbnail, default=False)

    def setIsStarred(self, item_id, isstarred):
        return self._call(item_id, "setIsStarred", isstarred, default=False)

    def setColorTag(self, item_id, color_tag):
        return self._call(item_id, "setColorTag", color_tag, default=False)

    def setMetadata(self, item_id, metadata):
        return self._call(item_id, "setMetadata", metadata, default=False)

    def addTag(self, item_id, tag):
        return self._call(item_id, "addTag", tag, default=False)

    def removeTag(self, item_id, tag):
        return self._call(item_id, "removeTag", tag, default=False)

    def markItemsForDeletion(self, item_ids):
        done = False
        for item_id in item_ids:
            source = self._src(item_id)
            if source is not None:
                done = source.markItemsForDeletion([item_id]) or done
        return done

    def unmarkItemsForDeletion(self, item_ids):
        done = False
        for item_id in item_ids:
            source = self._src(item_id)
            if source is not None:
                done = source.unmarkItemsForDeletion([item_id]) or done
        return done

    def addItem(self, *args, **kwargs):
        return ""                          # publish instead (see module docstring)


def registerDataSources(manager):
    manager.registerDataSource("Project Launcher Asset Library", JobLibraryDataSource)
