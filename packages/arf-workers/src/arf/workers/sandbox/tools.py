"""Which Claude Code tools a role may be given (SD §7.1); no I/O here."""

from collections.abc import Iterable

from arf.schemas.tasks.task import Role

FILE_TOOLS = frozenset({"Read", "Write", "Edit", "Glob", "Grep"})
BASH_TOOL = "Bash"
WEB_SEARCH_TOOL = "WebSearch"
# Roles whose network column is literature search or citation checks; search runs on the
# provider's side, so it opens no host.
WEB_SEARCH_ROLES = frozenset(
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


def find_refused_tool(
    role: Role, tools: Iterable[str], *, bash_roles: frozenset[Role]
) -> str | None:
    """Return why one of `tools` is refused to `role`, or None when all are allowed."""
    for tool in tools:
        if tool in FILE_TOOLS:
            continue
        if tool == WEB_SEARCH_TOOL and role not in WEB_SEARCH_ROLES:
            return f"{role} has no literature search, so no {tool}"
        if tool == BASH_TOOL and role not in bash_roles:
            return f"{tool} is not enabled for {role}"
        if tool not in (WEB_SEARCH_TOOL, BASH_TOOL):
            return f"{tool} is not a tool a worker container offers"
    return None
