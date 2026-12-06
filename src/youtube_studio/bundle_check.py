"""Cheap, structured six-file preflight before decoding or starting a renderer."""
from pathlib import Path

from .core import file_hash
from .cut_review import FILES


def preflight(folder):
    folder = Path(folder)
    issues, files = [], {}
    for name in FILES:
        f = folder / name
        if not f.is_file() or f.is_symlink() or not f.stat().st_size:
            issues.append(dict(id="package:"+name, file=name, problem="缺失、为空或符号链接", repair="恢复同版源产物；不要生成占位文件"))
        else:
            files[name] = dict(sha256=file_hash(f), bytes=f.stat().st_size)
    extras = sorted(p.name for p in folder.iterdir() if p.name not in FILES) if folder.is_dir() else []
    for name in extras:
        issues.append(dict(id="package-extra:"+name, file=name, problem="上传包多余文件", repair="在包外留档，不自动删除"))
    return dict(status="failed" if issues else "passed", files=files, issues=issues)
