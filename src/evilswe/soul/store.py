"""SOUL 版本链存储：每版本一文件的追加式持久化 + 原子替换写。

ADR-0003 决策「修订以版本化记录追加」的落盘形态：版本链按
`<base_dir>/<worker_id>/v<version>.json` 组织，历史版本只读不改——
对已存在版本号的写入一律拒绝（NFR-006：历史不可匿名覆盖）。

写路径复用身份构件的原子写范式（同目录临时文件 → `os.replace`），
保证不出现半写版本（不产生游离记录）。版本清单由目录派生，不维护
索引文件——索引与版本文件是两次写、没有事务边界，一旦索引写失败
就会留下索引漏登记的版本；目录派生没有这个失效面。
"""

import json
import os
import re
import tempfile

from ..identity.constants import WORKER_ID_PATTERN
from .errors import (
    REASON_ANONYMOUS_OVERWRITE,
    REASON_INVALID_WORKER_ID,
    SoulError,
    SoulStoreError,
)

_VERSION_FILE = re.compile(r"^v(?P<version>[0-9]+)\.json$")


def _require_worker_id(worker_id):
    if not isinstance(worker_id, str) or not re.match(WORKER_ID_PATTERN, worker_id):
        raise SoulError(
            REASON_INVALID_WORKER_ID,
            "身份 ID 形态非法：%r" % (worker_id,),
            worker_id=worker_id,
        )
    return worker_id


class SoulFileStore:
    """以 `base_dir` 为根的 SOUL 版本链存储（append-only）。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)

    # ---- 路径 ----

    def chain_dir(self, worker_id):
        return os.path.join(self.base_dir, _require_worker_id(worker_id))

    def path_for(self, worker_id, version):
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise SoulStoreError(
                "版本号必须为正整数：%r" % (version,), version=version
            )
        return os.path.join(self.chain_dir(worker_id), "v%d.json" % version)

    # ---- 原子写 ----

    def _write_atomic(self, path, payload, exclusive=False):
        """原子写；任何失败统一抛 StoreError 且不遗留临时文件。

        exclusive=True 时用同目录临时文件 + `os.link` 落盘：链接在目标已
        存在时原子失败（FileExistsError），并发写同一版本号也不会覆盖。
        """
        directory = os.path.dirname(path)
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".soul-", suffix=".tmp", dir=directory)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            if exclusive:
                os.link(tmp, path)
            else:
                os.replace(tmp, path)
        except FileExistsError:
            raise
        except (OSError, TypeError, ValueError) as exc:
            raise SoulStoreError("SOUL 版本写盘失败：%s" % exc, path=path)
        finally:
            if tmp is not None and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 公开接口 ----

    def exists_chain(self, worker_id):
        return os.path.isdir(self.chain_dir(worker_id))

    def save_version(self, document):
        """追加一个版本（append-only）：目标版本已存在 → 匿名覆盖拒绝。"""
        if not isinstance(document, dict):
            raise SoulStoreError("SOUL 版本必须是对象", got=type(document).__name__)
        worker_id = document.get("worker_id")
        version = document.get("version")
        path = self.path_for(worker_id, version)
        if os.path.exists(path):
            raise SoulError(
                REASON_ANONYMOUS_OVERWRITE,
                "历史版本不可覆盖（append-only）：v%s 已存在于版本链" % version,
                path=path,
                version=version,
            )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            self._write_atomic(path, document, exclusive=True)
        except FileExistsError:
            raise SoulError(
                REASON_ANONYMOUS_OVERWRITE,
                "历史版本不可覆盖（append-only）：v%s 已存在于版本链" % version,
                path=path,
                version=version,
            )
        return path

    def load_version(self, worker_id, version):
        """读取一个版本；不存在返回 None；坏 JSON 报 StoreError。"""
        path = self.path_for(worker_id, version)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise SoulStoreError("SOUL 版本不可读：%s" % exc, path=path)
        if not isinstance(data, dict):
            raise SoulStoreError("SOUL 版本结构非法（非对象）", path=path)
        return data

    def list_versions(self, worker_id):
        """版本清单由目录派生（升序），与磁盘事实始终一致。"""
        chain = self.chain_dir(worker_id)
        if not os.path.isdir(chain):
            return []
        found = []
        for name in os.listdir(chain):
            match = _VERSION_FILE.fullmatch(name)
            if match:
                found.append(int(match.group("version")))
        return sorted(found)

    def latest_version(self, worker_id):
        versions = self.list_versions(worker_id)
        return versions[-1] if versions else None
