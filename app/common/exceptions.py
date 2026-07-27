"""Unified exception hierarchy.

All exceptions are grouped into three categories:
- ApisAgentError (base class): root of all application exceptions.
- InfrastructureError: infrastructure is unavailable and may allow fallback.
- ValidationError: invalid user input that must be reported to the user.
- AgentExecutionError: Agent runtime errors that must be logged and reported.
"""


class ApisAgentError(Exception):
    """Base class for all application exceptions."""

    def __init__(self, message: str, code: int = 500):
        super().__init__(message)
        self.message = message
        self.code = code


# =============================================================================
# Infrastructure errors: external services are unavailable and fallback may be possible.
# =============================================================================

class InfrastructureError(ApisAgentError):
    """Infrastructure is unavailable; callers may catch this exception to apply fallback behavior."""

    def __init__(self, message: str, service: str = ""):
        super().__init__(message, code=503)
        self.service = service


class RedisError(InfrastructureError):
    def __init__(self, message: str):
        super().__init__(message, service="Redis")


class DatabaseError(InfrastructureError):
    def __init__(self, message: str):
        super().__init__(message, service="PostgreSQL")


class MilvusError(InfrastructureError):
    def __init__(self, message: str):
        super().__init__(message, service="Milvus")


class MinIOError(InfrastructureError):
    def __init__(self, message: str):
        super().__init__(message, service="MinIO")


# =============================================================================
# Input validation errors: user input is invalid and must be corrected.
# =============================================================================

class ValidationError(ApisAgentError):
    """User input is invalid; message is displayed directly to the user."""

    def __init__(self, message: str):
        super().__init__(message, code=400)


class FileTooLargeError(ValidationError):
    def __init__(self, max_mb: int):
        super().__init__(f"文件不能超过{max_mb}MB大小")


class QueryTooLongError(ValidationError):
    def __init__(self, max_length: int):
        super().__init__(f"输入内容不能超过{max_length}字符")


class UnsupportedFileTypeError(ValidationError):
    def __init__(self, file_type: str):
        super().__init__(f"不支持的文件类型: {file_type}")


class InvalidMimeTypeError(ValidationError):
    def __init__(self, expected: str, actual: str = ""):
        msg = f"文件 MIME 类型不匹配，期望: {expected}"
        if actual:
            msg += f"，实际: {actual}"
        super().__init__(msg)


class AgentBusyError(ValidationError):
    def __init__(self):
        super().__init__("当前会话有任务正在执行中，请稍后再试")


# =============================================================================
# Agent execution errors: runtime failures that must be logged.
# =============================================================================

class AgentExecutionError(ApisAgentError):
    """Agent runtime error."""

    def __init__(self, message: str):
        super().__init__(message, code=500)
