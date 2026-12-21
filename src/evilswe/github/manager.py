"""GitHub 网关门面：授权 → 绑定 → 内容/版本读取 → 留证并入项目记忆。

流水线：签发短期只读凭据（明文不落库）→ 目标仓登记（owner/repo/默认分支）
→ 经权限核验与凭据窗口读取文件/文件树/指定 commit → 每次读取生成留证记录
（仓、ref、完整 commit sha、路径、内容摘要、时间）并作为项目记忆条目落库，
游离读取记录 0（NFR-006）。越界访问（未绑定仓、写操作、过期/错配凭据、
无权限身份）一律 fail-closed 并附稳定原因码（NFR-003）。

写操作属 M7 任务 31，本门面不提供；`write_file` 恒拒以留出显式越权用例。
"""

import base64
import copy
import hashlib
import json
import re

from ..identity.clock import utc_now
from ..memory.errors import MemoryError
from .catalog import GithubCatalog
from .client import UrllibGithubClient, quote_path, quote_ref
from .constants import (
    BINDING_ID_PATTERN,
    DEFAULT_MEMORY_SOURCE_KIND,
    NAMESPACE_GITHUB_BINDINGS,
    NAMESPACE_GITHUB_EVIDENCE,
    NAMESPACE_GITHUB_GRANTS,
    OP_READ_COMMIT,
    OP_READ_FILE,
    OP_READ_TREE,
    READ_OPERATIONS,
    REF_KIND_COMMIT,
    SCOPE_READ,
    SCHEMA_VERSION,
    STATUS_ACTIVE,
    STATUS_UNBOUND,
)
from .credential import issue_grant, verify_grant
from .errors import (
    REASON_API_ERROR,
    REASON_BINDING_UNBOUND,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REQUIRED,
    REASON_EVIDENCE_UNBOUND,
    REASON_INVALID_RECORD,
    REASON_INVALID_REQUEST,
    REASON_NOT_FOUND,
    REASON_PERMISSION_DENIED,
    REASON_REPO_ALREADY_BOUND,
    REASON_REPO_NOT_BOUND,
    REASON_WRITE_FORBIDDEN,
    GithubError,
)
from .model import (
    SHA_PREFIX_PATTERN,
    new_binding_id,
    new_evidence_id,
    normalize_commit_sha,
    normalize_path,
    normalize_ref_prefix,
    parse_datetime,
    parse_timestamp,
    ref_kind_of,
    repo_key,
    seal,
    validate_binding_record,
    validate_evidence,
    validate_grant,
)
from .permission import check_repo_permission


class GithubManager:
    """只读 GitHub 网关门面；绑定与读取均经权限核验与凭据窗口。"""

    def __init__(
        self,
        store,
        catalog=None,
        client=None,
        memory=None,
        permission_lookup=None,
        now_fn=None,
        project=None,
        default_doc_version="v1.0",
        git_sha=None,
    ):
        if store is None:
            raise GithubError(REASON_INVALID_RECORD, "GithubManager 必须装配 GithubStore")
        self.store = store
        self.catalog = catalog or GithubCatalog.load()
        self.client = client or UrllibGithubClient(
            self.catalog.base_url,
            api_version=self.catalog.api_version,
            timeout=self.catalog.timeout_seconds,
        )
        self.memory = memory
        self._permission_lookup = permission_lookup
        self._now_fn = now_fn or utc_now
        self.project = project
        self.default_doc_version = default_doc_version
        self._git_sha = git_sha or (lambda: "0" * 40)

    # ---- 基础 ----

    def _now(self):
        return self._now_fn()

    def _require_project(self):
        if not isinstance(self.project, str) or not self.project.strip():
            raise GithubError(
                REASON_INVALID_REQUEST,
                "GithubManager 未绑定归属项目（读取留证并入项目记忆需项目边界，NFR-008）",
            )
        return self.project.strip()

    def _permissions(self, worker_id):
        if not callable(self._permission_lookup):
            raise GithubError(
                REASON_PERMISSION_DENIED,
                "未装配身份权限通道，按默认拒绝处理（NFR-008）",
                worker_id=worker_id,
            )
        try:
            entries = self._permission_lookup(worker_id)
        except GithubError:
            raise
        except Exception as exc:
            raise GithubError(
                REASON_PERMISSION_DENIED,
                "身份权限不可读，拒绝操作：%s" % type(exc).__name__,
                worker_id=worker_id,
            )
        return entries

    def _require_permission(self, worker_id, target_repo, operation):
        entries = self._permissions(worker_id)
        decision = check_repo_permission(entries, target_repo, operation)
        if not decision.allowed:
            raise GithubError(
                decision.reason,
                decision.message,
                worker_id=worker_id,
                repo_key=target_repo,
                operation=operation,
                required=decision.required,
                granted=decision.granted,
            )
        return decision

    def _load_grant(self, grant_id):
        record = self.store.get(NAMESPACE_GITHUB_GRANTS, grant_id)
        if record is None:
            raise GithubError(
                REASON_CREDENTIAL_INVALID,
                "凭据授权不存在：%r" % (grant_id,),
                grant_id=grant_id,
            )
        return validate_grant(record)

    def _load_binding(self, binding_id):
        if not isinstance(binding_id, str) or not re.match(BINDING_ID_PATTERN, binding_id):
            raise GithubError(
                REASON_BINDING_UNBOUND,
                "绑定 ID 非法：%r" % (binding_id,),
                binding_id=binding_id,
            )
        record = self.store.get(NAMESPACE_GITHUB_BINDINGS, binding_id)
        if record is None:
            raise GithubError(
                REASON_BINDING_UNBOUND,
                "仓库绑定不存在：%s" % binding_id,
                binding_id=binding_id,
            )
        return validate_binding_record(record)

    def _find_binding(self, target_repo, worker_id=None):
        for raw in self.store.list_values(NAMESPACE_GITHUB_BINDINGS):
            record = validate_binding_record(raw)
            if record["repo_key"] != target_repo:
                continue
            if worker_id is not None and record["worker_id"] != worker_id:
                continue
            return record
        return None

    def _require_live_grant(self, grant):
        now = self._now()
        if grant.get("revoked_at") is not None:
            raise GithubError(
                REASON_CREDENTIAL_INVALID,
                "凭据已撤销：%s" % grant.get("revoked_at"),
                grant_id=grant.get("grant_id"),
            )
        if parse_datetime(now) >= parse_datetime(grant.get("expires_at")):
            raise GithubError(
                REASON_CREDENTIAL_INVALID,
                "凭据窗口已过期：%s" % grant.get("expires_at"),
                grant_id=grant.get("grant_id"),
                now=now,
            )
        return grant

    def _require_token_for_binding(self, binding, token):
        """凭据核验：授权仍在窗口内 + 令牌指纹与绑定记录一致。"""
        grant = self._load_grant(binding["credential"]["grant_id"])
        verify_grant(grant, token, OP_READ_FILE, now=self._now(), catalog=self.catalog)
        if grant["token_fingerprint"] != binding["credential"]["token_fingerprint"]:
            raise GithubError(
                REASON_CREDENTIAL_INVALID,
                "绑定记录与授权指纹不一致（凭据漂移）",
                binding_id=binding["binding_id"],
                grant_id=grant["grant_id"],
            )
        return grant

    # ---- 授权与绑定（GH-001）----

    def authorize(self, worker_id, token, ttl_seconds=None, scopes=None, actor="user"):
        """签发短期只读凭据；返回记录只含指纹，令牌明文不落库。"""
        entries = self._permissions(worker_id)
        if not isinstance(entries, (list, tuple)) or SCOPE_READ not in entries:
            raise GithubError(
                REASON_PERMISSION_DENIED,
                "身份缺少 %s 授权，拒绝签发 GitHub 凭据" % SCOPE_READ,
                worker_id=worker_id,
            )
        grant = issue_grant(
            self.catalog, worker_id, token, now=self._now(), ttl_seconds=ttl_seconds,
            scopes=scopes,
        )
        grant["history"].append(
            {"at": grant["issued_at"], "action": "authorized", "actor": str(actor)}
        )
        grant = seal(grant)
        self.store.put(NAMESPACE_GITHUB_GRANTS, grant["grant_id"], grant)
        return copy.deepcopy(grant)

    def bind(self, grant_id, owner, repo, default_branch=None, token=None, actor="user"):
        """登记目标仓（owner/repo/默认分支）；同一仓重复绑定幂等返回既有记录。"""
        grant = self._require_live_grant(self._load_grant(grant_id))
        key = repo_key(owner, repo)
        self._require_permission(grant["worker_id"], key, OP_READ_FILE)
        branch = default_branch
        if branch is None:
            if token is None:
                raise GithubError(
                    REASON_CREDENTIAL_REQUIRED,
                    "未给出 default_branch 时必须携带令牌向 GitHub 查询默认分支",
                    grant_id=grant_id,
                )
            meta = self.client.get_json("/repos/%s" % key, token=token)
            branch = meta.get("default_branch")
            if not isinstance(branch, str) or not branch.strip():
                raise GithubError(
                    REASON_API_ERROR,
                    "GitHub 未返回默认分支：%s" % key,
                    repo_key=key,
                )
        existing = self._find_binding(key)
        now = parse_timestamp(self._now())
        if existing is not None:
            if existing["worker_id"] != grant["worker_id"]:
                raise GithubError(
                    REASON_REPO_ALREADY_BOUND,
                    "目标仓已被其他 Worker 绑定：%s" % key,
                    repo_key=key,
                    binding_id=existing["binding_id"],
                    owner_worker=existing["worker_id"],
                )
            # 同一 Worker 重新绑定：沿用原绑定 ID，刷新凭据窗口与默认分支（幂等）
            existing["status"] = STATUS_ACTIVE
            existing["default_branch"] = branch
            existing["scopes"] = list(grant["scopes"])
            existing["credential"] = self._credential_of(grant)
            existing["updated_at"] = now
            existing["history"].append(
                {"at": now, "action": "rebound", "actor": str(actor)}
            )
            sealed = validate_binding_record(seal(existing))
            self.store.put(NAMESPACE_GITHUB_BINDINGS, sealed["binding_id"], sealed)
            return copy.deepcopy(sealed)
        record = {
            "schema_version": SCHEMA_VERSION,
            "binding_id": new_binding_id(),
            "worker_id": grant["worker_id"],
            "repo_key": key,
            "owner": key.split("/")[0],
            "repo": key.split("/")[1],
            "default_branch": branch,
            "scopes": list(grant["scopes"]),
            "credential": self._credential_of(grant),
            "status": STATUS_ACTIVE,
            "bound_at": now,
            "updated_at": now,
            "history": [{"at": now, "action": "bound", "actor": str(actor)}],
        }
        sealed = validate_binding_record(seal(record))
        self.store.put(NAMESPACE_GITHUB_BINDINGS, sealed["binding_id"], sealed)
        return copy.deepcopy(sealed)

    @staticmethod
    def _credential_of(grant):
        return {
            "grant_id": grant["grant_id"],
            "token_fingerprint": grant["token_fingerprint"],
            "issued_at": grant["issued_at"],
            "expires_at": grant["expires_at"],
        }

    def status(self, binding_id):
        """绑定状态查询：返回持久字段 + 凭据/可读性派生判断。"""
        record = self._load_binding(binding_id)
        now = parse_datetime(self._now())
        expired = now >= parse_datetime(record["credential"]["expires_at"])
        view = copy.deepcopy(record)
        view["credential_status"] = "expired" if expired else "active"
        view["readable"] = record["status"] == STATUS_ACTIVE and not expired
        return view

    def list_bindings(self, worker_id=None):
        records = [
            validate_binding_record(raw)
            for raw in self.store.list_values(NAMESPACE_GITHUB_BINDINGS)
        ]
        if worker_id is not None:
            records = [item for item in records if item["worker_id"] == worker_id]
        return [copy.deepcopy(item) for item in records]

    def unbind(self, binding_id, actor="user"):
        record = self._load_binding(binding_id)
        if record["status"] == STATUS_UNBOUND:
            return copy.deepcopy(record)
        now = parse_timestamp(self._now())
        record["status"] = STATUS_UNBOUND
        record["updated_at"] = now
        record["history"].append(
            {"at": now, "action": "unbound", "actor": str(actor)}
        )
        sealed = validate_binding_record(seal(record))
        self.store.put(NAMESPACE_GITHUB_BINDINGS, sealed["binding_id"], sealed)
        return copy.deepcopy(sealed)

    # ---- 读取（GH-002 / GH-003）----

    def _prepare_read(self, binding_id, operation, token):
        if operation not in READ_OPERATIONS:
            raise GithubError(
                REASON_WRITE_FORBIDDEN,
                "只读网关拒绝该操作：%r（写操作归 M7 任务 31）" % (operation,),
                operation=operation,
            )
        binding = self._load_binding(binding_id)
        if binding["status"] != STATUS_ACTIVE:
            raise GithubError(
                REASON_BINDING_UNBOUND,
                "仓库绑定已解绑，拒绝读取：%s" % binding_id,
                binding_id=binding_id,
                status=binding["status"],
            )
        self._require_permission(binding["worker_id"], binding["repo_key"], operation)
        self._require_token_for_binding(binding, token)
        return binding

    def _resolve_commit(self, binding, ref, token):
        """把分支/标签/简称解析为完整 40 位 commit sha（留证只接受完整值）。"""
        target = normalize_ref_prefix(ref or binding["default_branch"])
        meta = self.client.get_json(
            "/repos/%s/commits/%s" % (binding["repo_key"], quote_ref(target)),
            token=token,
        )
        sha = meta.get("sha")
        return sha, target

    def _read(self, binding_id, operation, path, ref, token, task_id=None, ref_kind=None):
        binding = self._prepare_read(binding_id, operation, token)
        path = normalize_path(path)
        sha, target = self._resolve_commit(binding, ref, token)
        sha = normalize_commit_sha(sha)
        kind = ref_kind or ref_kind_of(target)
        if operation == OP_READ_TREE:
            entries, size, content_sha256 = self._fetch_tree(binding, sha, path, token)
            body = {"entries": entries}
        else:
            content, size, content_sha256 = self._fetch_file(binding, sha, path, token)
            body = {"content": content}
        evidence = self._record_evidence(
            binding=binding,
            operation=operation,
            path=path,
            ref=target,
            ref_kind=kind,
            commit_sha=sha,
            content_sha256=content_sha256,
            size=size,
            task_id=task_id,
        )
        result = {
            "binding_id": binding["binding_id"],
            "repo_key": binding["repo_key"],
            "operation": operation,
            "path": path,
            "ref": target,
            "ref_kind": kind,
            "commit_sha": sha,
            "size": size,
            "evidence_id": evidence["evidence_id"],
            "memory_entry_id": evidence["memory_entry_id"],
        }
        result.update(body)
        return result

    def _fetch_file(self, binding, sha, path, token):
        if not path:
            raise GithubError(
                REASON_INVALID_REQUEST, "读取文件必须给出仓库内路径", binding_id=binding["binding_id"]
            )
        payload = self.client.get_json(
            "/repos/%s/contents/%s" % (binding["repo_key"], quote_path(path)),
            params={"ref": sha},
            token=token,
        )
        if payload.get("type") != "file":
            raise GithubError(
                REASON_API_ERROR,
                "目标路径不是文件：%s@%s" % (path, sha),
                path=path,
                commit_sha=sha,
            )
        if payload.get("encoding") != "base64" or not isinstance(payload.get("content"), str):
            raise GithubError(
                REASON_API_ERROR,
                "GitHub 内容响应缺少 base64 正文：%s@%s" % (path, sha),
                path=path,
                commit_sha=sha,
            )
        try:
            raw = base64.b64decode(payload["content"], validate=False)
            text = raw.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise GithubError(
                REASON_API_ERROR,
                "GitHub 内容响应无法解析为 UTF-8 文本：%s@%s" % (path, sha),
                path=path,
                commit_sha=sha,
            )
        size = payload.get("size")
        if isinstance(size, int) and not isinstance(size, bool) and size != len(raw):
            raise GithubError(
                REASON_API_ERROR,
                "内容长度与响应声明不一致（半写/截断）：%s@%s" % (path, sha),
                path=path,
                commit_sha=sha,
                declared=size,
                actual=len(raw),
            )
        return text, len(raw), hashlib.sha256(raw).hexdigest()

    def _fetch_tree(self, binding, sha, path, token):
        payload = self.client.get_json(
            "/repos/%s/git/trees/%s" % (binding["repo_key"], quote_ref(sha)),
            params={"recursive": "1"},
            token=token,
        )
        if payload.get("truncated"):
            raise GithubError(
                REASON_API_ERROR,
                "GitHub 文件树响应被截断，拒绝以不完整结果留证：%s@%s"
                % (binding["repo_key"], sha),
                commit_sha=sha,
            )
        raw_entries = payload.get("tree")
        if not isinstance(raw_entries, list):
            raise GithubError(
                REASON_API_ERROR, "GitHub 文件树响应缺少 tree 列表", commit_sha=sha
            )
        entries = []
        for item in raw_entries:
            if not isinstance(item, dict):
                raise GithubError(
                    REASON_API_ERROR, "文件树条目必须是对象", commit_sha=sha
                )
            entry_path = item.get("path")
            if not isinstance(entry_path, str) or not entry_path.strip():
                raise GithubError(
                    REASON_API_ERROR, "文件树条目缺少 path", commit_sha=sha
                )
            entries.append(
                {
                    "path": entry_path,
                    "type": item.get("type", "blob"),
                    "size": item.get("size", 0),
                }
            )
        if len(entries) > self.catalog.max_tree_entries:
            raise GithubError(
                REASON_API_ERROR,
                "文件树条目数超出上限（%d > %d），拒绝截断留证"
                % (len(entries), self.catalog.max_tree_entries),
                commit_sha=sha,
                max_tree_entries=self.catalog.max_tree_entries,
            )
        if path:
            prefix = path.rstrip("/") + "/"
            entries = [
                entry for entry in entries if entry["path"] == path or entry["path"].startswith(prefix)
            ]
            if not entries:
                raise GithubError(
                    REASON_NOT_FOUND,
                    "指定路径下没有条目：%s@%s" % (path, sha),
                    path=path,
                    commit_sha=sha,
                )
        canonical = json.dumps(
            entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return entries, len(entries), hashlib.sha256(canonical).hexdigest()

    def read_file(self, binding_id, path, ref=None, token=None, task_id=None):
        """读取文件内容（ref 为空时取绑定仓默认分支，返回完整 commit sha）。"""
        return self._read(binding_id, OP_READ_FILE, path, ref, token, task_id=task_id)

    def read_tree(self, binding_id, path="", ref=None, token=None, task_id=None):
        """读取文件树（可指定目录前缀）；不完整响应拒绝留证。"""
        return self._read(binding_id, OP_READ_TREE, path, ref, token, task_id=task_id)

    def read_commit(self, binding_id, commit_sha, path, token=None, task_id=None):
        """按指定 commit 读取内容（GH-003）；ref_kind 固定记为 commit。"""
        if not isinstance(commit_sha, str) or not commit_sha.strip():
            raise GithubError(
                REASON_INVALID_REQUEST, "指定 commit 读取必须给出 commit_sha"
            )
        normalized_sha = commit_sha.strip().lower()
        if not SHA_PREFIX_PATTERN.match(normalized_sha):
            raise GithubError(
                REASON_INVALID_REQUEST,
                "指定 commit 读取的 commit_sha 必须是 7~40 位 hex（不接受分支/标签名）：%r"
                % (commit_sha,),
                commit_sha=commit_sha,
            )
        return self._read(
            binding_id,
            OP_READ_COMMIT,
            path,
            normalized_sha,
            token,
            task_id=task_id,
            ref_kind=REF_KIND_COMMIT,
        )

    def read_by_repo(self, owner, repo, path, ref=None, token=None, task_id=None):
        """按仓标识读取：未登记绑定的仓直接拒绝（越权用例入口）。"""
        key = repo_key(owner, repo)
        binding = self._find_binding(key)
        if binding is None:
            raise GithubError(
                REASON_REPO_NOT_BOUND,
                "目标仓未绑定，拒绝读取：%s" % key,
                repo_key=key,
            )
        return self.read_file(
            binding["binding_id"], path, ref=ref, token=token, task_id=task_id
        )

    def write_file(self, *args, **kwargs):
        """写操作不在本任务范围（M7 任务 31）：恒拒，用于越权用例。"""
        raise GithubError(
            REASON_WRITE_FORBIDDEN,
            "只读网关不提供写操作（分支/PR/合并归 M7 任务 31）",
            operation="write_file",
        )

    # ---- 读取留证（NFR-006）----

    def _record_evidence(
        self,
        binding,
        operation,
        path,
        ref,
        ref_kind,
        commit_sha,
        content_sha256,
        size,
        task_id=None,
    ):
        project = self._require_project()
        if self.memory is None:
            raise GithubError(
                REASON_EVIDENCE_UNBOUND,
                "未装配记忆通道，无法把读取留证并入项目记忆（NFR-006 游离记录 0）",
                commit_sha=commit_sha,
            )
        evidence_id = new_evidence_id()
        read_at = parse_timestamp(self._now())
        payload = {
            "layer": self.catalog.memory_layer,
            "content": "GitHub 读取留证：%s@%s %s（%s）"
            % (binding["repo_key"], commit_sha, path or "/", operation),
            "topics": ["github_read_evidence", operation],
            "source": {
                "kind": self.catalog.memory_source_kind
                if self.catalog.memory_source_kind
                else DEFAULT_MEMORY_SOURCE_KIND,
                "ref": evidence_id,
                "repo_key": binding["repo_key"],
                "commit_sha": commit_sha,
                "path": path or "/",
            },
            "scope": {"kind": "project", "id": project},
            "binding": {"git_sha": commit_sha, "doc_version": self.default_doc_version},
        }
        try:
            entry = self.memory.add_entry(payload)
        except MemoryError as exc:
            raise GithubError(
                REASON_EVIDENCE_UNBOUND,
                "读取留证并入项目记忆失败：%s" % exc.message,
                commit_sha=commit_sha,
                memory_reason=exc.reason,
            )
        record = {
            "schema_version": SCHEMA_VERSION,
            "evidence_id": evidence_id,
            "binding_id": binding["binding_id"],
            "repo_key": binding["repo_key"],
            "operation": operation,
            "path": path,
            "ref": ref,
            "ref_kind": ref_kind,
            "commit_sha": commit_sha,
            "content_sha256": content_sha256,
            "size": size,
            "worker_id": binding["worker_id"],
            "task_id": task_id,
            "project": project,
            "read_at": read_at,
            "memory_entry_id": entry["entry_id"],
        }
        sealed = validate_evidence(seal(record))
        try:
            self.store.put(NAMESPACE_GITHUB_EVIDENCE, sealed["evidence_id"], sealed)
        except GithubError:
            # 留证未落库即把刚写的记忆条目置为失效，避免留下指向空留证的有效记忆
            try:
                self.memory.expire(entry["entry_id"], reason="github_evidence_write_failed")
            except MemoryError:
                pass
            raise
        return sealed

    def list_evidence(self, binding_id=None):
        records = [
            validate_evidence(raw)
            for raw in self.store.list_values(NAMESPACE_GITHUB_EVIDENCE)
        ]
        if binding_id is not None:
            records = [
                item for item in records if item["binding_id"] == binding_id
            ]
        return [copy.deepcopy(item) for item in records]

    def evidence_integrity(self):
        """留证完整性：完整 sha / 游离（绑定或记忆缺失）/ 记录损坏 三类计数。"""
        binding_ids = set(self.store.list_keys(NAMESPACE_GITHUB_BINDINGS))
        total = 0
        orphan = 0
        unbound_memory = 0
        corrupt = 0
        for raw in self.store.list_values(NAMESPACE_GITHUB_EVIDENCE):
            total += 1
            try:
                record = validate_evidence(raw)
            except GithubError:
                corrupt += 1
                continue
            if record["binding_id"] not in binding_ids:
                orphan += 1
            entry_id = record.get("memory_entry_id")
            if self.memory is None or not entry_id or self.memory.get(entry_id) is None:
                unbound_memory += 1
        return {
            "total": total,
            "with_commit_sha": total - corrupt,
            "orphan": orphan,
            "unbound_memory": unbound_memory,
            "corrupt": corrupt,
        }

    def sample_evidence(self, size=None, token=None):
        """抽样复核：按留证记录的 commit sha 重新向 GitHub 解析，逐条比对。"""
        requested = size or self.catalog.sample_size
        records = self.list_evidence()
        samples = []
        for record in records[:requested]:
            binding = self._prepare_read(
                record["binding_id"], record["operation"], token
            )
            resolved, _ = self._resolve_commit(binding, record["commit_sha"], token)
            resolved_sha = normalize_commit_sha(resolved)
            samples.append(
                {
                    "evidence_id": record["evidence_id"],
                    "recorded_sha": record["commit_sha"],
                    "resolved_sha": resolved_sha,
                    "ok": resolved_sha == record["commit_sha"],
                }
            )
        return {
            "requested": requested,
            "checked": len(samples),
            "ok": bool(samples) and all(item["ok"] for item in samples),
            "samples": samples,
        }


__all__ = ["GithubManager"]