from pathlib import Path

import api.config as config
from api.intellect_home import _unwrap_profile_home_to_base


def test_profiles_unwrap_profile_home_to_base():
    base = Path('/tmp/hermes-base')
    profile_home = base / 'profiles' / 'webui'
    assert _unwrap_profile_home_to_base(profile_home) == base


def test_default_intellect_home_returns_path_object():
    home = config._platform_default_intellect_home()
    assert isinstance(home, Path)
