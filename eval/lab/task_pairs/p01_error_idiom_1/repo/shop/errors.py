"""Every error of the shop: AppError(code, message). Callers match on .code."""


class AppError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
