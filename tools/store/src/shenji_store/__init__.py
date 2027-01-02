"""账本数据仓库 store：本机 SQLite，版本可回溯，零依赖。"""

from .core import Store, StoreError, normalize_amount

__all__ = ["Store", "StoreError", "normalize_amount"]
__version__ = "0.1.0"
