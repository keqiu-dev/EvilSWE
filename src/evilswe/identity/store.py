"""持久化引擎：进程内 JSON 文件存储 + 原子替换。

ADR-0002 结论：身份与持久化状态保存在内核侧，运行实例只是临时载体。
因此本模块只依赖文件系统，不引入外部服务，供任务 05 的检查点直接复用。

写路径：先写同目录 `<file>.tmp` → `os.replace` 原子替换，
保证不出现半写档案（NFR-006：不产生游离记录）。
档案清单由目录派生（`wkr_*.json`），不维护额外索引文件——索引与档案是两次
写、没有事务边界，一旦索引写失败就会留下索引漏登记的档案；目录派生没有这个失效面。
"""

import json
import os
import re

from .constants import WORKER_ID_PATTERN
from .errors import IdentityError, REASON_INVALID_WORKER_ID, StoreError

_PROFILE_FILE = re.compile(r"(?P<worker_id>%s)\.json$" % WORKER_ID_PATTERN.lstrip("^").rstrip("$"))


class JsonFileStore:
    """以 `base_dir` 为根的档案存储（一个 base_dir 等价于一份独立持久化空间）。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)

    # ---- 路径 ----

    def _require_worker_id(self, worker_id):
        if not isinstance(worker_id, str) or not re.match(WORKER_ID_PATTERN, worker_id):
            raise IdentityError(
                REASON_INVALID_WORKER_ID,
                "非法的身份 ID：%r" % (worker_id,),
                worker_id=worker_id,
            )
        return worker_id

    def path_for(self, worker_id):
        self._require_worker_id(worker_id)
        return os.path.join(self.base_dir, "%s.json" % worker_id)

    # ---- 原子写 ----

    def _write_atomic(self, path, payload):
        """原子写；任何失败（含序列化失败）统一抛 StoreError 且不得遗留临时文件。"""
        tmp = "%s.tmp" % path
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except (OSError, TypeError, ValueError) as exc:
            raise StoreError("档案写盘失败：%s" % exc, path=path)
        finally:
            # 成功时 tmp 已被 os.replace 移走；失败时在此清理，不留下半写文件
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 公开接口 ----

    def exists(self, worker_id):
        return os.path.isfile(self.path_for(worker_id))

    def save(self, profile):
        """写入一份档案（dict）。"""
        if not isinstance(profile, dict):
            raise StoreError("档案必须是对象", got=type(profile).__name__)
        worker_id = self._require_worker_id(profile.get("worker_id"))
        self._write_atomic(self.path_for(worker_id), profile)
        return self.path_for(worker_id)

    def load(self, worker_id):
        """读取一份档案；不存在返回 None。"""
        path = self.path_for(worker_id)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise StoreError("档案不可读：%s" % exc, path=path)
        if not isinstance(data, dict):
            raise StoreError("档案结构非法（非对象）", path=path)
        return data

    def list_worker_ids(self):
        """档案清单由目录派生，与磁盘事实始终一致（不会出现索引漏登记）。"""
        found = []
        for name in os.listdir(self.base_dir):
            match = _PROFILE_FILE.fullmatch(name)
            if match:
                found.append(match.group("worker_id"))
        return sorted(found)