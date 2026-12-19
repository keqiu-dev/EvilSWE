"""黑板存储：只追加消息日志 + 空间元数据原子写（ADR-0005 方案 A）。

日志是唯一事实来源：`spaces/<space_id>.jsonl` 一行一条消息，写入只追加，
seq 由日志尾部末条的 seq + 1 得到（O(1)，不做全量重放）；并发写经 flock 串行。
空间元数据 `spaces/<space_id>.json` 沿用组织构件的原子写（tmp + fsync + os.replace）。
"""

import errno
import json
import os
import re
import threading

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - 非 POSIX 平台退化为进程内可用
    fcntl = None

from .constants import (
    JOURNAL_LOCK_SUFFIX,
    JOURNAL_SUFFIX,
    METADATA_SUFFIX,
    SPACE_ID_PATTERN,
    SPACES_DIRNAME,
)
from .errors import BlackboardStoreError

_TAIL_BLOCK = 8192


class BlackboardStore:
    """黑板空间与消息日志的持久化入口。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        self.spaces_dir = os.path.join(self.base_dir, SPACES_DIRNAME)
        os.makedirs(self.spaces_dir, exist_ok=True)

    # ---- 路径 ----

    def _require_space_id(self, space_id):
        if not isinstance(space_id, str) or not re.match(SPACE_ID_PATTERN, space_id):
            raise BlackboardStoreError(
                "非法空间 ID（路径安全）：%r" % (space_id,), space_id=space_id
            )
        return space_id

    def journal_path(self, space_id):
        space_id = self._require_space_id(space_id)
        return os.path.join(self.spaces_dir, space_id + JOURNAL_SUFFIX)

    def metadata_path(self, space_id):
        space_id = self._require_space_id(space_id)
        return os.path.join(self.spaces_dir, space_id + METADATA_SUFFIX)

    def lock_path(self, space_id):
        space_id = self._require_space_id(space_id)
        return os.path.join(self.spaces_dir, "." + space_id + JOURNAL_LOCK_SUFFIX)

    # ---- 空间元数据 ----

    def exists(self, space_id):
        return os.path.isfile(self.metadata_path(space_id))

    def list_space_ids(self):
        suffix = METADATA_SUFFIX
        ids = []
        for name in os.listdir(self.spaces_dir):
            if name.startswith(".") or not name.endswith(suffix):
                continue
            space_id = name[: -len(suffix)]
            if re.match(SPACE_ID_PATTERN, space_id):
                ids.append(space_id)
        return sorted(ids)

    def save_space(self, record):
        """空间元数据原子写：同目录唯一 tmp + fsync + `os.replace`。

        tmp 名按进程/线程唯一：并发 `sync_members` 争用同一个固定 `.tmp`
        会互相截断或在 replace 后取不到文件，原子性失效。
        """
        space_id = self._require_space_id(record.get("space_id"))
        payload = json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2)
        path = self.metadata_path(space_id)
        tmp = "%s.tmp.%d.%d" % (path, os.getpid(), threading.get_ident())
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(payload + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except OSError as exc:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise BlackboardStoreError(
                "空间元数据写入失败：%s" % exc, space_id=space_id
            )
        return path

    def load_space(self, space_id):
        path = self.metadata_path(space_id)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as fh:
                record = json.load(fh)
        except (OSError, ValueError) as exc:
            raise BlackboardStoreError(
                "空间元数据不可读：%s" % exc, space_id=space_id
            )
        if not isinstance(record, dict):
            raise BlackboardStoreError("空间元数据必须是对象", space_id=space_id)
        return record

    def remove_space(self, space_id):
        path = self.metadata_path(space_id)
        try:
            os.remove(path)
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                raise BlackboardStoreError(
                    "空间元数据删除失败：%s" % exc, space_id=space_id
                )
        return not os.path.isfile(path)

    # ---- 消息日志 ----

    def append_message(self, message):
        """追加一条消息并分配 seq；返回带 seq 的落盘副本。"""
        if not isinstance(message, dict):
            raise BlackboardStoreError(
                "消息必须是对象", got=type(message).__name__
            )
        space_id = message.get("space_id")
        if not isinstance(space_id, str) or not re.match(SPACE_ID_PATTERN, space_id):
            raise BlackboardStoreError(
                "消息缺少合法的 space_id：%r" % (space_id,), space_id=space_id
            )
        if not message.get("message_id"):
            raise BlackboardStoreError("消息缺少 message_id", space_id=space_id)

        path = self.journal_path(space_id)
        with self._exclusive_lock(space_id):
            seq = self.last_seq(space_id) + 1
            stored = dict(message)
            stored["seq"] = seq
            line = json.dumps(stored, ensure_ascii=False, sort_keys=True) + "\n"
            try:
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
            except OSError as exc:
                raise BlackboardStoreError(
                    "消息追加失败：%s" % exc, space_id=space_id
                )
        return stored

    def read_messages(self, space_id, since_seq=0, limit=None):
        """按落盘顺序读出消息；`since_seq` 为下界（不含）。"""
        path = self.journal_path(space_id)
        if not os.path.isfile(path):
            return []
        messages = []
        try:
            with open(path, encoding="utf-8") as fh:
                for lineno, line in enumerate(fh, start=1):
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        message = json.loads(text)
                    except ValueError:
                        raise BlackboardStoreError(
                            "消息日志第 %d 行不可解析（只追加日志被外部破坏）" % lineno,
                            space_id=space_id,
                            line=lineno,
                        )
                    if not isinstance(message, dict):
                        raise BlackboardStoreError(
                            "消息日志第 %d 行不是对象" % lineno,
                            space_id=space_id,
                            line=lineno,
                        )
                    seq = message.get("seq")
                    if not isinstance(seq, int) or isinstance(seq, bool):
                        raise BlackboardStoreError(
                            "消息日志第 %d 行缺少整数 seq" % lineno,
                            space_id=space_id,
                            line=lineno,
                        )
                    if seq <= since_seq:
                        continue
                    messages.append(message)
                    if limit is not None and len(messages) >= limit:
                        break
        except OSError as exc:
            raise BlackboardStoreError("消息日志读取失败：%s" % exc, space_id=space_id)
        return messages

    def last_seq(self, space_id):
        """末条消息的 seq（空空间为 0）；只读文件尾部，成本与日志长度无关。

        末尾记录不可解析（写入中断的半行、被外部破坏的行）时一律 fail-loud：
        静默返回 0 会让下一条消息取到 `seq=1` 与既有记录冲突，空间连同此前
        合法消息永久不可读（append 路径全程不报错）。尾部块无法覆盖末条记录
        （记录长于块大小）时退回整读，同一口径校验末行。
        """
        path = self.journal_path(space_id)
        if not os.path.isfile(path):
            return 0
        try:
            with open(path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                if size == 0:
                    return 0
                block = min(size, _TAIL_BLOCK)
                fh.seek(size - block)
                data = fh.read(block)
        except OSError as exc:
            raise BlackboardStoreError("消息日志读取失败：%s" % exc, space_id=space_id)

        seq = self._parse_last_line(data, space_id)
        if seq is None and size > block:  # 末条记录长于块大小，退回整读
            try:
                with open(path, encoding="utf-8") as fh:
                    lines = [line for line in fh.read().splitlines() if line.strip()]
            except OSError as exc:
                raise BlackboardStoreError("消息日志读取失败：%s" % exc, space_id=space_id)
            if not lines:
                return 0
            seq = self._parse_line(lines[-1], space_id)
        if seq is None:
            # 无可用整读兜底（size ≤ 块大小）：尾部块里没有可比对的末行或末行
            # 不可解析，均不得按「空日志」放行。
            raise BlackboardStoreError(
                "消息日志末行不可解析（只追加日志被外部破坏）", space_id=space_id
            )
        return seq

    def _parse_last_line(self, data, space_id):
        lines = [line for line in data.split(b"\n") if line.strip()]
        if not lines:
            return None
        try:
            record = json.loads(lines[-1].decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(record, dict):
            return None
        seq = record.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
            return None
        return seq

    def _parse_line(self, line, space_id):
        try:
            record = json.loads(line)
        except ValueError:
            raise BlackboardStoreError(
                "消息日志末行不可解析（只追加日志被外部破坏）", space_id=space_id
            )
        seq = record.get("seq") if isinstance(record, dict) else None
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
            raise BlackboardStoreError("消息日志末行缺少整数 seq", space_id=space_id)
        return seq

    def message_count(self, space_id):
        return self.last_seq(space_id)

    # ---- 并发控制 ----

    def _exclusive_lock(self, space_id):
        return _FileLock(self.lock_path(space_id), space_id)


class _FileLock:
    """flock 互斥锁（FD 关闭即释放）；不可用时退化为进程内锁。"""

    _process_lock = None

    def __init__(self, path, space_id):
        self.path = path
        self.space_id = space_id
        self.fh = None
        self._fallback = None

    def __enter__(self):
        if fcntl is None:  # pragma: no cover - 非 POSIX
            if _FileLock._process_lock is None:
                import threading

                _FileLock._process_lock = threading.Lock()
            self._fallback = _FileLock._process_lock
            self._fallback.acquire()
            return self
        try:
            self.fh = open(self.path, "a+")
        except OSError as exc:
            raise BlackboardStoreError(
                "日志锁文件不可打开：%s" % exc, space_id=self.space_id
            )
        try:
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            self.fh.close()
            self.fh = None
            raise BlackboardStoreError(
                "日志锁获取失败：%s" % exc, space_id=self.space_id
            )
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self._fallback is not None:
            self._fallback.release()
            self._fallback = None
            return False
        if self.fh is not None:
            try:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            finally:
                self.fh.close()
                self.fh = None
        return False