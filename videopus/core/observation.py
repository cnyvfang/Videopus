from .action import Action


class Observation:
    """
    Represents an observation with:
      - action      (the Action that produced this observation)
      - output      (the output of the action)
    """

    def __init__(self, action: Action, outcome: str):
        self.action = action
        self.outcome = outcome

    def to_dict(self):
        return {
            "action": self.action.to_dict() if self.action else None,
            "outcome": self.outcome,
            "text": str(self),
        }

    def __str__(self) -> str:
        func_name = getattr(self.action, "function_name", "") if self.action else ""

        if not func_name:
            return f"Execution output:\n{self.outcome}"
        return f"Execution output of [{func_name}]:\n{self.outcome}"
