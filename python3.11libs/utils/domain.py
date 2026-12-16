"""
domain.py

This module defines the core domain classes used to represent projects,
episodes, sequences, shots, and assets in a production pipeline.

Classes:
--------
- Job: Represents a project (job) with FPS and episodic flag.
- Episode: Represents an episode within an episodic job, containing sequences.
- Sequence: Represents a sequence inside an episode or job, containing shots.
- Shot: Represents a single shot with a frame range.
- Asset: Represents a standalone asset with a frame range.
- Set: Represents a set (location) that sequences and shots link.

These classes serve as lightweight containers for organizing and managing
hierarchical project data. They also provide readable `__str__` and
`__repr__` methods for debugging and logging.
"""


# -----------------------------------------------------------------------------
# Domain Classes
# -----------------------------------------------------------------------------
class Job:
    """Represents a project (job) with a name, frames per second, episodic flag
    and USD stage units (up axis, meters per unit)."""

    def __init__(
        self,
        name: str,
        fps: int,
        episodic: bool = False,
        up_axis: str = "Y",
        meters_per_unit: float = 1.0,
    ):
        """
        Initialize a Job.

        Args:
            name (str): The name of the job.
            fps (int): Frames per second for the job.
            episodic (bool): Whether this job contains episodes (default: False).
            up_axis (str): USD stage up axis, "Y" or "Z" (default: "Y").
            meters_per_unit (float): USD metersPerUnit, 1 = metres,
                0.01 = centimetres (default: 1.0).
        """
        self.name = name
        self.fps = fps
        self.episodic = episodic
        self.up_axis = up_axis
        self.meters_per_unit = meters_per_unit

    def __str__(self):
        return (
            f"Job(name={self.name}, fps={self.fps}, episodic={self.episodic}, "
            f"up_axis={self.up_axis}, meters_per_unit={self.meters_per_unit})"
        )

    def __repr__(self):
        return (
            f"<Job name={self.name!r} fps={self.fps} episodic={self.episodic} "
            f"up_axis={self.up_axis!r} meters_per_unit={self.meters_per_unit}>"
        )


class Episode:
    """Represents an episode inside an episodic job, containing sequences."""

    def __init__(self, name: str):
        """
        Initialize an Episode.

        Args:
            name (str): The name of the episode.
        """
        self.name = name
        self.sequences: dict[str, Sequence] = {}

    def __str__(self):
        return f"Episode(name={self.name}, sequences={list(self.sequences)})"

    def __repr__(self):
        return f"<Episode name={self.name!r} sequences={list(self.sequences)}>"


class Sequence:
    """Represents a sequence inside an episode or job, containing shots."""

    def __init__(self, name: str, set_name: str | None = None):
        """
        Initialize a Sequence.

        Args:
            name (str): The name of the sequence.
            set_name (str | None): Set its shots use (Shot Builder set
                unit), or None.
        """
        self.name = name
        self.set_name = set_name
        self.shots: dict[str, Shot] = {}

    def __str__(self):
        return f"Sequence(name={self.name}, shots={list(self.shots)})"

    def __repr__(self):
        return f"<Sequence name={self.name!r} shots={list(self.shots)}>"


class Shot:
    """Represents a shot inside a sequence, defined by a frame range."""

    def __init__(self, name: str, frange: tuple[int, int], set_name: str | None = None):
        """
        Initialize a Shot.

        Args:
            name (str): The name of the shot.
            frange (tuple[int, int]): Start and end frame numbers.
            set_name (str | None): Set for this shot only, on top of its
                sequence's; None to use the sequence's.
        """
        self.name = name
        self.frange = frange
        self.set_name = set_name
        self.leaf = True  # marks this as a leaf node in the hierarchy

    def __str__(self):
        return f"Shot(name={self.name}, frange={self.frange})"

    def __repr__(self):
        return f"<Shot name={self.name!r} frange={self.frange} leaf={self.leaf}>"


class Asset:
    """Represents a standalone asset, defined by type, name, and frame range."""

    def __init__(self, asset_type: str, name: str, frange: tuple[int, int]):
        """
        Initialize an Asset.

        Args:
            asset_type (str): The type/category of the asset (e.g., 'character').
            name (str): The name of the asset.
            frange (tuple[int, int]): Start and end frame numbers.
        """
        self.type = asset_type
        self.name = name
        self.frange = frange
        self.leaf = True  # marks this as a leaf node in the hierarchy

    def __str__(self):
        return f"Asset(type={self.type}, name={self.name}, frange={self.frange})"

    def __repr__(self):
        return (
            f"<Asset type={self.type!r} name={self.name!r} "
            f"frange={self.frange} leaf={self.leaf}>"
        )


class Set:
    """Represents a set: a location shots happen in (e.g. "forest_clearing"),
    assembled from published assets. Becomes a Shot Builder set unit."""

    def __init__(self, name: str):
        """
        Initialize a Set.

        Args:
            name (str): The name of the set.
        """
        self.name = name
        self.leaf = True  # marks this as a leaf node in the hierarchy

    def __str__(self):
        return f"Set(name={self.name})"

    def __repr__(self):
        return f"<Set name={self.name!r}>"
