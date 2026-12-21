"""业务场景澄清提问（RE-005）：复用黑板用户对话通道。

不新建对话通道：提问经 `blackboard.request_user_decision` 发布（含阻塞原因、等待对象、
已尝试路径三要素），用户答复经 `blackboard.add_user_discussion` 回写并留痕。对话通道
未装配时抛 `requirements_dialogue_unavailable`——RE-005 是验收项，不做静默降级。
"""

from .constants import DIALOGUE_ATTEMPTED_PATHS, DIALOGUE_BLOCKED_REASON
from .errors import REASON_DIALOGUE_UNAVAILABLE, REASON_EMPTY_ANSWER, RequirementsError

ISSUE_KIND_LABEL = {
    "ambiguity": "歧义",
    "conflict": "冲突",
    "gap": "遗漏",
}

_REQUIRED_METHODS = ("request_user_decision", "add_user_discussion")


class RequirementsDialogue:
    """澄清对话记录器：把澄清项发布到黑板并回收用户答复。"""

    def __init__(self, blackboard, space_id, user, clock=None):
        if blackboard is None:
            raise RequirementsError(
                REASON_DIALOGUE_UNAVAILABLE,
                "业务场景澄清提问需要黑板对话通道（RE-005）",
                space_id=space_id,
            )
        missing = [name for name in _REQUIRED_METHODS if not callable(getattr(blackboard, name, None))]
        if missing:
            raise RequirementsError(
                REASON_DIALOGUE_UNAVAILABLE,
                "注入的黑板通道缺少澄清所需方法：%s" % ", ".join(missing),
                space_id=space_id,
                missing=missing,
            )
        if not isinstance(space_id, str) or not space_id.strip():
            raise RequirementsError(
                REASON_DIALOGUE_UNAVAILABLE,
                "澄清提问需要归属一个对话空间",
                space_id=space_id,
            )
        if not isinstance(user, str) or not user.strip():
            raise RequirementsError(
                REASON_DIALOGUE_UNAVAILABLE,
                "澄清提问需要指定参与确认的用户",
                user=user,
            )
        self.blackboard = blackboard
        self.space_id = space_id
        self.user = user.strip()
        self._clock = clock

    # ---- 提问 ----

    def ask(self, issue):
        """为一条澄清项发布业务场景提问，返回提问记录。"""
        label = ISSUE_KIND_LABEL.get(issue["kind"], issue["kind"])
        body = "【需求澄清·%s】%s（判定依据：%s）" % (label, issue["question"], issue["basis"])
        message = self.blackboard.request_user_decision(
            self.space_id,
            self.user,
            body,
            DIALOGUE_BLOCKED_REASON,
            self.user,
            list(DIALOGUE_ATTEMPTED_PATHS),
        )
        return {
            "issue_id": issue["trace_id"],
            "kind": issue["kind"],
            "question": issue["question"],
            "body": body,
            "message_id": message.get("message_id"),
            "seq": message.get("seq"),
            "at": message.get("at"),
        }

    def ask_many(self, issues):
        return [self.ask(issue) for issue in issues]

    # ---- 回答 ----

    def answer(self, issue_id, answer):
        """记录用户答复（经黑板用户讨论通道），返回答复留痕。"""
        if not isinstance(answer, str) or not answer.strip():
            raise RequirementsError(
                REASON_EMPTY_ANSWER,
                "澄清答复不能为空",
                issue_id=issue_id,
            )
        body = "【需求澄清答复·%s】%s" % (issue_id, answer.strip())
        message = self.blackboard.add_user_discussion(self.space_id, self.user, body)
        return {
            "issue_id": issue_id,
            "answer": answer.strip(),
            "message_id": message.get("message_id"),
            "seq": message.get("seq"),
            "at": message.get("at"),
        }