"""Typed, data-only failures. No error triggers execution or a network fallback."""


class URTError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")

