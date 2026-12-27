class TwiggyError(Exception):
    """A refusal we planned for. `code` is stable for machines, `message` is for people."""

    def __init__(self, code: str, message: str, status: int = 409, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra

    def as_dict(self) -> dict:
        return {"error": self.code, "message": self.message, **self.extra}
