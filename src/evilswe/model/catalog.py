"""模型目录（NFR-004 扩展点）：模型与单价由配置声明，内核代码不硬编码清单。"""

import json
import os
import re

from .constants import (
    MODEL_ID_PATTERN,
    PRICE_UNIT,
    SCHEMA_VERSION,
)
from .errors import ModelCatalogError


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "model-catalog.json")


class ModelSpec:
    """单条模型声明（id、provider、入/出单价）。"""

    __slots__ = ("model_id", "provider", "input_price", "output_price", "description")

    def __init__(self, model_id, provider, input_price, output_price, description):
        self.model_id = model_id
        self.provider = provider
        self.input_price = input_price
        self.output_price = output_price
        self.description = description

    def as_dict(self):
        return {
            "id": self.model_id,
            "provider": self.provider,
            "input_price": self.input_price,
            "output_price": self.output_price,
            "description": self.description,
        }

    def __repr__(self):
        return "ModelSpec(id=%r, provider=%r)" % (self.model_id, self.provider)


class ModelCatalog:
    """已校验的模型目录（不可变快照）。"""

    def __init__(self, models, version, currency="USD", unit=PRICE_UNIT, source=""):
        self._models = tuple(models)
        self._by_id = {spec.model_id: spec for spec in self._models}
        self.version = version
        self.currency = currency
        self.unit = unit
        self.source = source

    @classmethod
    def from_dict(cls, data, source=""):
        if not isinstance(data, dict):
            raise ModelCatalogError("模型目录顶层必须是对象", source=source)
        schema_version = data.get("schema_version")
        if schema_version != SCHEMA_VERSION:
            raise ModelCatalogError(
                "模型目录 schema_version 必须为 %s：%r" % (SCHEMA_VERSION, schema_version),
                source=source,
            )
        version = data.get("version")
        if not isinstance(version, str) or not version.strip():
            raise ModelCatalogError("模型目录缺少非空 version", source=source)
        currency = data.get("currency", "USD")
        if not isinstance(currency, str) or not currency.strip():
            raise ModelCatalogError("模型目录 currency 必须为非空字符串", source=source)
        unit = data.get("unit", PRICE_UNIT)
        if not isinstance(unit, str) or not unit.strip():
            raise ModelCatalogError("模型目录 unit 必须为非空字符串", source=source)

        entries = data.get("models")
        if not isinstance(entries, list) or not entries:
            raise ModelCatalogError("模型目录缺少非空 models 列表", source=source)

        specs = []
        seen = set()
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise ModelCatalogError("第 %d 条模型声明不是对象" % index, source=source)
            model_id = entry.get("id")
            if not isinstance(model_id, str) or not re.match(MODEL_ID_PATTERN, model_id):
                raise ModelCatalogError(
                    "第 %d 条模型声明 id 非法：%r" % (index, model_id), source=source
                )
            if model_id in seen:
                raise ModelCatalogError("模型 id 重复：%s" % model_id, source=source)
            seen.add(model_id)

            provider = entry.get("provider")
            if not isinstance(provider, str) or not provider.strip():
                raise ModelCatalogError(
                    "模型 %s 缺少合法 provider" % model_id, source=source
                )
            for field in ("input_price", "output_price"):
                value = entry.get(field)
                if not _is_number(value) or value < 0:
                    raise ModelCatalogError(
                        "模型 %s 的 %s 必须为非负数值：%r" % (model_id, field, value),
                        source=source,
                    )
            description = entry.get("description")
            if not isinstance(description, str) or not description.strip():
                raise ModelCatalogError(
                    "模型 %s 缺少 description" % model_id, source=source
                )
            specs.append(
                ModelSpec(
                    model_id=model_id,
                    provider=provider.strip(),
                    input_price=entry["input_price"],
                    output_price=entry["output_price"],
                    description=description.strip(),
                )
            )

        return cls(
            specs,
            version=version.strip(),
            currency=currency.strip(),
            unit=unit.strip(),
            source=source,
        )

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError as exc:
            raise ModelCatalogError("模型目录不可读：%s" % exc, source=path)
        except ValueError as exc:
            raise ModelCatalogError("模型目录不是合法 JSON：%s" % exc, source=path)
        return cls.from_dict(data, source=path)

    @property
    def models(self):
        return self._models

    @property
    def ids(self):
        return tuple(spec.model_id for spec in self._models)

    def get(self, model_id):
        return self._by_id.get(model_id)

    def resolve(self, model_ids):
        """按输入顺序返回目录中存在的模型（去重，跳过未知 id）。"""
        resolved = []
        seen = set()
        for model_id in model_ids:
            if not isinstance(model_id, str) or model_id in seen:
                continue
            seen.add(model_id)
            spec = self._by_id.get(model_id)
            if spec is not None:
                resolved.append(spec)
        return resolved