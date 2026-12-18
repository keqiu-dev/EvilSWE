"""身份注册表：身份档案的创建、查询、修改与生命周期迁移的统一入口。

内核进程内的单例门面；档案读写全部经持久化构件（store），
因此属性修改与状态迁移只落盘、不重启内核（NFR-005）。
"""

import os
import time

from .catalog import DEFAULT_CONFIG_PATH, REPO_ROOT, AttributeCatalog
from .clock import utc_now
from .constants import EXTENSION_ATTRIBUTE
from .errors import (
    REASON_DUPLICATE_WORKER,
    REASON_INVALID_ATTRIBUTE,
    REASON_WORKER_NOT_FOUND,
    IdentityError,
)
from .lifecycle import LifecycleMachine
from .model import WorkerIdentity
from .store import JsonFileStore

DEFAULT_STORE_DIRNAME = os.path.join(".evilswe", "identity")


class IdentityRegistry:
    """身份档案门面。一个实例对应内核的一次运行（kernel 进程）。"""

    def __init__(self, store, catalog=None):
        self.store = store
        self.catalog = catalog if catalog is not None else AttributeCatalog.load()
        self._machine = LifecycleMachine(self.catalog)
        # 内核进程身份（NFR-005 证据：变更前后内核未重启）
        self.kernel_pid = os.getpid()
        self.kernel_started_at = utc_now()
        self._monotonic_start = time.monotonic()

    @classmethod
    def bootstrap(cls, root=None, config_path=None):
        """按仓库约定路径装配注册表（默认 `<root>/.evilswe/identity`）。"""
        root = os.path.abspath(root or REPO_ROOT)
        store = JsonFileStore(os.path.join(root, DEFAULT_STORE_DIRNAME))
        return cls(store=store, catalog=AttributeCatalog.load(config_path or DEFAULT_CONFIG_PATH))

    def uptime_seconds(self):
        """内核进程已运行秒数（NFR-005 演示用）。"""
        return round(time.monotonic() - self._monotonic_start, 3)

    # ---- 档案 ----

    def create(self, attributes=None, label=None, worker_id=None, actor="kernel"):
        if worker_id is not None and self.store.exists(worker_id):
            raise IdentityError(
                REASON_DUPLICATE_WORKER, "身份已存在：%s" % worker_id, worker_id=worker_id
            )
        profile = WorkerIdentity.create(
            self.catalog, attributes=attributes, label=label, worker_id=worker_id, actor=actor
        )
        self.store.save(profile.to_dict())
        return profile

    def get(self, worker_id):
        data = self.store.load(worker_id)
        if data is None:
            raise IdentityError(
                REASON_WORKER_NOT_FOUND, "身份不存在：%s" % worker_id, worker_id=worker_id
            )
        return WorkerIdentity.from_dict(data, self.catalog)

    def get_attributes(self, worker_id, names=None):
        profile = self.get(worker_id)
        if names is None:
            return dict(profile.attributes)
        for name in names:
            if self.catalog.get(name) is None and name != EXTENSION_ATTRIBUTE:
                raise IdentityError(
                    REASON_INVALID_ATTRIBUTE,
                    "属性未在属性目录声明：%r" % (name,),
                    attribute=name,
                )
        return {name: profile.attributes.get(name) for name in names}

    def update_attributes(self, worker_id, mapping, actor="kernel", reason=""):
        profile = self.get(worker_id)
        result = profile.apply_attribute_changes(
            mapping, self.catalog, actor=actor, reason=reason
        )
        self.store.save(profile.to_dict())
        return result

    def list_worker_ids(self):
        return self.store.list_worker_ids()

    # ---- SOUL 版本引用（任务 02 接口契约） ----

    def get_soul_reference(self, worker_id):
        """身份读取 API：返回当前 SOUL 版本引用 `{ref, version}`；未挂接返回 None。

        只读身份档案 `soul` 属性（指针由 SOUL 构件的安装/修订路径维护），
        身份门面不感知 SOUL 构件存在（依赖方向见 issue-10 plan §1）。
        """
        profile = self.get(worker_id)
        soul = profile.attributes.get("soul")
        if soul is None:
            return None
        return {"ref": soul.get("ref"), "version": soul.get("version")}

    # ---- 生命周期 ----

    def transition(self, worker_id, target, actor="kernel", reason=""):
        profile = self.get(worker_id)
        entry = self._machine.apply(profile, target, actor=actor, reason=reason)
        self.store.save(profile.to_dict())
        return entry

    def can_transition(self, worker_id, target):
        return self._machine.can_transition(self.get(worker_id), target)

    # ---- Experience 任务索引 ----

    def append_experience(self, worker_id, task_id, status, artifact_refs=None, actor="kernel"):
        profile = self.get(worker_id)
        entry = profile.append_task(task_id, status, artifact_refs=artifact_refs)
        self.store.save(profile.to_dict())
        return entry

    def set_task_status(self, worker_id, task_id, status, actor="kernel"):
        profile = self.get(worker_id)
        entry = profile.set_task_status(task_id, status)
        self.store.save(profile.to_dict())
        return entry

    # ---- 外部操作挂起 ----

    def begin_operation(self, worker_id, operation_id):
        profile = self.get(worker_id)
        pending = profile.begin_operation(operation_id)
        self.store.save(profile.to_dict())
        return list(pending)

    def finish_operation(self, worker_id, operation_id):
        profile = self.get(worker_id)
        pending = profile.finish_operation(operation_id)
        self.store.save(profile.to_dict())
        return list(pending)