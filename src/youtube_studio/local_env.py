"""Read a small, non-executable local credential file; never log its values."""
import os
from pathlib import Path

NAMES = {'ALIYUN_TTS_API_KEY', 'DASHSCOPE_API_KEY', 'ALIYUN_TTS_BASE_URL'}


def local_values(names, path=None):
    values = {k: os.environ[k] for k in names if os.environ.get(k)}
    path = Path(path) if path else Path(__file__).resolve().parents[2] / '.env.local'
    if not path.is_file():
        return values
    for line in path.read_text(encoding='utf-8').splitlines():
        key, sep, value = line.strip().partition('=')
        if not sep or key not in names:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value and not values.get(key):
            values[key] = value
    return values


def load_local_env(path=None):
    os.environ.update(local_values(NAMES, path))


def default_config(studio):
    """Resolve the private selected voice before hashing inputs or starting synthesis."""
    from .core import read, require
    config = read(studio / "config/default.json")
    profile = studio / "config/channel-voice.local.json"
    if profile.is_file():
        selected = read(profile)
        require(isinstance(selected, dict) and isinstance(selected.get("settings"), dict),
                "频道音色配置缺少 settings")
        config["voice"]["settings"].update(selected["settings"])
        if selected.get("base_url"):
            config["voice"]["base_url"] = selected["base_url"]
    return config
