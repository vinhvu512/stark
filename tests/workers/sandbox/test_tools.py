import pytest

from arf.schemas.tasks.task import Role
from arf.workers.sandbox.tools import find_refused_tool

LITERATURE_ROLES = frozenset(
    {
        Role.INTAKE,
        Role.IDEA_GENERATOR,
        Role.FRONTIER_SCANNER,
        Role.RED_TEAM,
        Role.KILL_REVIEWER,
        Role.WRITER,
        Role.INTEGRITY_AUDITOR,
    }
)
FILE_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]


@pytest.mark.parametrize("role", list(Role))
def test_file_tools_are_allowed_to_every_role(role: Role):
    assert find_refused_tool(role, FILE_TOOLS, bash_roles=frozenset()) is None


@pytest.mark.parametrize("role", list(Role))
def test_web_search_is_allowed_only_to_literature_roles(role: Role):
    refused = find_refused_tool(role, ["WebSearch"], bash_roles=frozenset())
    if role in LITERATURE_ROLES:
        assert refused is None
    else:
        assert refused == f"{role} has no literature search, so no WebSearch"


@pytest.mark.parametrize("role", list(Role))
def test_bash_is_allowed_only_to_roles_listed_in_bash_roles(role: Role):
    refused = find_refused_tool(role, ["Bash"], bash_roles=frozenset({Role.EXECUTION}))
    if role is Role.EXECUTION:
        assert refused is None
    else:
        assert refused == f"Bash is not enabled for {role}"


@pytest.mark.parametrize("tool", ["WebFetch", "Task", "mcp__filesystem"])
def test_tool_a_worker_container_does_not_offer_is_refused(tool: str):
    refused = find_refused_tool(
        Role.INTEGRITY_AUDITOR, [tool], bash_roles=frozenset({Role.INTEGRITY_AUDITOR})
    )
    assert refused == f"{tool} is not a tool a worker container offers"


def test_first_refused_tool_in_the_request_is_the_one_reported():
    refused = find_refused_tool(Role.WRITER, ["Read", "Bash", "WebSearch"], bash_roles=frozenset())
    assert refused == "Bash is not enabled for writer"


def test_request_with_only_allowed_tools_is_not_refused():
    refused = find_refused_tool(Role.WRITER, ["Read", "Write", "WebSearch"], bash_roles=frozenset())
    assert refused is None
