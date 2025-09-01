"""
filesystem_manager.py

This module provides the `FilesystemManager` class, which contains static
utility methods for working with directory structures based on a nested
dictionary template.

Features:
- Recursively resolve file system paths from a nested dictionary.
- Create directories safely, with logging and error handling.

Intended Use:
-------------
Designed for pipeline and project setup tools where directory structures
are predefined as templates.

Example:
    from pathlib import Path
    from filesystem_manager import FilesystemManager

    template = {
        "assets": {"characters": {}, "props": {}},
        "shots": {"seq001": {"shot001": {}, "shot002": {}}},
    }

    base = Path("/projects/my_job")
    paths = FilesystemManager.resolve_paths(base, template)
    FilesystemManager.create_paths(paths)
"""

from pathlib import Path
import logging


class FilesystemManager:
    """
    A utility class for resolving and creating file system paths
    from nested dictionary templates.

    Example template:
        {
            "assets": {
                "characters": {},
                "props": {}
            },
            "shots": {
                "seq001": {
                    "shot001": {},
                    "shot002": {}
                }
            }
        }
    """

    @staticmethod
    def resolve_paths(base: Path, template: dict) -> list[Path]:
        """
        Recursively resolve all paths from a nested template dictionary.

        Args:
            base (Path): The base path to prepend to all resolved paths.
            template (dict): A nested dictionary describing the folder structure.

        Returns:
            list[Path]: A flat list of resolved paths.
        """
        paths = []
        for key, val in template.items():
            current = base / key
            # If value is another dict, recurse into it
            if isinstance(val, dict) and val:
                paths.extend(FilesystemManager.resolve_paths(current, val))
            else:
                # Leaf node -> add the current path
                paths.append(current)
        return paths

    @staticmethod
    def create_paths(paths: list[Path]) -> None:
        """
        Create directories from a list of paths.

        Each directory is created with parents as needed, unless it already exists.
        Logs all creation attempts and warnings for existing directories.

        Args:
            paths (list[Path]): A list of directory paths to create.

        Raises:
            Exception: If an unexpected error occurs during directory creation.
        """
        for path in paths:
            try:
                path.mkdir(parents=True, exist_ok=False)
                logging.debug("Created directory: %s", path)
            except FileExistsError:
                logging.warning("Directory already exists, skipping: %s", path)
            except Exception as e:
                logging.error("Failed to create %s: %s", path, e)
                raise
