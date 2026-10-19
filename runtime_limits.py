"""Typed runtime limits, distinct from model output and execution errors."""


class BudgetExhausted(PermissionError):
    def __init__(self, key: str, used: int | float, limit: int | float):
        self.key, self.used, self.limit = key, used, limit
        super().__init__(f"budget exhausted: {key} ({used}/{limit})")

    def to_dict(self):
        names = {"tokens": "累计 Token", "model_calls": "模型调用", "tool_calls": "工具调用",
                 "preparation_calls": "准备调用", "target_requests": "目标请求", "wall_seconds": "任务时间"}
        return {"kind": "budget", "budget": self.key, "used": self.used, "limit": self.limit,
                "message": f"{names.get(self.key, self.key)}达到手动设置的上限（{self.used:,}/{self.limit:,}），测试提前停止；可取消或调整该限制后继续，报告仅覆盖已执行部分。"}
