# -----------------------------------------------------------------------------
# Domain Classes
# -----------------------------------------------------------------------------
class Job:
    """Represents a job (project) with a name, FPS, and episodic flag."""

    def __init__(self, name: str, fps: int, episodic: bool = False):
        self.name = name
        self.fps = fps
        self.episodic = episodic

    def __str__(self):
        return f"Job(name={self.name}, fps={self.fps}, episodic={self.episodic})"

    def __repr__(self):
        return f"<Job name={self.name!r} fps={self.fps} episodic={self.episodic}>"


class Episode:
    """Represents an episode inside an episodic job, containing sequences."""

    def __init__(self, name: str):
        self.name = name
        self.sequences: dict[str, Sequence] = {}

    def __str__(self):
        return f"Episode(name={self.name}, sequences={list(self.sequences)})"

    def __repr__(self):
        return f"<Episode name={self.name!r} sequences={list(self.sequences)}>"


class Sequence:
    """Represents a sequence inside an episode or job, containing shots."""

    def __init__(self, name: str):
        self.name = name
        self.shots: dict[str, Shot] = {}

    def __str__(self):
        return f"Sequence(name={self.name}, shots={list(self.shots)})"

    def __repr__(self):
        return f"<Sequence name={self.name!r} shots={list(self.shots)}>"


class Shot:
    """Represents a shot inside a sequence with a frame range."""

    def __init__(self, name: str, frange: tuple[int, int]):
        self.name = name
        self.frange = frange
        self.leaf = True  # marks this as a leaf node

    def __str__(self):
        return f"Shot(name={self.name}, frange={self.frange})"

    def __repr__(self):
        return f"<Shot name={self.name!r} frange={self.frange} leaf={self.leaf}>"


class Asset:
    """Represents a standalone asset with a frame range."""

    def __init__(self, asset_type: str, name: str, frange: tuple[int, int]):
        self.type = asset_type
        self.name = name
        self.frange = frange
        self.leaf = True  # marks this as a leaf node

    def __str__(self):
        return f"Asset(type={self.type}, name={self.name}, frange={self.frange})"

    def __repr__(self):
        return f"<Asset type={self.type!r} name={self.name!r} frange={self.frange} leaf={self.leaf}>"
