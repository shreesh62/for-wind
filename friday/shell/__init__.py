"""Desktop shell config validation (slice 7)."""
from .validate import (validate_capabilities, validate_latest_json,
                       validate_shell_tree, validate_tauri_config)

__all__ = ["validate_capabilities", "validate_latest_json",
           "validate_shell_tree", "validate_tauri_config"]
