"""需求分析构件的稳定常量（命名空间、ID 形态、类别/状态闭集、版本与策略口径）。

规则目录（线索词、推测规则、歧义标记、冲突模态、缺失维度、非功能类目、量化阈值
模式、验收模板）由 `config/requirements-analysis.json` 声明（NFR-004 扩展点）；
本文件只保留不随策略变化的闭集：命名空间、ID 前缀与形态、类别与状态、追溯前缀、
默认版本与修订目标。**不含任何 NFR 量化阈值**——阈值只能来自用户原文。
"""

import os

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "requirements-analysis.json")

SCHEMA_VERSION = 1

# ---- 命名空间（与持久化构件同库，自带存储承载；NFR-006 原子写纪律）----
NAMESPACE_REQUIREMENTS_DOCUMENTS = "requirements_documents"
NAMESPACE_REQUIREMENTS_DIALOGUE = "requirements_dialogue"
NAMESPACE_REQUIREMENTS_REVISIONS = "requirements_revisions"

REQUIREMENTS_NAMESPACES = (
    NAMESPACE_REQUIREMENTS_DOCUMENTS,
    NAMESPACE_REQUIREMENTS_DIALOGUE,
    NAMESPACE_REQUIREMENTS_REVISIONS,
)

# ---- 需求类别闭集（RE-006）----
CATEGORY_FUNCTIONAL = "functional"
CATEGORY_NON_FUNCTIONAL = "non_functional"

CATEGORIES = (CATEGORY_FUNCTIONAL, CATEGORY_NON_FUNCTIONAL)

# ---- 需求条目状态（RE-002 明确 / RE-003 待验证假设）----
STATUS_CONFIRMED = "confirmed"
STATUS_HYPOTHESIS = "hypothesis"

ITEM_STATUSES = (STATUS_CONFIRMED, STATUS_HYPOTHESIS)

# ---- 澄清项类别与状态（RE-004 / RE-005）----
ISSUE_AMBIGUITY = "ambiguity"
ISSUE_CONFLICT = "conflict"
ISSUE_GAP = "gap"

ISSUE_KINDS = (ISSUE_AMBIGUITY, ISSUE_CONFLICT, ISSUE_GAP)

ISSUE_PENDING = "pending"
ISSUE_CLARIFIED = "clarified"

ISSUE_STATUSES = (ISSUE_PENDING, ISSUE_CLARIFIED)

# 文档级澄清项（不挂靠单条需求）的作用域标记
ISSUE_SCOPE_DOCUMENT = "document"

# ---- 非功能需求量化口径（RE-006 / 不预置基线）----
NFR_POLICY_TARGET_PROJECT = "target_project_only"
QUANTIFIED_FROM_USER_INPUT = "user_input"

# ---- 验收示例形态（RE-008）----
EXAMPLE_KIND_SAMPLE_IO = "sample_io"
EXAMPLE_KIND_THRESHOLD_CHECK = "threshold_check"
EXAMPLE_KIND_PENDING_THRESHOLD = "pending_threshold"

EXAMPLE_KINDS = (
    EXAMPLE_KIND_SAMPLE_IO,
    EXAMPLE_KIND_THRESHOLD_CHECK,
    EXAMPLE_KIND_PENDING_THRESHOLD,
)

# ---- ID 形态 ----
DOCUMENT_ID_PREFIX = "reqdoc_"
DOCUMENT_ID_PATTERN = r"^reqdoc_[0-9a-f]{32}$"
DIALOGUE_ID_PREFIX = "reqdlg_"
DIALOGUE_ID_PATTERN = r"^reqdlg_[0-9a-f]{32}$"
REVISION_ID_PREFIX = "revreq_"
REVISION_ID_PATTERN = r"^revreq_[0-9a-f]{32}$"

# ---- 追溯 ID 前缀（NFR-002：需求→设计链路起点段）----
REQUIREMENT_TRACE_PREFIX = "REQ-"
ASSUMPTION_TRACE_PREFIX = "ASM-"
ISSUE_TRACE_PREFIX = "QST-"
CRITERION_TRACE_PREFIX = "AC-"
EXAMPLE_TRACE_PREFIX = "EX-"

TRACE_PATTERN = r"^(REQ|ASM|QST|AC|EX)-\d{3}$"

# ---- 文档版本（NFR-006：本任务登记版本号，版本管理归任务 14）----
DEFAULT_VERSION = "v1.0"
DOCUMENT_VERSION_PATTERN = r"^v\d+\.\d+$"

# ---- 修订输入（RE-007 输入侧；执行归任务 14）----
REVISION_TARGET = "task-14"
REVISION_STATUS_PENDING_VERSIONING = "pending_versioning"

REVISION_STATUSES = (REVISION_STATUS_PENDING_VERSIONING,)

# ---- 澄清提问口径（RE-005：经黑板用户对话通道）----
DIALOGUE_BLOCKED_REASON = "requirements_clarification"
DIALOGUE_ATTEMPTED_PATHS = ("规则目录线索命中", "需求原文分句判定")