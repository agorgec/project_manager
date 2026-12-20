"""
publish_all.py  (runs inside Houdini)

Publish All Component Outputs (shelf tool, toolbar/projlauncher.shelf):
lists every Component Output of the scene that publishes (hio.asset_publish),
with its target and next version, lets the artist untick some, then saves
each to disk in turn and reports which asset got which version.

Two outputs aimed at the same asset department in one run are refused
before anything is exported: the second would publish over the first.
A failed export does not stop the others.
"""

from __future__ import annotations

import logging


def rows(nodes) -> list[dict]:
    """One row per publishing Component Output: node, target, next version."""
    from hio import asset_publish
    out = []
    for node in nodes:
        ctx = asset_publish.node_target(node)
        if ctx is None or not asset_publish._managed(node):
            continue
        folder = asset_publish.next_version_dir(
            ctx["export_dir"], asset_publish.next_layer_version(ctx.get("layer_dir")))
        out.append({"node": node, "ctx": ctx, "version": folder.name,
                    "label": f"{ctx['type']}/{ctx['name']}  {ctx['task']}  {folder.name}"
                             f"    ({node.path()})"})
    return out


def duplicates(selected: list[dict]) -> list[str]:
    """Asset departments picked by more than one output, e.g. "veh_Cruiser lookdev"."""
    seen, dupes = {}, []
    for row in selected:
        key = (row["ctx"]["unit"], row["ctx"]["task"])
        if key in seen and f"{key[0]} {key[1]}" not in dupes:
            dupes.append(f"{key[0]} {key[1]}")
        seen.setdefault(key, row)
    return dupes


def component_outputs() -> list:
    import hou
    return [n for n in hou.node("/").allSubChildren()
            if n.type().name().split("::")[0] == "componentoutput"]


def publish(selected: list[dict]) -> list[tuple[dict, str | None, str]]:
    """Save each output to disk in turn. Returns (row, hpr path or None, error)."""
    from hio import asset_publish
    results = []
    for row in selected:
        node = row["node"]
        try:
            node.parm("execute").pressButton()
            path = node.userData(asset_publish.LAST_PUBLISH_KEY) or None
            results.append((row, path, "" if path else "nothing published (see the log)"))
        except Exception as e:
            logging.exception("Publishing %s failed", node.path())
            results.append((row, None, str(e)))
    return results


def report(results) -> str:
    lines = []
    for row, path, error in results:
        ctx = row["ctx"]
        name = f"{ctx['type']}/{ctx['name']} {ctx['task']}"
        lines.append(f"OK    {name}  {row['version']}" if path else f"FAIL  {name}: {error}")
    return "\n".join(lines)


def run() -> None:
    """The shelf tool."""
    import hou
    all_rows = rows(component_outputs())
    if not all_rows:
        hou.ui.displayMessage(
            "No Component Output in this scene publishes.\n\n"
            "Pick a Publish Asset on a Component Output (launcher tasks only).",
            title="Publish All")
        return
    picked = hou.ui.selectFromList(
        [r["label"] for r in all_rows], default_choices=list(range(len(all_rows))),
        message="Publish these Component Outputs (asset, department, next version):",
        title="Publish All", column_header="Component Outputs", width=720, height=360)
    selected = [all_rows[i] for i in picked]
    if not selected:
        return
    dupes = duplicates(selected)
    if dupes:
        hou.ui.displayMessage(
            "More than one Component Output publishes to:\n  " + "\n  ".join(dupes) +
            "\n\nUntick all but one, or change their Publish Asset or Department.",
            severity=hou.severityType.Error, title="Publish All")
        return
    with hou.InterruptableOperation("Publishing Component Outputs", open_interrupt_dialog=True):
        results = publish(selected)
    failed = sum(1 for _r, path, _e in results if not path)
    hou.ui.displayMessage(
        report(results), title="Publish All",
        severity=hou.severityType.Warning if failed else hou.severityType.Message)
