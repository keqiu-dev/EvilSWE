#!/usr/bin/env python3
"""零依赖静态检查：未定义名（undefined name）扫描。

按 `pyflakes` 的核心检查口径之一实现「NameError 类缺陷」拦截：用标准库
`ast` 做作用域解析（模块 / 函数 / 类 / 推导式 / lambda），对每个 `Name` 读取
检查其是否在当前或外层作用域绑定、或为内置名。不引入第三方依赖（零依赖门禁）。

检查范围（默认）：`src/evilswe`、`scripts`、`tests`；也可在命令行显式传路径。
命中即输出 `<file>: undefined name '<name>' (scope <scope>)` 并返回非零退出码。

运行：`python3 scripts/check_undefined_names.py`
"""

import ast
import builtins
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATHS = ("src/evilswe", "scripts", "tests")

BUILTIN_NAMES = frozenset(dir(builtins)) | frozenset(
    {
        "__name__",
        "__file__",
        "__doc__",
        "__package__",
        "__spec__",
        "__loader__",
        "__builtins__",
        "__path__",
        "__debug__",
        "__class__",
        "__annotations__",
    }
)


class Scope:
    def __init__(self, kind, parent=None, name=""):
        self.kind = kind
        self.parent = parent
        self.name = name
        self.bindings = set()
        self.global_declared = set()
        self.nonlocal_declared = set()
        self.wildcard = False
        self.loads = []
        self.children = []

    def bind(self, name):
        if name in self.global_declared or name in self.nonlocal_declared:
            return
        self.bindings.add(name)


class Analyzer:
    def __init__(self, path, source):
        self.path = path
        self.source = source
        self.module = Scope("module")
        self.scope = self.module
        self.errors = []

    # ---- 作用域 ----

    def push(self, kind, name=""):
        child = Scope(kind, self.scope, name)
        return child

    def enter(self, scope):
        old = self.scope
        self.scope = scope
        return old

    def leave(self, old):
        self.scope = old

    def declare_global(self, names):
        for name in names:
            self.scope.global_declared.add(name)
            self.scope.bindings.discard(name)

    def declare_nonlocal(self, names):
        for name in names:
            self.scope.nonlocal_declared.add(name)
            self.scope.bindings.discard(name)

    # ---- 解析 ----

    def resolve(self, name, scope):
        current = scope
        first = True
        while current is not None:
            if name in current.global_declared:
                return self.module_has(name)
            if name in current.nonlocal_declared:
                parent = current.parent
                while parent is not None:
                    if parent.kind != "class" and name in parent.bindings:
                        return True
                    parent = parent.parent
                return False
            if (first or current.kind != "class") and name in current.bindings:
                return True
            current = current.parent
            first = False
        return self.module_has(name)

    def module_has(self, name):
        if name in self.module.bindings or name in BUILTIN_NAMES:
            return True
        return self.module.wildcard

    # ---- 遍历 ----

    def run(self, tree):
        self.visit_statements(tree.body)
        # 全部绑定收集完毕后统一解析（允许前向引用：函数引用后定义的模块名）
        self.check_loads(self.module)
        return self.errors

    def check_loads(self, scope):
        for name in scope.loads:
            if not self.resolve(name, scope):
                self.errors.append((name, scope.name or scope.kind))
        for child in scope.children:
            self.check_loads(child)

    def visit_statements(self, body):
        for node in body:
            self.visit(node)

    def visit(self, node):
        method = getattr(self, "on_" + type(node).__name__, None)
        if method is not None:
            method(node)
        else:
            self.generic(node)

    def generic(self, node):
        for child in ast.iter_child_nodes(node):
            self.visit(child)

    def visit_expr(self, node):
        if node is None:
            return
        self.visit(node)

    def bind_target(self, node):
        if node is None:
            return
        if isinstance(node, ast.Name):
            self.scope.bind(node.id)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for elt in node.elts:
                self.bind_target(elt)
        elif isinstance(node, ast.Starred):
            self.bind_target(node.value)
        else:
            # Attribute/Subscript 赋值：对象与下标仍是读取表达式
            self.visit(node)

    def record_load(self, name):
        self.scope.loads.append(name)

    # ---- 各节点 ----

    def on_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.record_load(node.id)
        elif isinstance(node.ctx, ast.Store):
            self.scope.bind(node.id)
        # Del 不绑定也不读取

    def on_Module(self, node):
        self.visit_statements(node.body)

    def on_FunctionDef(self, node):
        self.on_function(node)

    def on_AsyncFunctionDef(self, node):
        self.on_function(node)

    def on_function(self, node):
        self.scope.bind(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        self.visit_arguments_outer(node.args)
        if node.returns is not None:
            self.visit(node.returns)
        for arg in self._type_param_nodes(node):
            self.visit(arg)
        child = Scope("function", self.scope, node.name)
        self.scope.children.append(child)
        old = self.enter(child)
        self.bind_arguments(node.args)
        self.visit_statements(node.body)
        self.leave(old)

    def on_Lambda(self, node):
        self.visit_arguments_outer(node.args)
        child = Scope("lambda", self.scope, "lambda")
        self.scope.children.append(child)
        old = self.enter(child)
        self.bind_arguments(node.args)
        self.visit(node.body)
        self.leave(old)

    def on_ClassDef(self, node):
        self.scope.bind(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword.value)
        child = Scope("class", self.scope, node.name)
        self.scope.children.append(child)
        old = self.enter(child)
        self.visit_statements(node.body)
        self.leave(old)

    def visit_arguments_outer(self, args):
        all_args = (
            list(getattr(args, "posonlyargs", []))
            + list(args.args)
            + list(args.kwonlyargs)
        )
        if args.vararg is not None:
            all_args.append(args.vararg)
        if args.kwarg is not None:
            all_args.append(args.kwarg)
        for arg in all_args:
            if arg.annotation is not None:
                self.visit(arg.annotation)
        for default in list(args.defaults) + list(
            d for d in args.kw_defaults if d is not None
        ):
            self.visit(default)

    def bind_arguments(self, args):
        all_args = (
            list(getattr(args, "posonlyargs", []))
            + list(args.args)
            + list(args.kwonlyargs)
        )
        if args.vararg is not None:
            all_args.append(args.vararg)
        if args.kwarg is not None:
            all_args.append(args.kwarg)
        for arg in all_args:
            self.scope.bind(arg.arg)

    def on_arguments(self, node):
        self.bind_arguments(node)

    def on_arg(self, node):
        self.scope.bind(node.arg)

    def on_Global(self, node):
        self.declare_global(node.names)

    def on_Nonlocal(self, node):
        self.declare_nonlocal(node.names)

    def on_Assign(self, node):
        self.visit(node.value)
        for target in node.targets:
            self.bind_target(target)

    def on_AnnAssign(self, node):
        if node.annotation is not None:
            self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)
        self.bind_target(node.target)

    def on_AugAssign(self, node):
        self.visit(node.value)
        if isinstance(node.target, ast.Name):
            self.record_load(node.target.id)
            self.scope.bind(node.target.id)
        else:
            self.visit(node.target)

    def on_NamedExpr(self, node):
        self.visit(node.value)
        target = self.scope
        while target is not None and target.kind == "comprehension":
            target = target.parent
        if target is not None and isinstance(node.target, ast.Name):
            target.bind(node.target.id)
        else:
            self.bind_target(node.target)

    def on_For(self, node):
        self.visit(node.iter)
        self.bind_target(node.target)
        self.visit_statements(node.body)
        self.visit_statements(node.orelse)

    def on_AsyncFor(self, node):
        self.on_For(node)

    def on_With(self, node):
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self.bind_target(item.optional_vars)
        self.visit_statements(node.body)

    def on_AsyncWith(self, node):
        self.on_With(node)

    def on_ExceptHandler(self, node):
        if node.type is not None:
            self.visit(node.type)
        if node.name is not None:
            self.scope.bind(node.name)
        self.visit_statements(node.body)

    def on_Import(self, node):
        for alias in node.names:
            self.scope.bind(alias.asname or alias.name.split(".", 1)[0])

    def on_ImportFrom(self, node):
        for alias in node.names:
            if alias.name == "*":
                self.scope.wildcard = True
            else:
                self.scope.bind(alias.asname or alias.name)

    def on_comprehension_node(self, node):
        generators = node.generators
        if generators:
            self.visit(generators[0].iter)
        child = Scope("comprehension", self.scope, "comprehension")
        self.scope.children.append(child)
        old = self.enter(child)
        for index, generator in enumerate(generators):
            if index > 0:
                self.visit(generator.iter)
            self.bind_target(generator.target)
            for if_expr in generator.ifs:
                self.visit(if_expr)
        if hasattr(node, "elt"):
            self.visit(node.elt)
        if hasattr(node, "key"):
            self.visit(node.key)
            self.visit(node.value)
        self.leave(old)

    def on_ListComp(self, node):
        self.on_comprehension_node(node)

    def on_SetComp(self, node):
        self.on_comprehension_node(node)

    def on_DictComp(self, node):
        self.on_comprehension_node(node)

    def on_GeneratorExp(self, node):
        self.on_comprehension_node(node)

    def on_Match(self, node):
        self.visit(node.subject)
        for case in node.cases:
            self.bind_pattern(case.pattern)
            if case.guard is not None:
                self.visit(case.guard)
            self.visit_statements(case.body)

    def bind_pattern(self, pattern):
        if pattern is None:
            return
        if isinstance(pattern, ast.MatchAs):
            if pattern.name:
                self.scope.bind(pattern.name)
            self.bind_pattern(pattern.pattern)
        elif isinstance(pattern, ast.MatchStar):
            if pattern.name:
                self.scope.bind(pattern.name)
        elif isinstance(pattern, ast.MatchSequence):
            for sub in pattern.patterns:
                self.bind_pattern(sub)
        elif isinstance(pattern, ast.MatchMapping):
            for key in pattern.keys:
                self.visit(key)
            for sub in pattern.patterns:
                self.bind_pattern(sub)
            if pattern.rest:
                self.scope.bind(pattern.rest)
        elif isinstance(pattern, ast.MatchClass):
            self.visit(pattern.cls)
            for sub in pattern.patterns:
                self.bind_pattern(sub)
            for sub in pattern.kwd_patterns:
                self.bind_pattern(sub)
        elif isinstance(pattern, ast.MatchValue):
            self.visit(pattern.value)
        elif isinstance(pattern, ast.MatchOr):
            for sub in pattern.patterns:
                self.bind_pattern(sub)

    def _type_param_nodes(self, node):
        params = getattr(node, "type_params", None) or []
        nodes = []
        for param in params:
            bound = getattr(param, "bound", None)
            if bound is not None:
                nodes.append(bound)
        return nodes


def check_file(path):
    with open(path, encoding="utf-8") as fh:
        source = fh.read()
    try:
        tree = ast.parse(source, path)
    except SyntaxError as exc:
        return [("<syntax error: %s>" % exc, path)]
    analyzer = Analyzer(path, source)
    return analyzer.run(tree)


def collect_files(paths):
    files = []
    for item in paths:
        full = item if os.path.isabs(item) else os.path.join(ROOT, item)
        if os.path.isfile(full):
            files.append(full)
        elif os.path.isdir(full):
            for root, dirs, names in os.walk(full):
                dirs[:] = sorted(d for d in dirs if d != "__pycache__")
                for name in sorted(names):
                    if name.endswith(".py"):
                        files.append(os.path.join(root, name))
        else:
            raise SystemExit("路径不存在：%s" % item)
    return sorted(set(files))


def main(argv):
    paths = argv[1:] or list(DEFAULT_PATHS)
    files = collect_files(paths)
    checked = 0
    findings = []
    for path in files:
        checked += 1
        for name, scope in check_file(path):
            rel = os.path.relpath(path, ROOT)
            findings.append("%s: undefined name '%s' (scope %s)" % (rel, name, scope))
    for line in findings:
        print("[FAIL] " + line)
    if findings:
        print(
            "静态检查失败：检查 %d 个文件，发现 %d 处未定义名"
            % (checked, len(findings))
        )
        return 1
    print("静态检查通过：检查 %d 个文件，未定义名 0 处" % checked)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))