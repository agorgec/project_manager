"""Files dropped on Houdini: asset library assets (dragged from the Asset
Library panel or the launcher) become Asset Reference LOPs
(hio/library_drop.py); anything else goes to Houdini's own handler."""

import logging
import os


def _houdini_handler():
    """$HFS's externaldragdrop.dropAccept, which this file shadows."""
    import importlib.util
    path = os.path.join(os.environ.get("HFS", ""), "houdini", "scripts", "externaldragdrop.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("_hfs_externaldragdrop", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, "dropAccept", None)


def dropAccept(files):
    try:
        from hio import library_drop
        if library_drop.drop(files):
            return True
    except Exception:
        logging.exception("Could not drop %s", files)
    try:
        handler = _houdini_handler()
    except Exception:
        logging.exception("Houdini's drop handler failed to load")
        return False
    return bool(handler(files)) if handler else False
