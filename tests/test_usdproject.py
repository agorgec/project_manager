"""Episodes are only a folder level: no Shot Builder unit or layers of their own."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from utils.usdproject import build_config, cache_dir, iter_units  # noqa: E402


def _episodic_settings():
    return {
        "episodic": True,
        "episodes": {
            "ep01": {
                "user_role": "episode",
                "sq010": {
                    "user_role": "sequence",
                    "sh010": {"user_role": "shot", "frange": [1001, 1050]},
                },
            }
        },
    }


def test_episode_gets_no_unit():
    keys = [u.key for u in iter_units(_episodic_settings())]
    assert keys == ["seq/ep01_sq010", "shot/ep01_sq010_sh010"]


def test_episodic_config_has_no_episode_template():
    templates = build_config("show", 24, True, {"anim": {}, "fx": {}})["project"]["unit_templates"]
    assert "episode" not in templates
    assert "__episode__" not in templates["seq"]["sublayers"]


def test_cache_dir_is_named_like_render_units():
    settings = _episodic_settings()
    settings["assets"] = {"prop": {"user_role": "asset_type", "chair": {"user_role": "asset"}}}
    settings["sets"] = {"forest": {"user_role": "set"}}
    job = Path("/jobs/show")
    assert cache_dir(job, settings, ["episodes", "ep01", "sq010", "sh010"], "fx") == \
        job / "cache/shot/ep01_sq010_sh010/fx"
    assert cache_dir(job, settings, ["episodes", "ep01", "sq010"], "fx") == \
        job / "cache/seq/ep01_sq010/fx"
    assert cache_dir(job, settings, ["sets", "forest"], "layout") == job / "cache/set/forest/layout"
    assert cache_dir(job, settings, ["assets", "prop", "chair"], "cfx").parent.parent.name == "asset"
    assert cache_dir(job, settings, ["episodes", "ep01"], "fx") is None
