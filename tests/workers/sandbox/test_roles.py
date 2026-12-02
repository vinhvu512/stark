import json
from importlib import resources

import pytest

from arf.schemas.tasks.task import Role
from arf.workers.sandbox.network import build_egress_plan
from arf.workers.sandbox.roles import (
    CITATION_HOSTS,
    LITERATURE_HOSTS,
    NETWORK_HOSTS,
    NetworkAccess,
    RolePolicy,
    find_file_outside_folder,
    get_role_policy,
)

# One entry per row of the permission table in SD §7.1.
TABLE_ROWS: dict[str, tuple[frozenset[Role], NetworkAccess]] = {
    "intake, idea generation": (
        frozenset({Role.INTAKE, Role.IDEA_GENERATOR}),
        NetworkAccess.LITERATURE,
    ),
    "frontier scan, red team": (
        frozenset({Role.FRONTIER_SCANNER, Role.RED_TEAM}),
        NetworkAccess.LITERATURE,
    ),
    "kill reviewer": (frozenset({Role.KILL_REVIEWER}), NetworkAccess.LITERATURE),
    "execution": (frozenset({Role.EXECUTION}), NetworkAccess.PACKAGE_REGISTRIES),
    "writer": (frozenset({Role.WRITER}), NetworkAccess.LITERATURE),
    "holdout reviewer": (frozenset({Role.HOLDOUT_REVIEWER}), NetworkAccess.NONE),
    "integrity audit": (frozenset({Role.INTEGRITY_AUDITOR}), NetworkAccess.CITATION_CHECKS),
}
UNLISTED_ROLES = frozenset(
    {
        Role.TOURNAMENT_JUDGE,
        Role.RESOURCE_ESTIMATOR,
        Role.CONTRIBUTION_SCORER,
        Role.INTERNAL_REVIEWER,
    }
)


@pytest.mark.parametrize("role", list(Role))
def test_every_role_has_a_policy(role: Role):
    assert isinstance(get_role_policy(role), RolePolicy)


@pytest.mark.parametrize("row", list(TABLE_ROWS))
def test_each_table_row_sets_the_network_its_roles_get(row: str):
    roles, network = TABLE_ROWS[row]
    assert {get_role_policy(role).network for role in roles} == {network}


def test_table_rows_and_unlisted_roles_cover_every_role_once():
    listed = [role for roles, _ in TABLE_ROWS.values() for role in roles]
    assert sorted([*listed, *UNLISTED_ROLES]) == sorted(Role)


@pytest.mark.parametrize("role", sorted(UNLISTED_ROLES))
def test_roles_the_table_does_not_list_get_no_network(role: Role):
    assert get_role_policy(role).network is NetworkAccess.NONE


def test_only_execution_and_the_integrity_auditor_may_be_given_bash():
    eligible = {role for role in Role if get_role_policy(role).can_use_bash}
    assert eligible == {Role.EXECUTION, Role.INTEGRITY_AUDITOR}


def test_only_intake_frontier_scan_and_writer_propose_files_each_in_its_own_folder():
    folders = {role: get_role_policy(role).file_folder for role in Role}
    assert {role: folder for role, folder in folders.items() if folder is not None} == {
        Role.INTAKE: "contract",
        Role.FRONTIER_SCANNER: "frontier",
        Role.WRITER: "paper",
    }


def test_citation_hosts_are_literature_hosts():
    assert CITATION_HOSTS <= LITERATURE_HOSTS


def test_no_network_and_package_registries_open_no_host():
    assert NETWORK_HOSTS[NetworkAccess.NONE] == frozenset()
    assert NETWORK_HOSTS[NetworkAccess.PACKAGE_REGISTRIES] == frozenset()


def test_every_network_has_a_host_list_the_egress_plan_accepts():
    assert set(NETWORK_HOSTS) == set(NetworkAccess)
    for hosts in NETWORK_HOSTS.values():
        build_egress_plan(hosts, {})


@pytest.mark.parametrize(
    "left_out", ["api.semanticscholar.org:443", "api2.openreview.net:443", "doi.org:443"]
)
def test_hosts_that_fail_without_a_key_or_redirect_off_the_list_are_left_out(left_out: str):
    assert left_out not in LITERATURE_HOSTS


@pytest.mark.parametrize(
    ("role", "repo_path"),
    [
        (Role.INTAKE, "contract/contract.toml"),
        (Role.FRONTIER_SCANNER, "frontier/2026-11-30/summary.md"),
        (Role.WRITER, "paper/sections/method.tex"),
    ],
)
def test_file_inside_the_role_folder_passes(role: Role, repo_path: str):
    assert find_file_outside_folder(role, [repo_path]) is None


@pytest.mark.parametrize(
    "repo_path", ["paperx/a.tex", "paper", "contract/contract.toml", "directions/d/claims.json"]
)
def test_file_outside_the_writer_folder_is_found(repo_path: str):
    assert find_file_outside_folder(Role.WRITER, ["paper/main.tex", repo_path]) == repo_path


def test_role_without_a_folder_has_every_file_outside():
    assert find_file_outside_folder(Role.KILL_REVIEWER, ["paper/main.tex"]) == "paper/main.tex"


def test_no_files_is_never_outside():
    assert find_file_outside_folder(Role.KILL_REVIEWER, []) is None


@pytest.mark.parametrize("task_type", ["intake", "frontier_scan", "writing"])
def test_sample_results_propose_files_inside_their_role_folder(task_type: str):
    samples = resources.files("arf.schemas.tasks") / "samples" / task_type
    role = Role(json.loads((samples / "task.json").read_text(encoding="utf-8"))["role"])
    result = json.loads((samples / "result.json").read_text(encoding="utf-8"))
    repo_paths = [file["repo_path"] for file in result["files"]]
    assert repo_paths
    assert find_file_outside_folder(role, repo_paths) is None
