"""Pointers to things outside a payload: repo files, runs and papers."""

from typing import Annotated, Literal

from pydantic import Field

from arf.schemas.base import Identifier, NonEmptyText, RelativePath, SchemaModel

RepoPath = RelativePath


class PaperRef(SchemaModel):
    """A published paper; `identifier` is a DOI, an arXiv id or a URL."""

    title: NonEmptyText
    year: Annotated[int, Field(gt=0, le=9999)]
    identifier: NonEmptyText


class RunEvidence(SchemaModel):
    """A run whose measurements back a statement."""

    kind: Literal["run"]
    run_id: Identifier
    note: NonEmptyText | None = None


class FileEvidence(SchemaModel):
    """A file, figure or table in the campaign repo that backs a statement."""

    kind: Literal["file", "figure", "table"]
    path: RepoPath
    note: NonEmptyText | None = None


class CitationEvidence(SchemaModel):
    """A paper that backs a statement."""

    kind: Literal["citation"]
    paper: PaperRef
    note: NonEmptyText | None = None


EvidenceRef = Annotated[RunEvidence | FileEvidence | CitationEvidence, Field(discriminator="kind")]
EvidenceList = Annotated[tuple[EvidenceRef, ...], Field(min_length=1)]
