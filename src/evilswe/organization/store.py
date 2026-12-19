"""组织构件自持存储：单对象 JSON + 操作日志，tmp+fsync+os.replace 原子写。

组织记录不扩展 persistence 构件的命名空间（NFR-004：既有微核零改动），
由本构件自持独立目录；写入模式与 identity/persistence 的原子写保持一致，
不会出现半写档案（NFR-006 不产生游离记录）。
"""

import contextlib
import json
import os
import re

try:
    import fcntl
except ImportError:  # 非 POSIX 平台降级为进程内无锁（单机 OPC 前提）
    fcntl = None

from .constants import OBJECT_ID_PATTERN
from .errors import OrganizationError, OrganizationStoreError, REASON_INVALID_OBJECT

_OBJECT_FILE = re.compile(r"(?P<object_id>%s)\.json$" % OBJECT_ID_PATTERN.lstrip("^").rstrip("$"))
_OPERATIONS_FILE = "operations.json"
_OPERATIONS_LOCK = "operations.lock"
_BINDINGS_FILE = "bindings.json"


@contextlib.contextmanager
def _exclusive_lock(path):
    """跨进程独占锁（POSIX flock）；不可用时退化为无锁。"""
    if fcntl is None:
        yield
        return
    with open(path, "a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _write_atomic(path, payload):
    tmp = "%s.tmp" % path
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as exc:
        raise OrganizationStoreError("组织记录写盘失败：%s" % exc, path=path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _require_object_id(object_id):
    if not isinstance(object_id, str) or not re.match(OBJECT_ID_PATTERN, object_id):
        raise OrganizationError(
            REASON_INVALID_OBJECT,
            "非法组织对象 ID：%r" % (object_id,),
            object_id=object_id,
        )
    return object_id


class JsonOrganizationStore:
    """以 `base_dir` 为根的组织记录与操作日志存储。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)

    def path_for(self, object_id):
        _require_object_id(object_id)
        return os.path.join(self.base_dir, "%s.json" % object_id)

    def operations_path(self):
        return os.path.join(self.base_dir, _OPERATIONS_FILE)

    # ---- 组织记录 ----

    def exists(self, object_id):
        return os.path.isfile(self.path_for(object_id))

    def save(self, record):
        if not isinstance(record, dict):
            raise OrganizationStoreError("组织记录必须是对象", got=type(record).__name__)
        object_id = _require_object_id(record.get("object_id"))
        _write_atomic(self.path_for(object_id), record)
        return self.path_for(object_id)

    def load(self, object_id):
        path = self.path_for(object_id)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise OrganizationStoreError("组织记录不可读：%s" % exc, path=path)
        if not isinstance(data, dict):
            raise OrganizationStoreError("组织记录结构非法（非对象）", path=path)
        return data

    def remove(self, object_id):
        """删除组织记录（用于创建/日志失败时的补偿回滚）。"""
        try:
            os.remove(self.path_for(object_id))
        except FileNotFoundError:
            pass
        return self.path_for(object_id)

    def list_object_ids(self):
        found = []
        for name in os.listdir(self.base_dir):
            match = _OBJECT_FILE.fullmatch(name)
            if match:
                found.append(match.group("object_id"))
        return sorted(found)

    # ---- 操作日志 ----

    def load_operations(self):
        path = self.operations_path()
        if not os.path.isfile(path):
            return []
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise OrganizationStoreError("操作日志不可读：%s" % exc, path=path)
        if not isinstance(data, list):
            raise OrganizationStoreError("操作日志结构非法（应为列表）", path=path)
        return data

    def save_operations(self, entries):
        if not isinstance(entries, list):
            raise OrganizationStoreError("操作日志必须是列表")
        _write_atomic(self.operations_path(), entries)
        return self.operations_path()

    def append_operation(self, entry):
        """在独占锁内追加一条操作日志并分配 seq（并发下不丢条目）。"""
        if not isinstance(entry, dict):
            raise OrganizationStoreError("操作日志条目必须是对象")
        lock_path = os.path.join(self.base_dir, _OPERATIONS_LOCK)
        with _exclusive_lock(lock_path):
            entries = self.load_operations()
            stored = dict(entry, seq=len(entries) + 1)
            entries.append(stored)
            self.save_operations(entries)
            return stored

    # ---- 成员绑定账本 ----
    # 记录每个 Worker 的 department/role 由哪些组织对象占用、首次绑定前的原值，
    # 是「成员移出/对象撤销后身份属性回滚」与「单值属性并存冲突检测」的唯一依据。

    def bindings_path(self):
        return os.path.join(self.base_dir, _BINDINGS_FILE)

    def load_bindings(self):
        path = self.bindings_path()
        if not os.path.isfile(path):
            return {"workers": {}}
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise OrganizationStoreError("成员绑定账本不可读：%s" % exc, path=path)
        if not isinstance(data, dict):
            raise OrganizationStoreError("成员绑定账本结构非法（非对象）", path=path)
        workers = data.get("workers")
        if not isinstance(workers, dict):
            raise OrganizationStoreError("成员绑定账本 workers 结构非法", path=path)
        return data

    def save_bindings(self, payload):
        if not isinstance(payload, dict):
            raise OrganizationStoreError("成员绑定账本必须是对象")
        _write_atomic(self.bindings_path(), payload)
        return self.bindings_path()


class OrganizationStore(JsonOrganizationStore):
    """`JsonOrganizationStore` 的别名门面（公开 seam）。"""