"""组织模型目录：字段声明、对象类型与初始组织清单加载（NFR-004 扩展点）。"""

import copy
import json

from .constants import DEFAULT_CONFIG_PATH, SUPPORTED_FIELD_TYPES
from .errors import OrganizationConfigError


def _is_type(value, type_name):
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "list":
        return isinstance(value, list)
    if type_name == "object":
        return isinstance(value, dict)
    return False


class FieldSpec:
    """单条组织字段声明。"""

    __slots__ = ("name", "type", "required", "mutable", "description")

    def __init__(self, name, type, required, mutable, description):
        self.name = name
        self.type = type
        self.required = required
        self.mutable = mutable
        self.description = description

    def as_dict(self):
        return {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "mutable": self.mutable,
            "description": self.description,
        }

    def __repr__(self):
        return "FieldSpec(%r)" % (self.name,)


class KindSpec:
    """一种组织对象类型（department / group）。"""

    __slots__ = ("kind", "id_prefix", "description", "supports_expiry", "supports_parent")

    def __init__(self, kind, id_prefix, description, supports_expiry, supports_parent):
        self.kind = kind
        self.id_prefix = id_prefix
        self.description = description
        self.supports_expiry = supports_expiry
        self.supports_parent = supports_parent

    def __repr__(self):
        return "KindSpec(%r)" % (self.kind,)


class OrganizationCatalog:
    """已校验的组织模型配置。"""

    def __init__(
        self,
        kinds,
        fields,
        initial_departments,
        sample_groups,
        source="",
        description="",
        schema_version=1,
    ):
        self.kinds = dict(kinds)
        self.fields = tuple(fields)
        self.initial_departments = tuple(copy.deepcopy(initial_departments))
        self.sample_groups = tuple(copy.deepcopy(sample_groups))
        self.source = source
        self.description = description
        self.schema_version = schema_version

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise OrganizationConfigError(
                "组织模型配置不可读：%s" % exc, source=path
            )
        return cls.from_dict(data, source=path)

    @classmethod
    def from_dict(cls, data, source=""):
        if not isinstance(data, dict):
            raise OrganizationConfigError("组织模型配置顶层必须是对象", source=source)

        schema_version = data.get("schema_version")
        if not isinstance(schema_version, int) or isinstance(schema_version, bool):
            raise OrganizationConfigError("schema_version 必须为整数", source=source)

        kinds_data = data.get("kinds")
        if not isinstance(kinds_data, dict) or not kinds_data:
            raise OrganizationConfigError("kinds 必须为非空对象", source=source)
        kinds = {}
        for kind_name, kind_entry in kinds_data.items():
            if not isinstance(kind_entry, dict):
                raise OrganizationConfigError(
                    "类型 %s 声明不是对象" % kind_name, source=source
                )
            prefix = kind_entry.get("id_prefix")
            if not isinstance(prefix, str) or not prefix:
                raise OrganizationConfigError(
                    "类型 %s 缺少合法 id_prefix" % kind_name, source=source
                )
            for flag in ("supports_expiry", "supports_parent"):
                if not isinstance(kind_entry.get(flag), bool):
                    raise OrganizationConfigError(
                        "类型 %s 的 %s 必须为布尔值" % (kind_name, flag), source=source
                    )
            kinds[kind_name] = KindSpec(
                kind_name,
                prefix,
                kind_entry.get("description", ""),
                kind_entry["supports_expiry"],
                kind_entry["supports_parent"],
            )

        fields_data = data.get("fields")
        if not isinstance(fields_data, list) or not fields_data:
            raise OrganizationConfigError("fields 必须为非空列表", source=source)
        fields = []
        seen = set()
        for index, entry in enumerate(fields_data):
            if not isinstance(entry, dict):
                raise OrganizationConfigError(
                    "第 %d 条字段声明不是对象" % index, source=source
                )
            name = entry.get("name")
            if not isinstance(name, str) or not name.strip():
                raise OrganizationConfigError(
                    "第 %d 条字段声明缺少合法 name" % index, source=source
                )
            name = name.strip()
            if name in seen:
                raise OrganizationConfigError("字段名重复：%s" % name, source=source)
            seen.add(name)
            type_name = entry.get("type")
            if type_name not in SUPPORTED_FIELD_TYPES:
                raise OrganizationConfigError(
                    "字段 %s 的 type 非法：%r" % (name, type_name), source=source
                )
            for flag in ("required", "mutable"):
                if not isinstance(entry.get(flag), bool):
                    raise OrganizationConfigError(
                        "字段 %s 的 %s 必须为布尔值" % (name, flag), source=source
                    )
            description = entry.get("description")
            if not isinstance(description, str) or not description.strip():
                raise OrganizationConfigError(
                    "字段 %s 缺少 description" % name, source=source
                )
            fields.append(
                FieldSpec(name, type_name, entry["required"], entry["mutable"], description)
            )

        initial_departments = data.get("initial_departments", [])
        sample_groups = data.get("sample_groups", [])
        for label, rows in (
            ("initial_departments", initial_departments),
            ("sample_groups", sample_groups),
        ):
            if not isinstance(rows, list):
                raise OrganizationConfigError("%s 必须为列表" % label, source=source)
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    raise OrganizationConfigError(
                        "%s 第 %d 项不是对象" % (label, index), source=source
                    )
                for field in ("id", "name", "responsibilities"):
                    if field not in row:
                        raise OrganizationConfigError(
                            "%s 第 %d 项缺少字段 %s" % (label, index, field),
                            source=source,
                        )

        return cls(
            kinds=kinds,
            fields=fields,
            initial_departments=initial_departments,
            sample_groups=sample_groups,
            source=source,
            description=data.get("description", ""),
            schema_version=schema_version,
        )

    def get_field(self, name):
        for spec in self.fields:
            if spec.name == name:
                return spec
        return None

    def field_names(self):
        return [spec.name for spec in self.fields]

    def validate_field(self, name, value):
        spec = self.get_field(name)
        if spec is None:
            raise OrganizationConfigError("字段未在配置声明：%r" % (name,), field=name)
        if value is not None and not _is_type(value, spec.type):
            raise OrganizationConfigError(
                "字段 %s 期望 %s，实际 %s" % (name, spec.type, type(value).__name__),
                field=name,
            )
        return value

    def mutable_fields(self):
        return [spec.name for spec in self.fields if spec.mutable]