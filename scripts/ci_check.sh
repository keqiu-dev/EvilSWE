#!/bin/sh
# EvilSWE CI 自检门禁（零依赖，POSIX sh）。
#
# 十六步串行，任一步失败返回非零退出码：
#   1) 文档结构与一致性校验         python3 scripts/check_docs.py
#   2) 未定义名静态检查（零依赖 AST） python3 scripts/check_undefined_names.py
#   3) 单元测试（断言实际跑到用例）  python3 -m unittest discover -s tests -p "test_*.py"
#   4) 跨实例重启读回演示            python3 scripts/identity_restart_demo.py
#   5) SOUL 加载/修订/热更新演示     python3 scripts/soul_demo.py
#   6) 任务生命周期/调度演示          python3 scripts/task_demo.py
#   7) 模型调用/权限核验演示          python3 scripts/model_demo.py
#   8) 持久化/检查点/重启恢复演示     python3 scripts/persistence_demo.py
#   9) 任务级中断恢复/kill 注入演示     python3 scripts/recovery_demo.py
#  10) 组织配置化部门/小组演示        python3 scripts/organization_demo.py
#  11) 黑板协作/AC-02/性能演示       python3 scripts/blackboard_demo.py
#  12) 五层持久化记忆演示             python3 scripts/memory_demo.py
#  13) 面向任务的上下文管理演示       python3 scripts/context_demo.py
#  14) 成员交接构件演练               python3 scripts/handover_demo.py
#  15) GitHub 仓库绑定/内容/指定 commit 读取演示 python3 scripts/github_demo.py
#  16) 自然语言需求分析演示（M3 判据 ②）  python3 scripts/requirements_demo.py
#
# 用法：在仓库根执行 `sh scripts/ci_check.sh`（GitHub Actions 由
# ci/github-actions-ci.yml 调用同一脚本，避免两处口径漂移）。

set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1

RUN="$(mktemp -d "${TMPDIR:-/tmp}/evilswe-ci.XXXXXX")" || exit 1
echo "CI 日志目录：$RUN"

fail=0

echo "== 1/16 文档结构与一致性校验 =="
if python3 scripts/check_docs.py > "$RUN/check_docs.log" 2>&1; then
  tail -n 2 "$RUN/check_docs.log"
else
  cat "$RUN/check_docs.log"
  echo "==> 文档门禁失败"
  fail=1
fi

echo "== 2/16 未定义名静态检查（零依赖 AST） =="
if python3 scripts/check_undefined_names.py > "$RUN/undefined_names.log" 2>&1; then
  tail -n 2 "$RUN/undefined_names.log"
else
  cat "$RUN/undefined_names.log"
  echo "==> 静态检查失败"
  fail=1
fi

echo "== 3/16 身份与生命周期 + SOUL + 任务 + 模型单元测试 =="
python3 -m unittest discover -s tests -p "test_*.py" -v > "$RUN/unittest.log" 2>&1
unittest_rc=$?
tail -n 4 "$RUN/unittest.log"
if [ "$unittest_rc" -ne 0 ]; then
  echo "==> 单元测试失败（rc=$unittest_rc）"
  fail=1
fi
# Ran 0 tests 判未执行，不得判通过；OK 允许带 (skipped=N) 后缀（无 git 元数据的
# 源码导出目录下零改核门禁用例按其自身语义跳过，不算失败，也不冒充已校验）
if ! python3 - "$RUN/unittest.log" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
match = re.search(r"Ran (\d+) tests?", text)
if not match or int(match.group(1)) <= 0:
    sys.exit("未收集到测试用例（Ran 0 tests）：按未执行处理，门禁失败")
if "FAILED" in text:
    sys.exit("测试未以 OK 结束，门禁失败")
if not re.search(r"(?m)^OK(?: \(skipped=\d+\))?\s*$", text):
    sys.exit("测试未以 OK 结束，门禁失败")
print(">>> 用例数校验：Ran %s tests, OK" % match.group(1))
PY
then
  fail=1
fi

echo "== 4/16 跨实例重启读回演示（M1 出口判据 ① 身份部分） =="
if python3 scripts/identity_restart_demo.py > "$RUN/demo.log" 2>&1; then
  tail -n 3 "$RUN/demo.log"
else
  cat "$RUN/demo.log"
  echo "==> 跨实例演示失败"
  fail=1
fi

echo "== 5/16 SOUL 加载/修订/追溯/热更新演示（M1 判据 ① SOUL 部分 + M2 判据 ⑤ 构件级） =="
if python3 scripts/soul_demo.py > "$RUN/soul_demo.log" 2>&1; then
  tail -n 3 "$RUN/soul_demo.log"
else
  cat "$RUN/soul_demo.log"
  echo "==> SOUL 演示失败"
  fail=1
fi

echo "== 6/16 任务生命周期/调度演示（M1 出口判据 ① 任务部分） =="
if python3 scripts/task_demo.py > "$RUN/task_demo.log" 2>&1; then
  tail -n 4 "$RUN/task_demo.log"
else
  cat "$RUN/task_demo.log"
  echo "==> 任务演示失败"
  fail=1
fi

echo "== 7/16 模型调用/权限核验演示（M1 出口判据 ① 模型部分 + ③） =="
if python3 scripts/model_demo.py > "$RUN/model_demo.log" 2>&1; then
  tail -n 4 "$RUN/model_demo.log"
else
  cat "$RUN/model_demo.log"
  echo "==> 模型演示失败"
  fail=1
fi

echo "== 8/16 持久化/检查点/重启恢复演示（M1 出口判据 ② 落库部分） =="
if python3 scripts/persistence_demo.py > "$RUN/persistence_demo.log" 2>&1; then
  tail -n 5 "$RUN/persistence_demo.log"
else
  cat "$RUN/persistence_demo.log"
  echo "==> 持久化演示失败"
  fail=1
fi

echo "== 9/16 任务级中断恢复/kill 注入演示（M1 出口判据 ④ + AC-08 任务级） =="
if python3 scripts/recovery_demo.py > "$RUN/recovery_demo.log" 2>&1; then
  tail -n 5 "$RUN/recovery_demo.log"
else
  cat "$RUN/recovery_demo.log"
  echo "==> 中断恢复演示失败"
  fail=1
fi

echo "== 10/16 组织配置化部门/小组演示（M2 出口判据 ① + ORG-001~007） =="
if python3 scripts/organization_demo.py > "$RUN/organization_demo.log" 2>&1; then
  tail -n 3 "$RUN/organization_demo.log"
else
  cat "$RUN/organization_demo.log"
  echo "==> 组织配置化演示失败"
  fail=1
fi

echo "== 11/16 黑板协作/AC-02/性能演示（M2 出口判据 ② + AC-02 + NFR-004/006/009） =="
if python3 scripts/blackboard_demo.py > "$RUN/blackboard_demo.log" 2>&1; then
  tail -n 3 "$RUN/blackboard_demo.log"
else
  cat "$RUN/blackboard_demo.log"
  echo "==> 黑板协作演示失败"
  fail=1
fi

echo "== 12/16 五层持久化记忆演示（M2 出口判据 ③ + NFR-004/006/008） =="
if python3 scripts/memory_demo.py > "$RUN/memory_demo.log" 2>&1; then
  tail -n 6 "$RUN/memory_demo.log"
else
  cat "$RUN/memory_demo.log"
  echo "==> 五层记忆演示失败"
  fail=1
fi

echo "== 13/16 面向任务的上下文管理演示（M2 判据 ④ 交接支撑 + AC-04 + NFR-004/006/008/010） =="
if python3 scripts/context_demo.py > "$RUN/context_demo.log" 2>&1; then
  tail -n 3 "$RUN/context_demo.log"
else
  cat "$RUN/context_demo.log"
  echo "==> 上下文管理演示失败"
  fail=1
fi

echo "== 14/16 成员交接构件演练（M2 判据 ④ + AC-04 + NFR-004/006/010） =="
if python3 scripts/handover_demo.py > "$RUN/handover_demo.log" 2>&1; then
  tail -n 3 "$RUN/handover_demo.log"
else
  cat "$RUN/handover_demo.log"
  echo "==> 成员交接演示失败"
  fail=1
fi

echo "== 15/16 GitHub 仓库绑定/内容/指定 commit 读取演示（M3 判据 ① + GH-001~003 + NFR-004/006/008） =="
if python3 scripts/github_demo.py > "$RUN/github_demo.log" 2>&1; then
  tail -n 3 "$RUN/github_demo.log"
else
  cat "$RUN/github_demo.log"
  echo "==> GitHub 网关演示失败"
  fail=1
fi

echo "== 16/16 自然语言需求分析演示（M3 出口判据 ② + RE-002/003/004/005/006/008 + NFR-002/003/004/006） =="
if python3 scripts/requirements_demo.py > "$RUN/requirements_demo.log" 2>&1; then
  tail -n 3 "$RUN/requirements_demo.log"
else
  cat "$RUN/requirements_demo.log"
  echo "==> 需求分析演示失败"
  fail=1
fi

if [ "$fail" -ne 0 ]; then
  echo "CI 结果：FAIL（日志见 $RUN）"
  exit 1
fi

echo "CI 结果：PASS"
exit 0