class BaseAgentError(Exception):
    """Root error for the base agent."""


class ProtectedInvariantError(BaseAgentError):
    """Raised when a configuration or variant would break a protected invariant."""


class SchemaError(BaseAgentError):
    """Raised when a decision does not match the strict output schema."""


class ActionDenied(BaseAgentError):
    """Raised when an action is not on the allow list."""


class ConsentRequired(BaseAgentError):
    """Raised when audio would leave the device without consent and configuration."""


class IdentityViolation(BaseAgentError):
    """Raised when identity material would make this instance a protected persona."""
