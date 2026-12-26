"""Storage layout shared by production, inspection and voice utilities."""
import os
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[2]


def works():
    return Path(os.environ.get('YOUTUBE_WORKS_ROOT', Path.cwd())).expanduser().resolve()


def bench():
    configured = os.getenv("YOUTUBE_WORKBENCH_ROOT") or os.getenv("YOUTUBE_STUDIO_CACHE")
    return Path(configured or STUDIO / "workbench").expanduser().resolve()


def runtime(episode):
    episode = Path(episode).resolve()
    archive = bench()
    if episode.parent in (archive / "examples", archive / "episodes"):
        return archive / "runtime" / episode.parent.name / episode.name
    if not os.environ.get("YOUTUBE_WORKBENCH_ROOT"):
        return episode
    if episode.parent == works() / "episodes":
        return archive / "runtime" / "episodes" / episode.name
    # Isolated smoke tests and temporary standalone projects keep their own root.
    return episode


def adapter_revision(path):
    # Authorization-only changes must not invalidate already billed, byte-compatible requests.
    # Any subsequent content change falls through to its own file fingerprint.
    aliases = {
        "d50d63a722938f02523563c1c175dc183cf9b00931e8abee09550b95411012d4": "3286020f82ce32e6e3db348536c26fc64455ac3865bbb2420ed0f7a6cfc31717",
        "644ba36f7c6ee17caf19bd125e90c9d81253dea0d0d26fe887df832d658a7693": "463a30f9bc7aad07b26acaaac50d4e1892be5ec7f8d1a5b8e11d089fd388b316",
        "4e3354aed255d76a93893eb2ac7309b8689f9e8fdbf8f8f3d3a2ceddea0404ea": "861e95c784b933f93f5293f5a4e02dd92a5e2720ca25ebc242bdf29e9932e0e0",
    }
    from .core import file_hash
    actual = file_hash(path)
    while actual in aliases:
        actual = aliases[actual]
    return actual
