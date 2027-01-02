"""按表头指纹缓存「人确认过」的 mapping（同格式下次 0 次 AI）。

缓存文件默认放用户缓存目录（macOS：~/Library/Caches/open-audit-kit/mapping-cache.json；
其它系统：$XDG_CACHE_HOME 或 ~/.cache/open-audit-kit/mapping-cache.json）；
可用环境变量 OAK_AI_CACHE_DIR 改目录。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

CACHE_FILENAME = "mapping-cache.json"


def cache_dir(environ: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if environ is None else environ
    override = (env.get("OAK_AI_CACHE_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(env.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "open-audit-kit"


def cache_file(environ: Optional[Mapping[str, str]] = None) -> Path:
    return cache_dir(environ) / CACHE_FILENAME


def _read(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"version": 1, "entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "entries": {}}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return {"version": 1, "entries": {}}
    return data


def lookup(fingerprint: str, kind: str, path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """指纹命中且 kind 一致才返回缓存条目；否则 None。"""
    data = _read(Path(path) if path else cache_file())
    entry = data["entries"].get(fingerprint)
    if not isinstance(entry, dict) or entry.get("kind") != kind:
        return None
    if not isinstance(entry.get("mapping"), dict):
        return None
    return entry


def remember(
    fingerprint: str,
    kind: str,
    mapping: Dict[str, Any],
    *,
    source: str = "",
    model: str = "",
    prompt_version: str = "",
    notes: Optional[list] = None,
    uncertain: Optional[list] = None,
    path: Optional[Path] = None,
) -> None:
    """把人确认过的 mapping 按表头指纹记下来（覆盖同指纹的旧条目）。"""
    target = Path(path) if path else cache_file()
    data = _read(target)
    data["entries"][fingerprint] = {
        "kind": kind,
        "mapping": mapping,
        "source": source,
        "model": model,
        "prompt_version": prompt_version,
        "notes": list(notes or []),
        "uncertain": list(uncertain or []),
        "confirmed_at": datetime.now().isoformat(timespec="seconds"),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".mapping-cache.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
