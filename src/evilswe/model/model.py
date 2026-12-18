"""模型调用请求与结果模型：调用计量与归属字段随结果一并返回。"""

import copy


class InvocationRequest:
    """一次模型调用请求（由门面校验后构造）。"""

    __slots__ = ("model_id", "prompt", "operation", "project", "task_id")

    def __init__(self, model_id, prompt, operation="invoke", project=None, task_id=None):
        self.model_id = model_id
        self.prompt = prompt
        self.operation = operation
        self.project = project
        self.task_id = task_id

    def to_dict(self):
        return {
            "model": self.model_id,
            "operation": self.operation,
            "project": self.project,
            "task_id": self.task_id,
        }

    def __repr__(self):
        return "InvocationRequest(model_id=%r, operation=%r)" % (
            self.model_id,
            self.operation,
        )


class InvocationResult:
    """一次成功模型调用的返回值与计量数据（与记账条目一致）。"""

    __slots__ = ("result", "_record")

    def __init__(self, record, result):
        self._record = copy.deepcopy(record)
        self.result = result

    def __getattr__(self, name):
        record = object.__getattribute__(self, "_record")
        if name in record:
            return record[name]
        raise AttributeError(name)

    def to_dict(self):
        data = copy.deepcopy(self._record)
        data["result"] = self.result
        return data

    def __repr__(self):
        record = self._record
        return "InvocationResult(call_id=%r, model=%r, input_tokens=%s, output_tokens=%s)" % (
            record.get("call_id"),
            record.get("model"),
            record.get("input_tokens"),
            record.get("output_tokens"),
        )