"""`replace = [paths]` in an overlay: the paths it names are the file's own, not merged (`replace = true`, the whole
file, is read in `spec._load_dir`)."""

import logging

from pydantic import BaseModel

from muxtower.runtimes.kinds import kind_of, nested_model, shipped_only
from muxtower.runtimes.spec import RuntimeConfig

logger = logging.getLogger("muxtower.runtimes")


def replace_paths(value: object, file: str, protected: frozenset[str] = frozenset()) -> set[str]:
    """The paths `replace = [...]` names that can be replaced, each other one logged."""
    if value is None or value is False:
        return set()
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        logger.error("ignoring replace in runtime file %s: true, or a list of paths; the file overlays", file)
        return set()
    paths = set()
    for path in value:
        problem = _path_problem(path)
        if problem is None and path in protected:
            problem = "the concierge's confinement is the shipped file's"
        if problem is not None:
            logger.error("ignoring replace path %r in runtime file %s: %s", path, file, problem)
            continue
        paths.add(path)
    return paths


def _path_problem(path: str) -> str | None:
    model: type[BaseModel] | None = RuntimeConfig
    parts = path.split(".")
    for i, part in enumerate(parts):
        if model is None:  # a key of a table of plain values (`approve.prefer.needs_permission`): any key
            return None if i == len(parts) - 1 else "no such field"
        if part not in model.model_fields:
            return "no such field"
        kind = kind_of(model, part)
        if shipped_only(model, part):
            return "the concierge's confinement is the shipped file's"
        if i == len(parts) - 1:
            return None
        if kind.kind in ("keyed", "ordered"):
            return "a path below one entry: give the whole entry instead"
        if kind.kind != "table":
            return "no such field"
        model = nested_model(model, part)
    return None
