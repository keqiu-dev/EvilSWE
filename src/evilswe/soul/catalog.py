"""SOUL 头部字段目录（NFR-004 扩展点）：字段定义由配置声明，微核代码不硬编码字段清单。

新增一个 SOUL 头部字段 = 向 `config/soul-fields.json` 追加一条声明，
无需修改本模块或其它微核代码（≤1 人日口径的扩展点）。
"""

import json
import os

from ..identity.catalog import REPO_ROOT
from .constants import BASELINE_SOUL_FIELDS, SOUL_SCHEMA_VERSION, SUPPORTED_FIELD_TYPES
from .errors import (
    REASON_INVALID_SOUL_FIELD,
    SoulCatalogError,
    SoulError,
)

DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "soul-fields.json")


def _is_type(value, name):
    if name == "string":
        return isinstance(value, str)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "list":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    return False


class SoulFieldSpec:
    """单条 SOUL 头部字段声明。"""

    __slots__ = ("name", "type", "required", "description")

    def __init__(self, name, type, required, description):
        self.name = name
        self.type = type
        self.required = required
        self.description = description

    def as_dict(self):
        return {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "description": self.description,
        }

    def __repr__(self):
        return "SoulFieldSpec(%r)" % (self.name,)


class SoulFieldCatalog:
    """已校验的 SOUL 头部字段目录。"""

    def __init__(self, specs, source=""):
        self._specs = tuple(specs)
        self._by_name = {spec.name: spec for spec in self._specs}
        self.source = source

    @classmethod
    def from_dict(cls, data, source=""):
        if not isinstance(data, dict):
            raise SoulCatalogError("字段目录顶层必须是对象", source=source)
        schema_version = data.get("schema_version", SOUL_SCHEMA_VERSION)
        if (
            not isinstance(schema_version, int)
            or isinstance(schema_version, bool)
            or schema_version != SOUL_SCHEMA_VERSION
        ):
            raise SoulCatalogError(
                "不支持的字段目录 schema_version：%r（当前支持 %d）"
                % (schema_version, SOUL_SCHEMA_VERSION),
                source=source,
            )
        entries = data.get("fields")
        if not isinstance(entries, list) or not entries:
            raise SoulCatalogError("字段目录缺少非空 fields 列表", source=source)

        specs = []
        seen = set()
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise SoulCatalogError("第 %d 条字段声明不是对象" % index, source=source)
            name = entry.get("name")
            if not isinstance(name, str) or not name.strip():
                raise SoulCatalogError("第 %d 条字段声明缺少合法 name" % index, source=source)
            name = name.strip()
            if name in seen:
                raise SoulCatalogError("字段名重复：%s" % name, source=source)
            seen.add(name)

            type_name = entry.get("type")
            if type_name not in SUPPORTED_FIELD_TYPES:
                raise SoulCatalogError(
                    "字段 %s 的 type 非法：%r（支持 %s）"
                    % (name, type_name, "/".join(SUPPORTED_FIELD_TYPES)),
                    source=source,
                )
            required = entry.get("required")
            if not isinstance(required, bool):
                raise SoulCatalogError(
                    "字段 %s 的 required 必须是布尔值" % name, source=source
                )
            description = entry.get("description")
            if not isinstance(description, str) or not description.strip():
                raise SoulCatalogError("字段 %s 缺少 description" % name, source=source)

            specs.append(
                SoulFieldSpec(
                    name=name,
                    type=type_name,
                    required=required,
                    description=description.strip(),
                )
            )

        by_name = {spec.name: spec for spec in specs}
        missing = [name for name in BASELINE_SOUL_FIELDS if name not in by_name]
        if missing:
            raise SoulCatalogError(
                "字段目录缺失 SRS §4.3 基线字段：%s" % ",".join(missing), source=source
            )
        optional_baseline = [
            name for name in BASELINE_SOUL_FIELDS if not by_name[name].required
        ]
        if optional_baseline:
            raise SoulCatalogError(
                "SRS §4.3 基线字段必须声明为必填：%s" % ",".join(optional_baseline),
                source=source,
            )

        return cls(specs, source=source)

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError as exc:
            raise SoulCatalogError("字段目录不可读：%s" % exc, source=path)
        except ValueError as exc:
            raise SoulCatalogError("字段目录不是合法 JSON：%s" % exc, source=path)
        return cls.from_dict(data, source=path)

    @property
    def fields(self):
        return self._specs

    @property
    def names(self):
        return tuple(spec.name for spec in self._specs)

    @property
    def required_names(self):
        return tuple(spec.name for spec in self._specs if spec.required)

    def get(self, name):
        return self._by_name.get(name)

    def validate(self, name, value):
        """校验字段已声明且值类型匹配；不匹配抛 invalid_soul_field。"""
        spec = self.get(name)
        if spec is None:
            raise SoulError(
                REASON_INVALID_SOUL_FIELD, "字段未在 SOUL 目录声明：%r" % (name,), field=name
            )
        if not _is_type(value, spec.type):
            raise SoulError(
                REASON_INVALID_SOUL_FIELD,
                "字段 %s 期望 %s，实际 %s" % (name, spec.type, type(value).__name__),
                field=name,
                expected=spec.type,
                actual=type(value).__name__,
            )
        return value
