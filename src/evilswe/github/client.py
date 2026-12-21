"""GitHub 内容 API 客户端：默认 HTTPS 实现 + 确定性内存替身（测试/演示用）。

默认实现只发出只读 GET，令牌仅放在请求头，**不进入 URL、异常信息与返回值**，
异常一律折算为稳定原因码（NFR-003）。替身按同一响应形态回答固定仓库快照，
用于不消耗真实仓库配额的测试与演示（技术约束：mock GitHub API）。
"""

import base64
import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen

from .errors import (
    REASON_API_ERROR,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REQUIRED,
    REASON_GATEWAY_UNAVAILABLE,
    REASON_INVALID_REQUEST,
    REASON_NOT_FOUND,
    GithubError,
)

USER_AGENT = "evilswe-github-gateway/1.0"

_CONTENTS_RE = re.compile(r"^/repos/([^/]+)/([^/]+)/contents/(.*)$")
_TREE_RE = re.compile(r"^/repos/([^/]+)/([^/]+)/git/trees/(.+)$")
_COMMIT_RE = re.compile(r"^/repos/([^/]+)/([^/]+)/commits/(.+)$")
_REPO_RE = re.compile(r"^/repos/([^/]+)/([^/]+)$")


def blob_sha(content_bytes):
    """GitHub blob sha 口径：sha1('blob <size>\\0' + content)。"""
    header = ("blob %d\0" % len(content_bytes)).encode("utf-8")
    return hashlib.sha1(header + content_bytes).hexdigest()


class UrllibGithubClient:
    """默认客户端：只读 GET `api.github.com`，令牌仅置请求头。"""

    def __init__(self, base_url="https://api.github.com", api_version="2022-11-28", timeout=10):
        self.base_url = base_url.rstrip("/")
        self.api_version = api_version
        self.timeout = timeout

    def get_json(self, path, params=None, token=None):
        if not isinstance(path, str) or not path.startswith("/"):
            raise GithubError(REASON_INVALID_REQUEST, "API 路径必须以 / 开头：%r" % (path,))
        if not isinstance(token, str) or not token.strip():
            raise GithubError(
                REASON_CREDENTIAL_REQUIRED, "访问 GitHub API 必须提供令牌（未授权不发起请求）"
            )
        url = self.base_url + path
        if params:
            url = "%s?%s" % (url, urlencode(params))
        request = Request(url)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", self.api_version)
        request.add_header("User-Agent", USER_AGENT)
        # 令牌只进请求头；异常与返回值都不带它
        request.add_header("Authorization", "Bearer %s" % token)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            if exc.code == 404:
                raise GithubError(
                    REASON_NOT_FOUND,
                    "GitHub 资源不存在（404）：%s" % path,
                    path=path,
                    status=404,
                )
            if exc.code in (401, 403):
                raise GithubError(
                    REASON_CREDENTIAL_INVALID,
                    "GitHub 凭据或配额被拒（HTTP %d）：%s" % (exc.code, path),
                    path=path,
                    status=exc.code,
                )
            raise GithubError(
                REASON_API_ERROR,
                "GitHub API 返回错误（HTTP %d）：%s" % (exc.code, path),
                path=path,
                status=exc.code,
            )
        except (URLError, OSError) as exc:
            raise GithubError(
                REASON_GATEWAY_UNAVAILABLE,
                "GitHub API 不可达：%s" % type(exc).__name__,
                path=path,
            )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise GithubError(
                REASON_API_ERROR, "GitHub API 响应不是合法 JSON：%s" % path, path=path
            )
        if not isinstance(data, dict):
            raise GithubError(
                REASON_API_ERROR, "GitHub API 响应必须是对象：%s" % path, path=path
            )
        return data


class MockGithubClient:
    """确定性内存替身：按内容 API 响应形态回答固定仓库快照（不联网、不耗配额）。

    `repositories` 形如::

        {"octo/demo": {"default_branch": "main",
                       "branches": {"main": "<40 位 sha>"},
                       "commits": {"<40 位 sha>": {"files": {"README.md": "内容"}}}}}
    """

    def __init__(self, repositories):
        if not isinstance(repositories, dict):
            raise GithubError(REASON_INVALID_REQUEST, "mock 仓库快照必须是对象")
        self.repositories = repositories
        self.requests = []

    # ---- 内部 ----

    def _repository(self, owner, repo):
        key = "%s/%s" % (owner, repo)
        snapshot = self.repositories.get(key)
        if snapshot is None:
            raise GithubError(
                REASON_NOT_FOUND, "仓库未登记：%s（404）" % key, repo_key=key
            )
        return key, snapshot

    @staticmethod
    def _resolve(snapshot, ref):
        branches = snapshot.get("branches") or {}
        if ref in branches:
            return branches[ref]
        commits = snapshot.get("commits") or {}
        if ref in commits:
            return ref
        matches = [sha for sha in commits if sha.startswith(ref)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise GithubError(
                REASON_INVALID_REQUEST, "ref 前缀不唯一：%r" % (ref,), ref=ref
            )
        raise GithubError(REASON_NOT_FOUND, "ref 不存在：%r（404）" % (ref,), ref=ref)

    @staticmethod
    def _files(snapshot, sha):
        commit = (snapshot.get("commits") or {}).get(sha)
        if commit is None:
            raise GithubError(REASON_NOT_FOUND, "commit 不存在：%s" % sha, commit_sha=sha)
        return commit.get("files") or {}

    # ---- 公共接口 ----

    def get_json(self, path, params=None, token=None):
        self.requests.append(path)
        if not isinstance(token, str) or not token.strip():
            raise GithubError(
                REASON_CREDENTIAL_REQUIRED, "未授权请求被拒：缺少令牌（401）", path=path
            )
        match = _CONTENTS_RE.match(path)
        if match:
            owner, repo, raw_path = match.groups()
            key, snapshot = self._repository(owner, repo)
            ref = (params or {}).get("ref")
            if not isinstance(ref, str) or not ref.strip():
                ref = snapshot.get("default_branch")
            sha = self._resolve(snapshot, ref)
            file_path = unquote(raw_path).strip("/")
            files = self._files(snapshot, sha)
            if file_path not in files:
                raise GithubError(
                    REASON_NOT_FOUND,
                    "仓库内路径不存在：%s@%s（404）" % (file_path, sha),
                    repo_key=key,
                    path=file_path,
                    commit_sha=sha,
                )
            content = files[file_path]
            if not isinstance(content, str):
                raise GithubError(
                    REASON_API_ERROR, "快照内容必须是文本：%s" % file_path, path=file_path
                )
            payload = content.encode("utf-8")
            return {
                "type": "file",
                "path": file_path,
                "sha": blob_sha(payload),
                "size": len(payload),
                "encoding": "base64",
                "content": base64.b64encode(payload).decode("ascii"),
            }
        match = _TREE_RE.match(path)
        if match:
            owner, repo, raw_ref = match.groups()
            key, snapshot = self._repository(owner, repo)
            sha = self._resolve(snapshot, unquote(raw_ref))
            files = self._files(snapshot, sha)
            tree = [
                {
                    "path": file_path,
                    "type": "blob",
                    "size": len(content.encode("utf-8")),
                    "sha": blob_sha(content.encode("utf-8")),
                }
                for file_path, content in sorted(files.items())
            ]
            return {"sha": sha, "tree": tree, "truncated": False}
        match = _COMMIT_RE.match(path)
        if match:
            owner, repo, raw_ref = match.groups()
            key, snapshot = self._repository(owner, repo)
            sha = self._resolve(snapshot, unquote(raw_ref))
            return {"sha": sha, "commit": {"message": "snapshot commit %s" % sha}}
        match = _REPO_RE.match(path)
        if match:
            owner, repo = match.groups()
            key, snapshot = self._repository(owner, repo)
            return {
                "full_name": key,
                "default_branch": snapshot.get("default_branch", "main"),
                "private": True,
            }
        raise GithubError(REASON_NOT_FOUND, "替身未实现该 API：%s" % path, path=path)


def quote_path(path):
    """仓库路径分段转义（保留 / 分隔，编码空格等字符）。"""
    return "/".join(quote(segment, safe="") for segment in path.split("/"))


def quote_ref(ref):
    return quote(ref, safe="")


__all__ = [
    "MockGithubClient",
    "UrllibGithubClient",
    "blob_sha",
    "quote_path",
    "quote_ref",
]