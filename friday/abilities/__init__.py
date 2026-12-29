"""Super-abilities capability registry + lazy adapters."""
from friday.abilities.registry import Ability, AbilityRegistry
from friday.abilities.adapters import AbilityUnavailable

__all__ = ["Ability", "AbilityRegistry", "AbilityUnavailable"]
