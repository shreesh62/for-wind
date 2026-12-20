"""Sign-in: planner/executor + local fixture sites for testing."""

from friday.signin.core import (
    SERVICES,
    ServiceSpec,
    SignInExecutor,
    SignInResult,
    account_choices,
    clean_service_name,
    detect_state,
    is_phishing_host,
    parse_service_request,
    plan_sign_in,
    resolve_service,
)

__all__ = [
    "SERVICES", "ServiceSpec", "SignInExecutor", "SignInResult",
    "account_choices", "clean_service_name", "detect_state",
    "is_phishing_host", "parse_service_request",
    "plan_sign_in", "resolve_service",
]
