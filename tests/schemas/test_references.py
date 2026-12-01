import pytest
from pydantic import TypeAdapter, ValidationError

from arf.schemas.references import EvidenceRef

EVIDENCE_ADAPTER: TypeAdapter[EvidenceRef] = TypeAdapter(EvidenceRef)


def test_file_evidence_path_is_checked() -> None:
    with pytest.raises(ValidationError, match="path"):
        EVIDENCE_ADAPTER.validate_python({"kind": "file", "path": "../secret"})


def test_evidence_of_unknown_kind_is_rejected() -> None:
    with pytest.raises(ValidationError, match="kind"):
        EVIDENCE_ADAPTER.validate_python({"kind": "hearsay", "note": "someone said so"})
