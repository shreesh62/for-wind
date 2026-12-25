"""Tool Registry — environment-agnostic capability registration.

The planner queries the registry to find which tools can achieve a capability.
Tools are NOT organized by application. They're organized by what they DO.

The planner asks: "I need to READ_WEB_CONTENT. What tools can do that?"
Registry answers: BrowserTool.read_page, ResearchTool.scrape

The planner asks: "I need to CREATE_DOCUMENT. What tools can do that?"
Registry answers: DocumentTool.create, FileTool.write

This makes FRIDAY application-agnostic. It reasons about capabilities,
then the tools handle which environment to use.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional


class ToolCapability(str, Enum):
    """What a tool CAN DO (not what app it uses)."""

    # Navigation / Environment
    OPEN_APPLICATION = "open_application"
    SWITCH_WINDOW = "switch_window"
    NAVIGATE_URL = "navigate_url"

    # Reading / Observation
    READ_SCREEN = "read_screen"
    READ_DOM = "read_dom"
    READ_UI_CONTROLS = "read_ui_controls"
    READ_FILE = "read_file"

    # Web
    SEARCH_WEB = "search_web"
    EXTRACT_WEB_CONTENT = "extract_web_content"

    # Text / Content
    GENERATE_TEXT = "generate_text"
    SUMMARIZE = "summarize"

    # Files / Documents
    CREATE_FILE = "create_file"
    EDIT_FILE = "edit_file"
    MOVE_FILE = "move_file"
    DELETE_FILE = "delete_file"
    CREATE_DOCUMENT = "create_document"

    # Communication
    SEND_MESSAGE = "send_message"
    SEND_EMAIL = "send_email"

    # Interaction
    CLICK_ELEMENT = "click_element"
    TYPE_TEXT = "type_text"
    SCROLL = "scroll"

    # System
    RUN_COMMAND = "run_command"
    CHECK_PROCESS = "check_process"

    # Knowledge
    STORE_MEMORY = "store_memory"
    RECALL_MEMORY = "recall_memory"

    # Verification
    VERIFY_RESULT = "verify_result"
    VERIFY_GOAL = "verify_goal"

    # Download / Upload
    DOWNLOAD_FILE = "download_file"
    UPLOAD_FILE = "upload_file"

    # Agentic browser operation — the WebAgent observe→decide→act loop
    OPERATE_WEBSITE = "operate_website"


@dataclass
class Tool:
    """A registered tool with its capabilities and handler.

    Tools are the building blocks the planner composes.
    Each tool declares what capabilities it provides.
    """

    name: str
    # Description/requires are free text a registrant may have
    # pasted a credential into: never in repr/log output.
    description: str = field(repr=False)
    capabilities: List[ToolCapability] = field(repr=True)
    handler: Optional[Callable] = field(
        default=None, repr=False)  # async callable(params) -> ActionResult
    environment: str = "any"  # browser, desktop, filesystem, system, any
    requires: List[str] = field(
        default_factory=list, repr=False)  # what must be true to use this
    priority: int = 5  # Higher = preferred when multiple tools have same capability

    @property
    def implemented(self) -> bool:
        """True only with a real handler.  A handler-less
        registration is a stub/catalogue row: planners may
        see the capability exists in principle, but it must
        never be selected as an executable tool."""
        return callable(self.handler)

    @property
    def capability_names(self) -> List[str]:
        # A tool mutated after registration must not crash the
        # planner's capability listing.
        caps = self.capabilities
        if not isinstance(caps, (list, tuple)) \
                or len(caps) > 32 or any(
                    not isinstance(c, ToolCapability) for c in caps):
            # Overflow/invalid entries are unknown, not a clean
            # truncated capability list.
            return []
        return list(dict.fromkeys(c.value for c in caps))


class ToolRegistry:
    """Registry of all available tools, queryable by capability.

    The planner uses this to find tools for each step of a goal.
    Environment-aware: a tool may require browser to be open, or a file to exist.

    Usage:
        registry = ToolRegistry()
        registry.register(browser_navigate_tool)
        registry.register(desktop_open_tool)

        # Planner asks: what can navigate to a URL?
        tools = registry.find_tools(ToolCapability.NAVIGATE_URL)
        # Returns: [browser_navigate, desktop_open_url]

        # Planner asks: what can read web content?
        tools = registry.find_tools(ToolCapability.READ_DOM)
        # Returns: [browser_read_page]
    """

    MAX_TOOLS = 1000

    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}
        # Validated snapshot per tool: identity is preserved
        # (callers hold the registered object), but a mutation
        # after registration is restored on every read, so it
        # cannot rewrite what was reviewed at the boundary.
        self._snapshots: Dict[str, tuple] = {}

    @staticmethod
    def _validate(tool: Tool) -> None:
        # Registration is the trust boundary: a malformed or
        # hijacking tool must fail here, not crash/fabricate
        # later in the planner (NaN priority, string
        # capabilities, non-callable handler, unbounded text).
        # Validation computes into locals and only assigns on
        # success, so a refused registration does not mutate
        # the caller's tool.
        if not isinstance(tool, Tool):
            raise TypeError("register expects a Tool")
        def _text(value, field_name, limit, *, allow_empty=False):
            if not isinstance(value, str) or len(value) > limit \
                    or any(ord(c) < 32 or ord(c) == 127
                           or unicodedata.category(c) == "Cf"
                           or 0xD800 <= ord(c) <= 0xDFFF
                           for c in value) \
                    or (not allow_empty and not value.strip()):
                raise ValueError(f"tool {field_name} is malformed")
            return value.strip()
        name = _text(tool.name, "name", 128)
        if not re.fullmatch(
                r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*", name):
            # Tool names are planner identifiers: a homoglyph
            # spelling (file.delet + Cyrillic e) must not shadow
            # the reviewed tool it renders as, and a secret-shaped
            # name must not echo into listings/reprs.
            raise ValueError("tool name must be an ASCII identifier")
        description = _text(tool.description, "description", 2000,
                            allow_empty=True)
        environment = _text(
            tool.environment, "environment", 64).lower()
        if not re.fullmatch(
                r"[a-z0-9]+(?:[._-][a-z0-9]+)*", environment):
            # Environment is an identifier echoed in reprs: a
            # secret-shaped or homoglyph spelling must not ride
            # into listings or shadow a reviewed environment.
            raise ValueError(
                "tool environment must be an ASCII identifier")
        if not isinstance(tool.capabilities, (list, tuple)) \
                or not 1 <= len(tool.capabilities) <= 32 \
                or any(not isinstance(c, ToolCapability)
                       for c in tool.capabilities):
            raise ValueError(
                "tool capabilities must be 1..32 ToolCapability "
                "values")
        capabilities = list(dict.fromkeys(tool.capabilities))
        if tool.handler is not None and not callable(tool.handler):
            raise ValueError("tool handler must be callable or None")
        if not isinstance(tool.requires, (list, tuple)) \
                or len(tool.requires) > 32:
            raise ValueError("tool requires must be a bounded list")
        requires = list(dict.fromkeys(
            _text(r, "requires entry", 128) for r in tool.requires))
        if isinstance(tool.priority, bool) \
                or not isinstance(tool.priority, int) \
                or not -100 <= tool.priority <= 100:
            raise ValueError(
                "tool priority must be an int in -100..100")
        tool.name = name
        tool.description = description
        tool.environment = environment
        tool.capabilities = capabilities
        tool.requires = requires

    def register(self, tool: Tool) -> None:
        """Register a tool.

        Re-registering the identical tool is an idempotent
        no-op; a different tool under an existing name is a
        hijack and is refused, never a silent overwrite.
        """
        self._validate(tool)
        # Tool names are identifiers: "File.Delete" must not
        # shadow "file.delete" as a second registration.
        key = tool.name.casefold()
        if not isinstance(self._tools, dict):
            self._tools = {}
        if not isinstance(self._snapshots, dict):
            self._snapshots = {}
        existing = self._tools.get(key)
        if existing is not None and (
                not isinstance(existing, Tool)
                or self._restore(key, existing) is None):
            # Corrupt prior entry is not a registration to
            # hijack or preserve; it is dropped, then the new
            # validated tool registers cleanly.
            self._tools.pop(key, None)
            self._snapshots.pop(key, None)
            existing = None
        if existing is not None:
            if existing is tool or (
                    existing.description == tool.description
                    and existing.capabilities == tool.capabilities
                    and existing.handler is tool.handler
                    and existing.environment == tool.environment
                    and existing.requires == tool.requires
                    and existing.priority == tool.priority):
                return
            raise ValueError(
                f"duplicate tool registration refused: "
                f"{tool.name} already registered")
        cap = self.MAX_TOOLS if isinstance(self.MAX_TOOLS, int) \
            and not isinstance(self.MAX_TOOLS, bool) \
            and 1 <= self.MAX_TOOLS <= 10000 else 1000
        if len(self._tools) >= cap:
            raise ValueError("tool registry is full")
        self._tools[key] = tool
        self._snapshots[key] = (
            tool.name, tool.description, tuple(tool.capabilities),
            tool.handler, tool.environment, tuple(tool.requires),
            tool.priority)

    def _restore(self, key: str, tool: Tool):
        """Restored tool, or None when the snapshot is corrupt:
        a mutated snapshot must not crash the planner or
        resurrect an unreviewed registration."""
        if not isinstance(self._snapshots, dict):
            return None
        snap = self._snapshots.get(key)
        if snap is None:
            return None
        if not isinstance(snap, (list, tuple)) or len(snap) != 7:
            return None
        (name, description, caps, handler,
         environment, requires, priority) = snap
        if not isinstance(name, str) \
                or name.casefold() != key \
                or not isinstance(description, str) \
                or not isinstance(caps, (list, tuple)) \
                or not 1 <= len(caps) <= 32 \
                or any(not isinstance(c, ToolCapability)
                       for c in caps) \
                or (handler is not None and not callable(handler)) \
                or not isinstance(environment, str) \
                or not isinstance(requires, (list, tuple)) \
                or len(requires) > 32 \
                or any(not isinstance(r, str) for r in requires) \
                or isinstance(priority, bool) \
                or not isinstance(priority, int) \
                or not -100 <= priority <= 100:
            return None
        # Content, not just shape: a mutated snapshot carrying
        # an unbounded/secret-shaped description, environment
        # or requires entry is unreviewed, never restored.
        probe = Tool(name, description, list(caps), handler,
                     environment, list(requires), priority)
        try:
            self._validate(probe)
        except (TypeError, ValueError):
            return None
        (tool.name, tool.description, tool.handler,
         tool.environment, tool.priority) = (
            probe.name, probe.description, probe.handler,
            probe.environment, probe.priority)
        tool.capabilities = list(probe.capabilities)
        tool.requires = list(probe.requires)
        return tool

    def _restore_all(self) -> None:
        if not isinstance(self._tools, dict):
            self._tools = {}
            return
        for key, tool in list(self._tools.items()):
            if not isinstance(tool, Tool) \
                    or self._restore(key, tool) is None:
                # Corrupt entry/snapshot: drop it rather than
                # listing a tool nobody reviewed.
                self._tools.pop(key, None)

    def unregister(self, name: str) -> bool:
        """Remove a tool; True iff one was actually removed."""
        if isinstance(name, str) and len(name) <= 200 \
                and name.strip().isascii() \
                and isinstance(self._tools, dict) \
                and isinstance(self._snapshots, dict):
            key = name.strip().casefold()
            self._snapshots.pop(key, None)
            return self._tools.pop(key, None) is not None
        return False

    def find_tools(
        self,
        capability: ToolCapability,
        environment: Optional[str] = None,
        implemented_only: bool = False,
    ) -> List[Tool]:
        """Find tools that provide a capability.

        Args:
            capability: What the tool needs to do
            environment: Limit to a specific environment (optional)

        Returns:
            Tools sorted by priority (highest first)
        """
        # Unknown capability/environment spellings fail closed:
        # a string that merely equals an enum value is not a
        # capability the planner proved.
        if not isinstance(capability, ToolCapability):
            return []
        if not isinstance(implemented_only, bool):
            # "false"/1 is a corrupt filter, not "include
            # handler-less stubs".
            return []
        if environment is not None:
            if not isinstance(environment, str) \
                    or not environment.strip() \
                    or len(environment) > 64:
                return []
            environment = environment.strip().lower()
            if environment == "any":
                environment = None
        self._restore_all()
        matches = []
        for tool in self._tools.values():
            if not isinstance(tool, Tool):
                continue
            caps = tool.capabilities
            if implemented_only is True and not callable(
                    getattr(tool, "handler", None)):
                continue
            if isinstance(caps, (list, tuple)) \
                    and capability in caps[:32]:
                tool_env = tool.environment.strip().lower() \
                    if isinstance(tool.environment, str) \
                    and len(tool.environment) <= 64 else ""
                if environment and tool_env not in (
                        environment, "any"):
                    continue
                matches.append(tool)
        def _priority(tool):
            value = tool.priority
            return value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and -100 <= value <= 100 else -10 ** 9
        matches.sort(key=_priority, reverse=True)
        return matches

    def find_by_name(self, name: str) -> Optional[Tool]:
        """Find a tool by name."""
        # ASCII only: casefold maps ligatures/long-s/Kelvin
        # spellings onto a registered name they are not.
        if not isinstance(name, str) or len(name) > 200 \
                or not name.strip().isascii() \
                or not isinstance(self._tools, dict):
            return None
        key = name.strip().casefold()
        tool = self._tools.get(key)
        return self._restore(key, tool) if isinstance(
            tool, Tool) else None

    def list_all(self) -> List[Tool]:
        """List all registered tools."""
        self._restore_all()
        return [t for t in self._tools.values()
                if isinstance(t, Tool)]

    def list_capabilities(self) -> Dict[str, List[str]]:
        """Map each capability to the tools that provide it."""
        self._restore_all()
        cap_map: Dict[str, List[str]] = {}
        for tool in self._tools.values():
            if not isinstance(tool, Tool) \
                    or not isinstance(tool.name, str) \
                    or not tool.name.strip() or len(tool.name) > 128:
                continue
            for cap_name in tool.capability_names:
                cap_map.setdefault(cap_name, []).append(tool.name)
        return cap_map

    @property
    def tool_count(self) -> int:
        if not isinstance(self._tools, dict):
            return 0
        self._restore_all()
        return sum(1 for t in self._tools.values()
                   if isinstance(t, Tool))


def build_default_registry() -> ToolRegistry:
    """Build the default tool registry (capability catalogue).

    These rows are handler-less stubs (implemented=False):
    they describe capabilities the planner may plan around,
    while execution goes through primitives/executor lanes
    with real handlers.  find_tools(implemented_only=True)
    excludes them; the planner prefers implemented tools.
    """
    registry = ToolRegistry()

    # -- Browser Tools --
    registry.register(Tool(
        name="browser.navigate",
        description="Navigate the browser to a URL",
        capabilities=[ToolCapability.NAVIGATE_URL, ToolCapability.OPEN_APPLICATION],
        environment="browser",
        priority=8,
    ))
    registry.register(Tool(
        name="browser.click",
        description="Click an element in the browser (DOM-first)",
        capabilities=[ToolCapability.CLICK_ELEMENT],
        environment="browser",
        priority=8,
    ))
    registry.register(Tool(
        name="browser.type",
        description="Type text into a browser input field",
        capabilities=[ToolCapability.TYPE_TEXT],
        environment="browser",
        priority=8,
    ))
    registry.register(Tool(
        name="browser.read_page",
        description="Read the visible text content of the current page",
        capabilities=[ToolCapability.READ_DOM, ToolCapability.EXTRACT_WEB_CONTENT],
        environment="browser",
        priority=9,
    ))
    registry.register(Tool(
        name="browser.search",
        description="Search the web using a search engine",
        capabilities=[ToolCapability.SEARCH_WEB],
        environment="browser",
        priority=8,
    ))

    # -- Desktop Tools --
    registry.register(Tool(
        name="desktop.open_app",
        description="Launch a desktop application",
        capabilities=[ToolCapability.OPEN_APPLICATION],
        environment="desktop",
        priority=7,
    ))
    registry.register(Tool(
        name="desktop.focus_window",
        description="Bring a window to the foreground",
        capabilities=[ToolCapability.SWITCH_WINDOW],
        environment="desktop",
        priority=8,
    ))
    registry.register(Tool(
        name="desktop.click",
        description="Click a UI element on the desktop (UIA-first)",
        capabilities=[ToolCapability.CLICK_ELEMENT],
        environment="desktop",
        priority=6,
    ))
    registry.register(Tool(
        name="desktop.type",
        description="Type text into the focused application",
        capabilities=[ToolCapability.TYPE_TEXT],
        environment="desktop",
        priority=6,
    ))
    registry.register(Tool(
        name="desktop.read_ui",
        description="Read visible UI controls and text from desktop app",
        capabilities=[ToolCapability.READ_UI_CONTROLS, ToolCapability.READ_SCREEN],
        environment="desktop",
        priority=7,
    ))

    # -- File Tools --
    registry.register(Tool(
        name="file.create",
        description="Create a new file with content",
        capabilities=[ToolCapability.CREATE_FILE, ToolCapability.CREATE_DOCUMENT],
        environment="filesystem",
        priority=9,
    ))
    registry.register(Tool(
        name="file.read",
        description="Read the contents of a file",
        capabilities=[ToolCapability.READ_FILE],
        environment="filesystem",
        priority=9,
    ))
    registry.register(Tool(
        name="file.write",
        description="Write/overwrite content to a file",
        capabilities=[ToolCapability.EDIT_FILE],
        environment="filesystem",
        priority=9,
    ))
    registry.register(Tool(
        name="file.move",
        description="Move or rename a file",
        capabilities=[ToolCapability.MOVE_FILE],
        environment="filesystem",
        priority=9,
    ))
    registry.register(Tool(
        name="file.delete",
        description="Delete a file",
        capabilities=[ToolCapability.DELETE_FILE],
        environment="filesystem",
        priority=9,
    ))

    # -- Memory Tools --
    registry.register(Tool(
        name="memory.store",
        description="Store a fact or interaction in memory",
        capabilities=[ToolCapability.STORE_MEMORY],
        environment="any",
        priority=9,
    ))
    registry.register(Tool(
        name="memory.recall",
        description="Recall relevant memories by query",
        capabilities=[ToolCapability.RECALL_MEMORY],
        environment="any",
        priority=9,
    ))

    # -- Research / Knowledge Tools --
    registry.register(Tool(
        name="research.web_search",
        description="Search the web for information",
        capabilities=[ToolCapability.SEARCH_WEB, ToolCapability.EXTRACT_WEB_CONTENT],
        environment="browser",
        priority=7,
    ))
    registry.register(Tool(
        name="research.summarize",
        description="Summarize content using a language model",
        capabilities=[ToolCapability.SUMMARIZE, ToolCapability.GENERATE_TEXT],
        environment="any",
        priority=8,
    ))

    # -- Communication Tools --
    registry.register(Tool(
        name="communication.send_message",
        description="Send a message via messaging apps (WhatsApp, Instagram, etc.)",
        capabilities=[ToolCapability.SEND_MESSAGE],
        environment="browser",
        priority=7,
    ))
    registry.register(Tool(
        name="communication.send_email",
        description="Send an email",
        capabilities=[ToolCapability.SEND_EMAIL],
        environment="browser",
        priority=7,
    ))

    # -- System Tools --
    registry.register(Tool(
        name="system.run_command",
        description="Run a system/shell command",
        capabilities=[ToolCapability.RUN_COMMAND],
        environment="system",
        priority=6,
    ))
    registry.register(Tool(
        name="system.check_process",
        description="Check if a process is running",
        capabilities=[ToolCapability.CHECK_PROCESS],
        environment="system",
        priority=7,
    ))

    # -- Verification Tools --
    registry.register(Tool(
        name="verification.check_result",
        description="Verify an action outcome via perception",
        capabilities=[ToolCapability.VERIFY_RESULT],
        environment="any",
        priority=10,
    ))
    registry.register(Tool(
        name="verification.check_goal",
        description="Verify whether the overall goal is completed",
        capabilities=[ToolCapability.VERIFY_GOAL],
        environment="any",
        priority=10,
    ))

    # -- Agentic Website Operation --
    registry.register(Tool(
        name="web.operate",
        description="Agentically operate a website: observe the page, decide what to "
                    "click/type/scroll, act, and repeat until the goal is done. "
                    "Use for login, logout, posting, navigating menus, any multi-step "
                    "website interaction.",
        capabilities=[ToolCapability.OPERATE_WEBSITE],
        environment="browser",
        priority=9,
    ))

    return registry
