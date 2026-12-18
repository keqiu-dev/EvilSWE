"""测试共享工具：临时存储目录、注册表构造、属性目录写入。

所有测试统一在 `IdentityRegistry` 公开 seam 上断言，不触碰私有实现细节。
"""

import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

CONFIG_PATH = os.path.join(ROOT, "config", "identity-attributes.json")


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_config(dirpath, data, name="identity-attributes.json"):
    path = os.path.join(dirpath, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path


def baseline_config():
    """十项基线属性的配置副本（深拷贝，供测试改造）。"""
    return json.loads(json.dumps(load_json(CONFIG_PATH)))


def make_temp_dir(testcase):
    path = tempfile.mkdtemp(prefix="evilswe-identity-test-")
    testcase.addCleanup(shutil.rmtree, path, True)
    return path


def sample_attributes(**overrides):
    """一份属性齐备的档案属性（不含 identity，由 create 绑定唯一标识）。"""
    attrs = {
        "soul": {"ref": "soul://default/engineer", "version": 1},
        "department": "software",
        "role": "engineer",
        "level": "P5",
        "capability": ["python", "code-review"],
        "memory": {"namespace": "worker/test"},
        "permission": ["repo:read", "repo:write"],
        "model": ["primary-model"],
    }
    attrs.update(overrides)
    return attrs


def make_registry(testcase, config_path=None, base_dir=None):
    """构造一个注册表；base_dir 独立时等价于一个独立内核实例。"""
    from evilswe.identity.catalog import AttributeCatalog
    from evilswe.identity.registry import IdentityRegistry
    from evilswe.identity.store import JsonFileStore

    config_path = config_path or CONFIG_PATH
    base_dir = base_dir or make_temp_dir(testcase)
    catalog = AttributeCatalog.load(config_path)
    return IdentityRegistry(store=JsonFileStore(base_dir), catalog=catalog)