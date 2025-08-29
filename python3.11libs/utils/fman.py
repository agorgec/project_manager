from pathlib import Path
import logging


class FilesystemManager:
    @staticmethod
    def resolve_paths(base: Path, template: dict) -> list[Path]:
        """
        Recursively resolve all paths from a nested template dictionary.
        """
        paths = []
        for key, val in template.items():
            current = base / key
            if isinstance(val, dict) and val:
                paths.extend(FilesystemManager.resolve_paths(current, val))
            else:
                paths.append(current)
        return paths

    @staticmethod
    def create_paths(paths: list[Path]) -> None:
        """
        Create directories from a list of paths, logging each action.
        """
        for path in paths:
            try:
                path.mkdir(parents=True, exist_ok=False)
                logging.info("Created directory: %s", path)
            except FileExistsError:
                logging.warning("Directory already exists, skipping: %s", path)
            except Exception as e:
                logging.error("Failed to create %s: %s", path, e)
                raise
