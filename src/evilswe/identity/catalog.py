"""属性目录（NFR-004 扩展点）：字段定义由配置声明，内核代码不硬编码属性清单。

新增一个身份属性 = 向 `config/identity-attributes.json` 追加一条声明，
无需修改本模块或其它微核代码。
"""

import json
import os

from .constants import SUPPORTED_ATTRIBUTE_TYPES
from .errors import CatalogError, IdentityError, REASON_INVALID_ATTRIBUTE

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "identity-attributes.json")

# SRS v1.0 §4.2 十项基本属性：配置可新增属性，但不可删除这十项
BASELINE_ATTRIBUTES = (
    "identity",
    "soul",
    "department",
    "role",
    "level",
    "capability",
    "memory",
    "permission",
    "model",
    "experience",
)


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


class AttributeSpec:
    """单条属性声明。"""

    __slots__ = ("name", "type", "required", "mutable", "default", "description")

    def __init__(self, name, type, required, mutable, default, description):
        self.name = name
        self.type = type
        self.required = required
        self.mutable = mutable
        self.default = default
        self.description = description

    def as_dict(self):
        return {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "mutable": self.mutable,
            "default": self.default,
            "description": self.description,
        }

    def __repr__(self):
        return "AttributeSpec(%r)" % (self.name,)


class AttributeCatalog:
    """已校验的属性目录。"""

    def __init__(self, specs, source=""):
        self._specs = tuple(specs)
        self._by_name = {spec.name: spec for spec in self._specs}
        self.source = source

    @classmethod
    def from_dict(cls, data, source=""):
        if not isinstance(data, dict):
            raise CatalogError("属性目录顶层必须是对象", source=source)
        entries = data.get("attributes")
        if not isinstance(entries, list) or not entries:
            raise CatalogError("属性目录缺少非空 attributes 列表", source=source)

        specs = []
        seen = set()
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise CatalogError("第 %d 条属性声明不是对象" % index, source=source)
            name = entry.get("name")
            if not isinstance(name, str) or not name.strip():
                raise CatalogError("第 %d 条属性声明缺少合法 name" % index, source=source)
            name = name.strip()
            if name in seen:
                raise CatalogError("属性名重复：%s" % name, source=source)
            seen.add(name)

            type_name = entry.get("type")
            if type_name not in SUPPORTED_ATTRIBUTE_TYPES:
                raise CatalogError(
                    "属性 %s 的 type 非法：%r（支持 %s）"
                    % (name, type_name, "/".join(SUPPORTED_ATTRIBUTE_TYPES)),
                    source=source,
                )
            for flag in ("required", "mutable"):
                if not isinstance(entry.get(flag), bool):
                    raise CatalogError(
                        "属性 %s 的 %s 必须是布尔值" % (name, flag), source=source
                    )
            description = entry.get("description")
            if not isinstance(description, str) or not description.strip():
                raise CatalogError("属性 %s 缺少 description" % name, source=source)

            default = entry.get("default")
            if default is not None and not _is_type(default, type_name):
                raise CatalogError(
                    "属性 %s 的 default 与声明类型 %s 不符：%r"
                    % (name, type_name, default),
                    source=source,
                )

            specs.append(
                AttributeSpec(
                    name=name,
                    type=type_name,
                    required=entry["required"],
                    mutable=entry["mutable"],
                    default=default,
                    description=description.strip(),
                )
            )

        missing = [name for name in BASELINE_ATTRIBUTES if name not in seen]
        if missing:
            raise CatalogError(
                "属性目录缺失 SRS §4.2 基线属性：%s" % ",".join(missing), source=source
            )

        return cls(specs, source=source)

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError as exc:
            raise CatalogError("属性目录不可读：%s" % exc, source=path)
        except ValueError as exc:
            raise CatalogError("属性目录不是合法 JSON：%s" % exc, source=path)
        return cls.from_dict(data, source=path)

    @property
    def attributes(self):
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
        """校验属性名已声明且值类型匹配；不匹配抛 invalid_attribute。"""
        spec = self.get(name)
        if spec is None:
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE, "属性未在属性目录声明：%r" % (name,), attribute=name
            )
        if not _is_type(value, spec.type):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "属性 %s 期望 %s，实际 %s" % (name, spec.type, type(value).__name__),
                attribute=name,
                expected=spec.type,
                actual=type(value).__name__,
            )
        return value