"""
Command line for the asset library. Run with python3.11libs on PYTHONPATH:

    python -m assetlib sync <job> [--category vehicle]
    python -m assetlib list <job> [text] [--tag hero] [--category vehicle] [--status wip]
    python -m assetlib tag <job> vehicle/truck --add hero ground --remove old
    python -m assetlib info <job> vehicle/truck --status approved --description "..."
    python -m assetlib category <job> furniture
    python -m assetlib sample <folder>
"""

from __future__ import annotations

import argparse
import logging

from assetlib import library
from assetlib.catalog import CatalogError
from assetlib.sample import make_sample_job


def _split_key(key: str) -> tuple[str, str]:
    if "/" not in key:
        raise SystemExit(f"Give the asset as <category>/<name>, not '{key}'.")
    category, name = key.split("/", 1)
    return category, name


def _cmd_sync(args) -> int:
    for r in library.sync(args.job, args.category, args.include_unpublished):
        state = "created" if r.created else "updated"
        print(f"{r.category:<14} {state:<8} {r.written:>3} items, {r.removed} removed  {r.path}")
    return 0


def _cmd_list(args) -> int:
    assets = library.search(library.scan(args.job), " ".join(args.text), tags=args.tag,
                            category=args.category, status=args.status,
                            published_only=args.published)
    for a in assets:
        versions = a.versions_label() or "not published"
        tags = ", ".join(a.tags)
        print(f"{a.key:<28} {a.status:<9} {versions:<36} [{tags}]")
    print(f"{len(assets)} asset(s)")
    return 0


def _cmd_tag(args) -> int:
    category, name = _split_key(args.asset)
    asset = library.set_asset_info(args.job, category, name, tags=args.set,
                                   add_tags=args.add, remove_tags=args.remove)
    print(f"{asset.key}: {', '.join(asset.tags) or '(no tags)'}")
    return 0


def _cmd_info(args) -> int:
    category, name = _split_key(args.asset)
    asset = library.set_asset_info(args.job, category, name, description=args.description,
                                   status=args.status)
    print(f"{asset.key}: {asset.status}  {asset.description}")
    return 0


def _cmd_category(args) -> int:
    path = library.add_category(args.job, args.name)
    print(f"Category '{args.name}': {path}")
    return 0


def _cmd_sample(args) -> int:
    job = make_sample_job(args.folder, args.name)
    print(f"Sample job: {job}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="assetlib", description="Job asset library tools.")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("sync", help="create and refresh the category .db files")
    s.add_argument("job")
    s.add_argument("--category")
    s.add_argument("--include-unpublished", action="store_true",
                   help="also list assets that have no publish yet")
    s.set_defaults(func=_cmd_sync)

    s = sub.add_parser("list", help="list or search assets")
    s.add_argument("job")
    s.add_argument("text", nargs="*")
    s.add_argument("--tag", action="append", default=[])
    s.add_argument("--category")
    s.add_argument("--status", choices=library.STATUSES)
    s.add_argument("--published", action="store_true")
    s.set_defaults(func=_cmd_list)

    s = sub.add_parser("tag", help="change an asset's tags")
    s.add_argument("job")
    s.add_argument("asset", help="<category>/<name>")
    s.add_argument("--set", nargs="*")
    s.add_argument("--add", nargs="*", default=[])
    s.add_argument("--remove", nargs="*", default=[])
    s.set_defaults(func=_cmd_tag)

    s = sub.add_parser("info", help="change an asset's status or description")
    s.add_argument("job")
    s.add_argument("asset", help="<category>/<name>")
    s.add_argument("--status", choices=library.STATUSES)
    s.add_argument("--description")
    s.set_defaults(func=_cmd_info)

    s = sub.add_parser("category", help="add a category and create its .db")
    s.add_argument("job")
    s.add_argument("name")
    s.set_defaults(func=_cmd_category)

    s = sub.add_parser("sample", help="build a sample job with published assets")
    s.add_argument("folder")
    s.add_argument("--name", default="demo")
    s.set_defaults(func=_cmd_sample)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")
    try:
        return args.func(args)
    except (KeyError, ValueError, CatalogError) as e:
        print(f"error: {e}")
        return 1
