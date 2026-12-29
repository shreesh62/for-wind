"""Tests for friday.planner — goal parser and task decomposer."""


from friday.planner.goal_parser import GoalIntent, GoalParser


class TestGoalParser:
    """Test goal parsing from natural language."""

    def setup_method(self):
        self.parser = GoalParser()

    # --- Navigation ---

    def test_open_chrome(self):
        goal = self.parser.parse("Open Chrome")
        assert goal.intent == GoalIntent.NAVIGATE
        assert "chrome" in goal.target.lower()

    def test_go_to_url(self):
        goal = self.parser.parse("Go to https://google.com")
        assert goal.intent == GoalIntent.NAVIGATE
        assert "google" in goal.target

    def test_navigate_to_gmail(self):
        goal = self.parser.parse("Navigate to Gmail")
        assert goal.intent == GoalIntent.NAVIGATE
        assert goal.target == "Gmail"  # case preserved

    def test_launch_terminal(self):
        goal = self.parser.parse("Launch terminal")
        assert goal.intent == GoalIntent.NAVIGATE
        assert "terminal" in goal.target

    # --- Communication ---

    def test_send_message(self):
        goal = self.parser.parse("Send Om a message")
        assert goal.intent == GoalIntent.COMMUNICATE
        # Recipient parameter is extracted and names Om first
        # (is-not-None would pass on any unrelated value).
        assert goal.get_param("recipient").split()[0] == "Om"  # case preserved

    def test_message_with_content(self):
        goal = self.parser.parse("Message Rahul saying hey what's up")
        assert goal.intent == GoalIntent.COMMUNICATE
        assert "rahul" in goal.get_param("recipient").lower()

    def test_email(self):
        goal = self.parser.parse("Email the team about the update")
        assert goal.intent == GoalIntent.COMMUNICATE
        assert goal.target == "the team"

    # --- Search ---

    def test_search_google(self):
        goal = self.parser.parse("Search for best laptops under 50k")
        assert goal.intent == GoalIntent.SEARCH
        assert goal.get_param("query") == \
            "best laptops under 50k"

    def test_find(self):
        goal = self.parser.parse("Find restaurants near me")
        assert goal.intent == GoalIntent.SEARCH
        assert goal.target == "restaurants near me"

    # --- Create ---

    def test_create_file(self):
        goal = self.parser.parse("Create a new spreadsheet")
        assert goal.intent == GoalIntent.CREATE
        assert "spreadsheet" in goal.target

    def test_write_document(self):
        goal = self.parser.parse("Write a summary of today's meeting")
        assert goal.intent == GoalIntent.CREATE

    # --- Research ---

    def test_research(self):
        goal = self.parser.parse("Research the best AI frameworks in 2026")
        assert goal.intent == GoalIntent.RESEARCH
        assert "frameworks" in goal.target

    # --- Control ---

    def test_play_music(self):
        goal = self.parser.parse("Play some lo-fi music")
        assert goal.intent == GoalIntent.CONTROL
        assert "lo-fi" in goal.target

    # --- Multi-step ---

    def test_multi_step_and(self):
        goal = self.parser.parse("Open WhatsApp and send Om hello")
        assert goal.is_multi_step is True
        assert len(goal.sub_goals) == 2
        assert goal.sub_goals[0].intent == GoalIntent.NAVIGATE

    def test_multi_step_then(self):
        goal = self.parser.parse("Open Chrome then search for Python tutorials")
        assert goal.is_multi_step is True
        assert len(goal.sub_goals) == 2

    def test_step_count(self):
        goal = self.parser.parse("Open WhatsApp and send Om hello")
        assert goal.step_count == 2

    # --- Edge cases ---

    def test_empty_input(self):
        goal = self.parser.parse("")
        assert goal.intent == GoalIntent.UNKNOWN

    def test_unknown_intent(self):
        goal = self.parser.parse("banana")
        assert goal.intent == GoalIntent.UNKNOWN
        assert goal.confidence < 0.5


