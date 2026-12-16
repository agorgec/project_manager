"""Component Output created in a launcher asset task: publish into the asset's
Shot Builder unit (see hio/asset_publish.py). Does nothing outside asset tasks."""
try:
    from hio import asset_publish
    asset_publish.on_created(kwargs["node"])  # noqa: F821 (Houdini provides kwargs)
except Exception:
    import logging
    logging.exception("Could not set up Component Output for asset publishing")
