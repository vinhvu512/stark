"""The most each worker role may have (SD §7.1): network, Bash and its file folder; no I/O here."""

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import NamedTuple, assert_never

from arf.schemas.tasks.task import Role


class NetworkAccess(StrEnum):
    NONE = "none"
    LITERATURE = "literature"
    CITATION_CHECKS = "citation_checks"
    PACKAGE_REGISTRIES = "package_registries"


class RolePolicy(NamedTuple):
    """`can_use_bash` makes a role eligible; the adapter must still name it in `bash_roles`.

    `file_folder` is the repo folder its proposed files must sit in; None when it proposes none.
    """

    network: NetworkAccess
    can_use_bash: bool = False
    file_folder: str | None = None


WEB_NETWORKS = frozenset({NetworkAccess.LITERATURE, NetworkAccess.CITATION_CHECKS})
# Keyless and answering from a worker container; Semantic Scholar (429), OpenReview (bot challenge)
# and doi.org (redirects to publishers) were left out after a probe run.
LITERATURE_HOSTS = frozenset(
    {
        "api.openalex.org:443",
        "export.arxiv.org:443",
        "arxiv.org:443",
        "api.crossref.org:443",
        "api.datacite.org:443",
        "dblp.org:443",
        "eutils.ncbi.nlm.nih.gov:443",
        "www.ebi.ac.uk:443",
    }
)
CITATION_HOSTS = frozenset(
    {
        "api.crossref.org:443",
        "api.datacite.org:443",
        "export.arxiv.org:443",
        "arxiv.org:443",
        "api.openalex.org:443",
        "dblp.org:443",
    }
)
NETWORK_HOSTS: Mapping[NetworkAccess, frozenset[str]] = {
    NetworkAccess.NONE: frozenset(),
    NetworkAccess.LITERATURE: LITERATURE_HOSTS,
    NetworkAccess.CITATION_CHECKS: CITATION_HOSTS,
    # Execution runs in the job runner, which owns its registry hosts.
    NetworkAccess.PACKAGE_REGISTRIES: frozenset(),
}


def get_role_policy(role: Role) -> RolePolicy:
    """Return the role's ceiling; a role without a row fails the type check."""
    match role:
        case Role.INTAKE:
            return RolePolicy(NetworkAccess.LITERATURE, file_folder="contract")
        case Role.FRONTIER_SCANNER:
            return RolePolicy(NetworkAccess.LITERATURE, file_folder="frontier")
        case Role.WRITER:
            return RolePolicy(NetworkAccess.LITERATURE, file_folder="paper")
        case Role.IDEA_GENERATOR | Role.RED_TEAM | Role.KILL_REVIEWER:
            return RolePolicy(NetworkAccess.LITERATURE)
        case Role.EXECUTION:
            return RolePolicy(NetworkAccess.PACKAGE_REGISTRIES, can_use_bash=True)
        case Role.INTEGRITY_AUDITOR:
            return RolePolicy(NetworkAccess.CITATION_CHECKS, can_use_bash=True)
        case (
            Role.HOLDOUT_REVIEWER
            | Role.TOURNAMENT_JUDGE
            | Role.RESOURCE_ESTIMATOR
            | Role.CONTRIBUTION_SCORER
            | Role.INTERNAL_REVIEWER
        ):
            return RolePolicy(NetworkAccess.NONE)
        case _:
            assert_never(role)


def find_file_outside_folder(role: Role, repo_paths: Iterable[str]) -> str | None:
    """Return the first path not inside the role's folder; a role without one has no inside."""
    folder = get_role_policy(role).file_folder
    for repo_path in repo_paths:
        if folder is None or not repo_path.startswith(f"{folder}/"):
            return repo_path
    return None
