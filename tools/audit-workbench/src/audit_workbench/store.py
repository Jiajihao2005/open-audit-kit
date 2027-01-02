"""工作台的运行目录：每次运行一个目录，输入 / 输出 / 状态都在里面。

    runs/<run_id>/
      run.json      这次运行的元信息（id、kind、state、输入文件名、时间）
      inputs/       上传的文件（原文件名，经过清理）
      out/          流程输出（flow-status.json、audit-workbook.xlsx、ledger/、balance/、logs/）
      result.json   引文回查（kind=lint）的结果
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
_BAD_CHARS_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def safe_filename(name: Any, default: str) -> str:
    """只取文件名本身（去掉路径），去掉危险字符；空了就用 default。"""
    base = str(name or "").replace("\\", "/").split("/")[-1].strip()
    base = _BAD_CHARS_RE.sub("_", base)
    while base.startswith("."):
        base = base[1:]
    base = base.strip()
    if not base:
        return default
    return base[:120]


def unique_path(path: Path) -> Path:
    """同名文件已存在就加 -2、-3……不覆盖。"""
    if not path.exists():
        return path
    counter = 2
    while True:
        candidate = path.with_name("%s-%d%s" % (path.stem, counter, path.suffix))
        if not candidate.exists():
            return candidate
        counter += 1


class RunStore:
    def __init__(self, root: Any) -> None:
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)

    def new_id(self) -> str:
        while True:
            run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
            if not (self.root / run_id).exists():
                return run_id

    def run_dir(self, run_id: Any) -> Optional[Path]:
        if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
            return None
        path = self.root / run_id
        return path if path.is_dir() else None

    def create(self, kind: str) -> Path:
        path = self.root / self.new_id()
        path.mkdir(parents=True)
        self.write_meta(path, {
            "id": path.name,
            "kind": kind,
            "created_at": now_iso(),
            "finished_at": None,
            "state": "running",
            "error": None,
            "inputs": {},
        })
        return path

    @staticmethod
    def write_meta(run_dir: Path, meta: Dict[str, Any]) -> None:
        tmp = run_dir / "run.json.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(run_dir / "run.json"))

    @staticmethod
    def read_meta(run_dir: Path) -> Dict[str, Any]:
        try:
            data = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def read_json(run_dir: Path, rel: str) -> Any:
        try:
            return json.loads((run_dir / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        if not self.root.is_dir():
            return items
        for path in sorted(self.root.iterdir(), reverse=True):
            if not path.is_dir() or not RUN_ID_RE.match(path.name):
                continue
            meta = self.read_meta(path)
            if meta:
                items.append(meta)
            if len(items) >= limit:
                break
        return items
