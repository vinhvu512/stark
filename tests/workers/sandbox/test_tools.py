import pytest

from arf.schemas.tasks.task import Role
from arf.workers.sandbox.tools import find_refused_tool

WEB_ROLES = frozenset(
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
BASH_ELIGIBLE_ROLES = frozenset({Role.EXECUTION, Role.INTEGRITY_AUDITOR})
FILE_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]


@pytest.mark.parametrize("role", list(Role))
def test_file_tools_are_allowed_to_every_role(role: Role):
    assert find_refused_tool(role, FILE_TOOLS, bash_roles=frozenset()) is None


@pytest.mark.parametrize("tool", ["WebSearch", "WebFetch"])
@pytest.mark.parametrize("role", list(Role))
def test_web_tools_are_allowed_only_to_literature_and_citation_roles(role: Role, tool: str):
    refusal = None if role in WEB_ROLES else f"{role} has no literature search, so no {tool}"
    assert find_refused_tool(role, [tool], bash_roles=frozenset()) == refusal


@pytest.mark.parametrize("role", list(Role))
def test_bash_is_allowed_only_to_eligible_roles_named_in_bash_roles(role: Role):
    refusal = None if role in BASH_ELIGIBLE_ROLES else f"Bash is not enabled for {role}"
    assert find_refused_tool(role, ["Bash"], bash_roles=frozenset(Role)) == refusal


def test_bash_is_refused_to_an_eligible_role_not_named_in_bash_roles():
    refused = find_refused_tool(Role.INTEGRITY_AUDITOR, ["Bash"], bash_roles=frozenset())
    assert refused == "Bash is not enabled for integrity_auditor"


def test_bash_and_web_fetch_are_never_given_to_one_session():
    refused = find_refused_tool(
        Role.INTEGRITY_AUDITOR, ["Read", "Bash", "WebFetch"], bash_roles=frozenset(Role)
    )
    assert refused == "Bash and WebFetch are never given to one session"


def test_bash_with_web_search_is_allowed_because_search_opens_no_host():
    refused = find_refused_tool(
        Role.INTEGRITY_AUDITOR, ["Read", "Bash", "WebSearch"], bash_roles=frozenset(Role)
    )
    assert refused is None


@pytest.mark.parametrize("tool", ["WebFetchV2", "Task", "mcp__filesystem"])
def test_tool_a_worker_container_does_not_offer_is_refused(tool: str):
    refused = find_refused_tool(
        Role.INTEGRITY_AUDITOR, [tool], bash_roles=frozenset({Role.INTEGRITY_AUDITOR})
    )
    assert refused == f"{tool} is not a tool a worker container offers"


def test_first_refused_tool_in_the_request_is_the_one_reported():
    refused = find_refused_tool(Role.WRITER, ["Read", "Bash", "WebSearch"], bash_roles=frozenset())
    assert refused == "Bash is not enabled for writer"


def test_request_with_only_allowed_tools_is_not_refused():
    refused = find_refused_tool(
        Role.WRITER, ["Read", "Write", "WebSearch", "WebFetch"], bash_roles=frozenset()
    )
    assert refused is None
