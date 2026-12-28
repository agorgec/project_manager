# Project Launcher: features

The launcher (PyQt6) creates and browses jobs, opens Houdini on a task with the
right environment, and connects jobs to Houdini's Shot Builder for USD
publishing. HIO is the save/load panel inside Houdini. This page lists what
each part does.

## Jobs

- **New job** with name, fps, episodic or not, **up axis** (Y/Z) and **meters per
  unit**. Up axis and meters per unit are written into every USD layer the
  launcher creates and passed to Houdini as `UP_AXIS` / `METERS_PER_UNIT`.
- **Episodic jobs**: episodes are a folder level only (no Shot Builder unit);
  sequences and shots live under `episodes/<EP>/`.
- **Shots, sequences, assets and sets** are created from dialogs, with frame
  ranges per shot. Assets are grouped by type (vehicle, character,
  environment, prop…). Shots can be linked to a set.
- **Omit** archives folders to `<job>/_archive/<timestamp>_<user>/` instead of
  deleting them; names are validated (no `..`, slashes or spaces, none of the
  words the settings use such as `set` or `leaf`; asset names start with a letter,
  as USD needs).
- Settings live in `<job>/.settings.json`, written under a file lock, so two
  launchers or Houdini sessions don't overwrite each other's changes.

## Job folders

A new job gets this layout; only the work tree is made per shot, asset and
set. Caches, renders and publishes are made per Shot Builder unit by the
tools that write them.

```text
<job>/
  _pipeline/   job config: OCIO, scripts, tool overrides
  io/in/       everything received: YYYYMMDD_<from>/
  io/out/      everything sent: YYYYMMDD_<to>_<review|final>/
  ref/  editorial/  plates/<seq>/<shot>/  tmp/
  assets/<type>/<asset>/<task>/houdini/<branch>/
  sets/<set>/<task>/houdini/<branch>/
  sequences/<seq>/[<shot>/]<task>/houdini/<branch>/   (episodes/<ep>/... if episodic)
  publish/usd/      Shot Builder
  publish/assets/   Component Builder + <category>.db catalogs
  render/<unit type>/<unit>/<task>/v###/
  cache/<unit type>/<unit>/<task>/
```

- Houdini gets the task's shared cache folder as `$JOB_CACHE` (e.g.
  `<job>/cache/shot/sq010_sh0010/fx`); use it as File Cache's Base Directory.
  Each branch also has `geo/` for the artist's own caches.
- Jobs made before this layout keep their old `cache/`, `renders/` and
  `publish/<seq>` mirror folders; nothing is moved.

## Shot Builder integration

- Every job gets a Shot Builder config at `publish/usd/project.json`, kept in
  sync with the launcher's settings (older jobs are upgraded on launch).
- **Units** (`<type>/<name>`):
  - `shot/<seq>_<shot>` (episodic: `EP01_SQ01_sh01`)
  - `seq/<seq>`
  - `asset/<prefix>_<name>` (vehicle → `veh`, character → `char`,
    environment → `env`, prop → `prop`)
  - `set/<name>`
- Each unit has a **unit layer** (`shot.usda`, `seq.usda`, `asset.usda`,
  `set.usda`) that sublayers the latest version of each department layer
  (strongest first, e.g. lookdev over cfx/fx/rig over model for assets) plus
  its links: **shot → sequence → set**, so a shot inherits its sequence's and
  its set's layout.
- Missing units and department layers are created when Houdini starts from the
  launcher. Each department layer gets an **empty starter v001** so Shot
  Builder can target it; real publishes start at v002. An asset made in the
  launcher while Houdini is open gets its unit on its first publish.
- Sequences without shots work: the Shot Builder context falls back to the
  sequence unit (`seq/<SEQ>`).

## Houdini sessions started from the launcher

- Opened through tmux + fish (`houdini_env`), optionally on a given hip.
- Environment: `PROJECT_PATH`, `SHOT_PATH`, `HOUDINI_SHOTBUILDER_PROJECT_PATH`,
  `HOUDINI_PATH` (this repo), `UP_AXIS`, `METERS_PER_UNIT`, `TASK_LEVEL`,
  `SHOT`, `SEQ`, `FSTART`, `FEND`, `FPS`, `BRANCH`, `HIP_TO_OPEN`, and for
  asset tasks `ASSET_NAME`, `ASSET_TYPE`, `ASSET_EXPORT_DIR`.
- **Manual cook mode** by default, kept after every hip load and File > New
  (like HIO's load).
- **Shot follow**: picking a shot in Shot Builder updates `$SHOT`, `$SEQ`,
  `$FSTART`, `$FEND` and the playbar range.
- **Playbar matches the stage**: the Scene Viewer's "Match playbar range to
  stage" is turned on as soon as a viewer shows LOPs.
- Missing task folders of older sequences, sets and assets are created on
  launch.

## Publishing

- **Shot Output** nodes get render paths for the task and, for multi-shot, a
  shots pattern of `shot/<SEQ>_*` (only the sequence's shots, not the
  sequence unit itself). With a similarly named sequence in the job its shots
  are taken out again, e.g. `shot/sq01_* ^shot/sq01_B_*`.
- **Sequence workflow**: work in a sequence task and publish into its shots
  with multi-shot.
- **Component Output** (asset tasks) exports to
  `publish/assets/<type>/<name>/<task>/component/vNNN/`, numbered like the
  department layer version it publishes (`component/v004` is `lookdev v004`;
  the layer's v001 is the launcher's empty placeholder, so exports start at v002).
- **Publish records**: every publish writes `.records/<layer>_vNNN.json`
  (user, task, hip, comment, Houdini version, node) and a viewport
  **snapshot** `.records/<layer>_vNNN.png` (one flipbook per publish, copied to
  each layer of a multi-shot publish).
- **Publish guard**: before publishing, Houdini asks for confirmation when the
  target units or department layer don't match the scene's task (e.g. a shot
  hip publishing into another shot, or an fx scene writing the lighting
  layer). A sequence task publishing to its own shots is allowed.
- **Retract / Restore**: a wrong version can be retracted from the launcher
  (right-click in Publishes or Activity, with a reason). It is moved, with its
  record and snapshot, to `publish/usd/.retracted/<date>/…`, so the previous
  version becomes latest again. Restore moves it back. The empty starter, unit
  layers and a layer's only version can't be retracted.

## Launcher UI

- Dark theme with bundled **Space Grotesk / Space Mono** fonts (OFL).
- Left panel tabs **SHOTS | ASSETS | SETS | ACTIVITY**, search, icons, frame
  ranges and counts, and a compact **+** button for new items. Names use the
  full width, with the full name in a tooltip.
- **Task panel**: breadcrumb, tags (type, frame range, fps), thumbnail of the
  latest hip, tasks with latest version / branch / date / user, and
  "Open latest" / "New scene" / "Open folder".
- **HIP VERSIONS** and **PUBLISHES** tabs:
  - Publishes lists only layers with real publishes, latest first with older
    versions underneath; empty layers are folded into one "Not published yet"
    line; the unit layer opens in usdview from the right-click menu.
  - A layer's first real publish is labelled "v002 · first publish".
  - Retracted versions show struck through, with Restore.
  - **Mismatch warning** (⚠): publishes made from another unit's task.
  - Image previews of snapshots on hover.
- **ACTIVITY**: latest publishes across the job.
- **Auto-refresh**: every 5 s while the window is active, every 15 s while it
  is only visible (next to Houdini) and when it becomes active. Publishes, HIO
  saves, and items made, changed or omitted outside this launcher appear,
  in the project tree too; new activity rows light up for 8 s and the status bar
  names the new publish (not the empty starters). Selection, folded rows,
  search and scroll are kept. It waits while a menu or dialog is open. **⟳** next to the
  PROJECT picker, or F5, reads everything again right away, new projects included.
- **Favourite projects**: ★ next to the PROJECT picker or right-click in the
  dropdown; favourites are listed first. Stored per user in
  `~/.config/proj_launcher/user_settings.json` (by folder path). The picker
  filters as you type (anywhere in the name).
- **Wayland / fractional scaling fixes**: popups stay opaque, and views repaint
  fully to avoid redraw trails at non-integer scales.

## HIO (inside Houdini)

- Saves `<shot>_<branch>_<task>_<user>_vN.hiplc` in
  `<task>/houdini/<branch>/hip/`, versions with comments in the job settings.
  The next number also counts the hips on disk, so a save never replaces one.
- **Browse vs. save**: clicking in the tree only browses. Saving into another
  task asks first, and only within the same kind (asset → asset, set → set,
  shot ↔ sequence). Saving or loading moves the environment, the Shot Builder
  context and the playbar to that task.
- **Loading** asks about unsaved changes, also in a scene never saved, and moves
  the session to the loaded hip's task and branch even when it loads with warnings.
- Panel: header with breadcrumb and tags, SHOTS/ASSETS/SETS tabs, search,
  home task marked, "browsing" banner with "Back to my task", flat versions
  table (version, comment, user, date, time), the open hip marked ●,
  double-click to load, "Load crash" when a crash file exists.
- **Thumbnails**: each HIO save (and Ctrl+S on a HIO hip) saves a
  viewport image as `<hip>.png` (640 pixels on its longest side, in the
  camera's aspect ratio), taken from the viewer under the mouse or one
  that is showing; blank images are discarded. Shown whole in the launcher and in
  HIO's tooltips.

## Asset library (`assetlib`)

- **One Asset Catalog `.db` per category** (launcher asset type):
  `publish/assets/<category>/<category>.db`, in the schema Houdini 22 writes,
  so the stock Asset Catalog and Paint Instances open it. Plain Python writes it;
  no Houdini needed.
- Each item points at the asset unit's `hpr:asset/<unit>/asset.usda` (always
  the latest of every department), with the newest publish snapshot as its
  thumbnail, its tags, and metadata (unit, status, description, versions,
  published by/at).
- The publish folder is the truth: `sync` rebuilds the catalogs from it, adds
  and updates items, and removes items of assets that are gone. Items added
  by hand in Houdini are left alone.
- Tags, description and status of an asset live on its entry in
  `.settings.json`; the job's tag vocabulary in `library/tags`. Tags are
  lowercased with spaces turned into `_`.
- **Publish fields**: a Component Output in an asset task gets Library
  Category (the asset's type, read only), Tags (menu of the job's tags),
  Description and Status under Publish Comment, filled from the asset's
  current values. A publish saves the ones changed on the node to `.settings.json`
  (an older hip doesn't undo edits made in the Library) and the resulting values to the publish
  record, and updates the asset's item in its category's `.db`. The record's
  snapshot is Component Output's rendered thumbnail when there is one.
- **Several assets from one scene**: every Component Output in a launcher task
  has Publish Asset (the job's assets) and Department fields (`hio/asset_target.py`). In an asset task they start on the
  task's asset and department; elsewhere they start empty and the node
  publishes nothing until an asset is picked. Each output exports, versions and
  publishes to its own asset. Component Outputs made before keep publishing to
  their task's asset. **Publish All** (Project Launcher shelf,
  `hio/publish_all.py`) lists the scene's publishing outputs with their target
  and next version, refuses two outputs on the same asset department, saves
  them in turn and reports the versions.
- **Custom Multi Asset** (toggle above Publish Asset): the asset is named after
  the Root Prim (`/chair` -> `chair`) in the Category field shown with it, so a PDG
  network can drive both with work item attributes (Root Prim `` /`@name` ``,
  Category `` `@category` ``) and publish many assets from one Component
  Builder. A missing asset is created at publish time, without dialogs, as
  **publish only**: it is in the settings (marked `publish_only`), its
  Library category and its Shot Builder unit, but gets no work folders. The
  launcher's ASSETS tab lists it greyed, marked "published", with its publishes
  and no tasks. Making it later with the launcher's New Asset turns it into a
  normal launcher asset with its task folders. The Root Prim is left as the
  artist set it; a name that isn't a valid asset name fails the export. Library
  fields edited on the node only fill in what an asset doesn't have yet.
- **Asset thumbnail from the second input** (`hio/component_thumbnail.py`): a
  new Component Output in an asset task has its Thumbnail tab set to Render
  (Karma), Camera and Scene: Second Input, 512 x 512. Wire a lookdev scene
  (camera, lights, backdrop) into its second input; on export the asset is
  rendered with husk through Second Input > Camera (or the scene's first
  camera when empty) to `component/vNNN/thumbnail.png`, which becomes the
  publish snapshot and the library thumbnail. With no second input or no
  camera, the viewport snapshot is used as before. Component Output's own
  Generate Thumbnail button is not used: in Render mode it only renders the
  camera `/__HoudiniThumbnailCamera__`.
  With Arnold as the render delegate and no Arnold licence, the thumbnail
  renders with a watermark instead of aborting (abort_on_license_fail is
  turned off for the thumbnail render only).
- **Browser** (`assetlib/browser.py`), one widget for Houdini (PySide6) and
  the launcher (PyQt6; `assetlib/qt.py` picks the binding): categories with
  counts, asset cards (snapshot, status, latest version, departments, age),
  search, tag chips with counts (click to filter, AND), status filter, sort
  (category, name, newest publish, status), thumbnail size slider (F5
  rescans, Ctrl+F searches), details with tags, each department's latest
  version, the `hpr:` path, and **Edit details** (tags, description, status).
  **Sync catalogs** rebuilds the `.db` files. Assets drag out as their `hpr:` paths;
  dropped on a Houdini viewport or network editor (from the panel or the launcher)
  they become Asset Reference LOPs (`scripts/externaldragdrop.py`, `hio/library_drop.py`).
- **Asset Library panel** (Houdini: New Pane Tab > Asset Library). Actions:
  **Add to Paint Instances** (double click; prototypes of the selected Paint
  Instances LOP, or a new one after the selected LOP; Houdini 22 has no
  Layout LOP), **Reference into stage** (Asset Reference LOP on
  `hpr:asset/<unit>/asset.usda`), **Copy path**.
- **Launcher LIBRARY view** (top bar: PROJECTS | LIBRARY): the same browser
  for the open project. Actions: **Open in usdview** (double click; the unit
  layer), **Go to asset** (its tasks in the ASSETS tab), **Open folder**,
  **Copy path**. **+** next to CATEGORIES adds a category (asset type and its
  `.db`); right-click a tag chip to rename or delete it on every asset.
  New assets of a new type get their category `.db` when created. The view
  refreshes with the launcher's live updates.
- `husdplugins/datasources/assetlib_job.py` serves every category `.db` of a
  job as one Asset Catalog data source (`assetlib:<job>`). Houdini 22.0.466
  does not keep it (or any .db) as the shared catalog source, so the panel
  passes each asset's own category `.db` to Paint Instances instead.
- Command line (`PYTHONPATH=python3.11libs`): `python -m assetlib sync <job>`,
  `list <job> [text] --tag hero`, `tag <job> vehicle/truck --add ground`,
  `info <job> prop/chair --status approved`, `category <job> furniture`,
  `sample <folder>` (a fake job to try it on).

## Known limits

- Shot Builder is beta in Houdini 22; layouts and APIs may change.
- Version numbers of department layers start at v002 (v001 is the starter).
- Multi-shot publishes take one snapshot and copy it to every shot.
- Sequence units have no fx/anim/cfx layers and no frame range of their own.
- `isDeprecated` (Shot Builder) marks a whole unit, not a version; use Retract
  for a bad version.

## Tests

`tests/` (pytest): settings and folder safety (`test_projcontrol.py`), Shot
Builder config and units (`test_usdproject.py`), HIO frame range
(`test_hio_range.py`), asset library (`test_assetlib.py`, `test_library_ui.py`; the widget
tests need PySide6 and run offscreen).
