"""Shot Output created in a launcher task: write a publish record next to
every layer version it publishes (see hio/publish_record.py). Does nothing
outside launcher tasks."""
try:
    from hio import publish_record
    publish_record.on_created(kwargs["node"])  # noqa: F821 (Houdini provides kwargs)
except Exception:
    import logging
    logging.exception("Could not set up Shot Output for publish records")
