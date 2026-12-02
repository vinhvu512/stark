"""Which Claude Code tools a role may be given (SD §7.1); no I/O here."""

from collections.abc import Iterable

from arf.schemas.tasks.task import Role
from arf.workers.sandbox.roles import WEB_NETWORKS, RolePolicy, get_role_policy

FILE_TOOLS = frozenset({"Read", "Write", "Edit", "Glob", "Grep"})
BASH_TOOL = "Bash"
WEB_SEARCH_TOOL = "WebSearch"
WEB_FETCH_TOOL = "WebFetch"
WEB_TOOLS = frozenset({WEB_SEARCH_TOOL, WEB_FETCH_TOOL})


def find_refused_tool(
    role: Role, tools: Iterable[str], *, bash_roles: frozenset[Role]
) -> str | None:
    """Return why `tools` are refused to `role`, or None when all are allowed."""
    requested = list(tools)
    policy = get_role_policy(role)
    for tool in requested:
        refusal = _find_tool_refusal(tool, role, policy, bash_roles)
        if refusal is not None:
            return refusal
    if BASH_TOOL in requested and WEB_FETCH_TOOL in requested:
        # WebFetch opens outside hosts; Bash could send anything to them.
        return f"{BASH_TOOL} and {WEB_FETCH_TOOL} are never given to one session"
    return None


def _find_tool_refusal(
    tool: str, role: Role, policy: RolePolicy, bash_roles: frozenset[Role]
) -> str | None:
    if tool in FILE_TOOLS:
        return None
    if tool in WEB_TOOLS:
        is_allowed = policy.network in WEB_NETWORKS
        return None if is_allowed else f"{role} has no literature search, so no {tool}"
    if tool == BASH_TOOL:
        is_allowed = policy.can_use_bash and role in bash_roles
        return None if is_allowed else f"{tool} is not enabled for {role}"
    return f"{tool} is not a tool a worker container offers"
