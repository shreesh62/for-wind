"""Tests for friday.bridge — integration with existing runtime."""

from unittest.mock import MagicMock

from friday.bridge import FridayBridge, BridgeConfig, BridgeResult
from friday.router.classifier import ComplexityLevel, RequestMode


class TestFridayBridge:
    """Test the bridge between new friday/ and old Jarvis."""

    def test_init_minimal(self):
        """Bridge initializes without any dependencies."""
        bridge = FridayBridge()
        assert bridge.engine is not None
        assert bridge.router is not None

    def test_question_routes_to_jarvis(self):
        """Questions go through JARVIS mode (fast path)."""
        mock_llm = MagicMock(return_value="Python is great.")

        bridge = FridayBridge(llm_callable=mock_llm)
        result = bridge.process("What is Python?")

        assert isinstance(result, BridgeResult)
        assert result.mode == RequestMode.JARVIS
        assert result.response == "Python is great."
        mock_llm.assert_called_once_with("What is Python?")

    def test_action_routes_to_friday(self):
        """Actions go through FRIDAY mode."""
        mock_automation = MagicMock()
        mock_automation.launch_app.return_value = "Chrome opened"

        bridge = FridayBridge(automation_services=mock_automation)
        result = bridge.process("Open Chrome")

        assert result.mode == RequestMode.FRIDAY
        assert result.complexity == ComplexityLevel.SIMPLE_ACTION
        # Simple open dispatches through SystemActions, not the
        # legacy automation object; under dry-run nothing
        # observably changed, so the reply must be the honest
        # unverified outcome, never the mock's success string.
        mock_automation.launch_app.assert_not_called()
        assert "Chrome opened" not in result.response
        assert result.response.startswith(
            ("Action needs repair:", "Action failed:"))

    def test_wake_word_jarvis_override(self):
        """JARVIS wake word forces assistant mode."""
        mock_llm = MagicMock(return_value="Sure, let me explain.")

        bridge = FridayBridge(llm_callable=mock_llm)
        result = bridge.process("open chrome", wake_word="jarvis")

        assert result.mode == RequestMode.JARVIS
        assert result.response == "Sure, let me explain."
        mock_llm.assert_called_once_with("open chrome")

    def test_wake_word_friday_override(self):
        """FRIDAY wake word forces agent mode."""
        bridge = FridayBridge()
        result = bridge.process("explain python", wake_word="friday")

        assert result.mode == RequestMode.FRIDAY

    def test_no_legacy_llm_fallback_for_actions(self):
        """Legacy LLM fallback is retired (quarantine).

        An action with no automation path must not be handed
        to the LLM and reported as handled on the strength of
        a chat reply: the LLM is never called for the action
        and the outcome is reported honestly. The old version
        of this test asserted only handled is True, which
        passed while no fallback happened at all.
        """
        mock_llm = MagicMock(return_value="I'll try to help.")
        config = BridgeConfig()

        bridge = FridayBridge(llm_callable=mock_llm, config=config)
        result = bridge.process("Open Chrome")

        mock_llm.assert_not_called()
        assert "I'll try to help." not in result.response
        assert result.response.startswith(
            ("Action needs repair:", "Action failed:"))

    def test_classification_metadata(self):
        """Result includes classification metadata."""
        bridge = FridayBridge(llm_callable=lambda t: "ok")
        result = bridge.process("What is ML?")

        assert "classification" in result.metadata
        assert result.metadata["classification"]["mode"] == "jarvis"
        assert result.metadata["classification"]["complexity"] == 0

    def test_multi_step_complexity(self):
        """Multi-step commands get correct complexity."""
        bridge = FridayBridge()
        result = bridge.process("Open WhatsApp and send Om hello")

        assert result.mode == RequestMode.FRIDAY
        assert result.complexity == ComplexityLevel.MULTI_STEP

    def test_complex_goal_complexity(self):
        """Complex goals get level 3."""
        bridge = FridayBridge()
        result = bridge.process("Research laptops and build a spreadsheet")

        assert result.mode == RequestMode.FRIDAY
        assert result.complexity == ComplexityLevel.COMPLEX_GOAL
