"""SOUL 注册表：安装、加载、修订、版本链查询与热更新的统一门面。

内核进程内的单例门面；版本读写全部经持久化构件（store），
修订与热更新只落盘、不重启内核（NFR-005：任务步间隙加载新版本）。

与身份构件的关系（plan §1 依赖方向）：本构件持有 identity registry 的
**运行时引用**（构造注入、鸭子类型），仅调用其公开 API 同步 SOUL 版本
指针；identity 构件不感知本构件存在，二者无静态循环导入。
"""

import os
import re
import subprocess
import time

from ..identity.catalog import REPO_ROOT
from ..identity.clock import utc_now
from ..identity.constants import WORKER_ID_PATTERN
from .catalog import DEFAULT_CONFIG_PATH, SoulFieldCatalog
from .constants import GIT_SHA_ENV_VAR
from .errors import (
    REASON_DUPLICATE_SOUL,
    REASON_INVALID_WORKER_ID,
    REASON_MISSING_GIT_SHA,
    REASON_MISSING_REVISION_META,
    REASON_SOUL_NOT_FOUND,
    REASON_SOUL_STORE_ERROR,
    REASON_SOUL_VERSION_NOT_FOUND,
    SoulError,
)
from .model import SoulDocument
from .store import SoulFileStore

DEFAULT_STORE_DIRNAME = os.path.join(".evilswe", "soul")

_POINTER_ATTRIBUTE = "soul"


class SoulRegistry:
    """SOUL 版本链门面。一个实例对应内核的一次运行（kernel 进程）。"""

    def __init__(self, store, catalog=None, identity_registry=None):
        self.store = store
        self.catalog = catalog if catalog is not None else SoulFieldCatalog.load()
        # 运行时引用（鸭子类型）：只调用 get/get_attributes/update_attributes
        self.identity_registry = identity_registry
        # 内核进程身份（NFR-005 证据：仅替换 SOUL 前后内核未重启）
        self.kernel_pid = os.getpid()
        self.kernel_started_at = utc_now()
        self._monotonic_start = time.monotonic()

    @classmethod
    def bootstrap(cls, root=None, config_path=None, identity_registry=None):
        """按仓库约定路径装配注册表（默认 `<root>/.evilswe/soul`）。"""
        root = os.path.abspath(root or REPO_ROOT)
        store = SoulFileStore(os.path.join(root, DEFAULT_STORE_DIRNAME))
        return cls(
            store=store,
            catalog=SoulFieldCatalog.load(config_path or DEFAULT_CONFIG_PATH),
            identity_registry=identity_registry,
        )

    def uptime_seconds(self):
        """内核进程已运行秒数（NFR-005 演示用）。"""
        return round(time.monotonic() - self._monotonic_start, 3)

    # ---- 内部工具 ----

    @staticmethod
    def _require_worker_id(worker_id):
        if not isinstance(worker_id, str) or not re.match(WORKER_ID_PATTERN, worker_id):
            raise SoulError(
                REASON_INVALID_WORKER_ID,
                "身份 ID 形态非法：%r" % (worker_id,),
                worker_id=worker_id,
            )
        return worker_id

    def _resolve_git_sha(self, explicit=None):
        """git sha 解析链（每版本必绑定，NFR-006）：显式参数 > 环境变量 > git rev-parse。"""
        if isinstance(explicit, str) and explicit.strip():
            return explicit
        env_value = os.environ.get(GIT_SHA_ENV_VAR, "").strip()
        if env_value:
            return env_value
        try:
            completed = subprocess.run(
                ["git", "rev-parse", "--verify", "HEAD"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            completed = None
        if completed is not None and completed.returncode == 0:
            sha = completed.stdout.strip()
            if sha:
                return sha
        raise SoulError(
            REASON_MISSING_GIT_SHA,
            "无法解析 git sha：SOUL 每版本必须绑定 git sha（NFR-006），"
            "请显式传入或设置 %s" % GIT_SHA_ENV_VAR,
        )

    def _read_pointer_version(self, worker_id):
        """读身份档案指针版本；无身份构件/无指针/读取失败一律视为无指针（回落链尾）。"""
        if self.identity_registry is None:
            return None
        try:
            soul = self.identity_registry.get_attributes(worker_id, [_POINTER_ATTRIBUTE]).get(
                _POINTER_ATTRIBUTE
            )
        except SoulError:
            raise
        except Exception:
            return None
        if not isinstance(soul, dict):
            return None
        version = soul.get("version")
        if isinstance(version, int) and not isinstance(version, bool) and version >= 1:
            return version
        return None

    def _sync_pointer(self, document, actor):
        """把身份档案指针推进到 document.version；identity 缺席时跳过（链为事实源）。"""
        if self.identity_registry is None:
            return
        self.identity_registry.update_attributes(
            document.worker_id,
            {_POINTER_ATTRIBUTE: {"ref": document.ref, "version": document.version}},
            actor=actor,
            reason=document.revision_reason,
        )

    def _require_meta(self, revision_reason, revision_by):
        """修订元数据完备性（NFR-006：历史不可匿名覆盖）。"""
        missing = []
        if not isinstance(revision_reason, str) or not revision_reason.strip():
            missing.append("revision_reason")
        if not isinstance(revision_by, str) or not revision_by.strip():
            missing.append("revision_by")
        if missing:
            raise SoulError(
                REASON_MISSING_REVISION_META,
                "缺少修订元数据：%s（历史版本不可匿名修订，NFR-006）" % ",".join(missing),
                missing=missing,
            )

    # ---- 安装与加载 ----

    def install(
        self,
        worker_id,
        header,
        body,
        revision_by,
        revision_reason=None,
        git_sha=None,
    ):
        """为一个 Worker 安装首版 SOUL（version=1）并挂接身份指针。"""
        worker_id = self._require_worker_id(worker_id)
        self._require_meta(revision_reason or "initial install", revision_by)
        if self.identity_registry is not None:
            # 身份必须先存在：SOUL 挂接身份档案（worker_not_found 由身份侧冒泡）
            self.identity_registry.get(worker_id)
        if self.store.exists_chain(worker_id):
            raise SoulError(
                REASON_DUPLICATE_SOUL,
                "该 Worker 已存在 SOUL 版本链：%s（修订请走 revise）" % worker_id,
                worker_id=worker_id,
            )
        document = SoulDocument.create(
            self.catalog,
            worker_id,
            header=header,
            body=body,
            revision_reason=revision_reason or "initial install",
            revision_by=revision_by,
            git_sha=self._resolve_git_sha(git_sha),
        )
        self.store.save_version(document.to_dict())
        self._sync_pointer(document, actor=revision_by)
        return document

    def load_current(self, worker_id):
        """加载当前版本：指针超前报错，指针缺失/落后回落链尾（FR-4.3）。"""
        worker_id = self._require_worker_id(worker_id)
        latest = self.store.latest_version(worker_id)
        if latest is None:
            raise SoulError(
                REASON_SOUL_NOT_FOUND, "该 Worker 尚无 SOUL：%s" % worker_id, worker_id=worker_id
            )
        pointer = self._read_pointer_version(worker_id)
        if pointer is not None and pointer > latest:
            raise SoulError(
                REASON_SOUL_VERSION_NOT_FOUND,
                "身份指针指向不存在的版本：指针 v%d > 链尾 v%d（数据不一致，拒绝猜测）"
                % (pointer, latest),
                worker_id=worker_id,
                pointer=pointer,
                latest=latest,
            )
        # 指针 == 链尾 → 链尾；指针 < 链尾（同步失败自愈）→ 链尾；无指针 → 链尾
        data = self.store.load_version(worker_id, latest)
        if data is None:
            raise SoulError(
                REASON_SOUL_STORE_ERROR,
                "版本链与磁盘不一致：v%d 不可读" % latest,
                worker_id=worker_id,
            )
        return SoulDocument.from_dict(data, self.catalog)

    # ---- 修订与追溯 ----

    def revise(
        self,
        worker_id,
        header=None,
        body=None,
        revision_reason=None,
        revision_by=None,
        git_sha=None,
    ):
        """修订：生成 version+1 新版本并追加版本链（增量合并，历史保留可查）。"""
        worker_id = self._require_worker_id(worker_id)
        if self.store.latest_version(worker_id) is None:
            raise SoulError(
                REASON_SOUL_NOT_FOUND, "该 Worker 尚无 SOUL：%s" % worker_id, worker_id=worker_id
            )
        self._require_meta(revision_reason, revision_by)
        current = self.load_current(worker_id)
        document = SoulDocument.revise_from(
            current,
            self.catalog,
            header_updates=header,
            body=body,
            revision_reason=revision_reason,
            revision_by=revision_by,
            git_sha=self._resolve_git_sha(git_sha),
        )
        # append-only：新版本号路径已存在（竞态/手工构造）→ 匿名覆盖拒绝
        self.store.save_version(document.to_dict())
        # 版本已落链后同步指针；同步失败时指针按链尾自愈（load_current 回落语义）
        self._sync_pointer(document, actor=revision_by)
        return document

    def history(self, worker_id):
        """版本链升序返回全部版本（每条含修订原因/修订人/git sha/创建时间）。"""
        worker_id = self._require_worker_id(worker_id)
        versions = self.store.list_versions(worker_id)
        if not versions:
            raise SoulError(
                REASON_SOUL_NOT_FOUND, "该 Worker 尚无 SOUL：%s" % worker_id, worker_id=worker_id
            )
        documents = []
        for version in versions:
            data = self.store.load_version(worker_id, version)
            if data is None:
                raise SoulError(
                    REASON_SOUL_STORE_ERROR,
                    "版本链与磁盘不一致：v%d 不可读" % version,
                    worker_id=worker_id,
                )
            documents.append(SoulDocument.from_dict(data, self.catalog))
        return documents

    # ---- 热更新（NFR-005） ----

    def reload_if_newer(self, worker_id, since_version):
        """任务步间隙热加载：链尾更新于 since_version 才返回新版本，否则 None。

        进程内复用本实例（不重启微核）；每次调用按指针+链尾重新解析，
        无长缓存 → 修订落盘后下一次调用即见新版本。
        """
        worker_id = self._require_worker_id(worker_id)
        latest = self.store.latest_version(worker_id)
        if latest is None:
            raise SoulError(
                REASON_SOUL_NOT_FOUND, "该 Worker 尚无 SOUL：%s" % worker_id, worker_id=worker_id
            )
        if not isinstance(since_version, int) or isinstance(since_version, bool):
            raise SoulError(
                REASON_SOUL_STORE_ERROR,
                "since_version 必须为整数：%r" % (since_version,),
            )
        if latest <= since_version:
            return None
        return self.load_current(worker_id)
