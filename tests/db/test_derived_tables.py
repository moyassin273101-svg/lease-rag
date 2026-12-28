"""T30, T32: integrity rules of the derived tables, enforced by the database itself.

T30: one stored file (content SHA-256) is one document; a duplicate is refused.
T32: an OCR field marked verified must name the person who verified it.
"""

from typing import Final

import asyncpg
import pytest
from dbsupport import Owner

DOCS: Final = ("app.contract_documents",)
FIELDS: Final = ("app.contract_fields",)

# Copies one seeded row with a new id and version but the same content hash.
DUPLICATE_DOCUMENT: Final = (
    "INSERT INTO app.contract_documents "
    "SELECT (jsonb_populate_record(NULL::app.contract_documents, to_jsonb(d) "
    # Not current: the copy must fail for its content, not as a second current version.
    "|| jsonb_build_object('id', gen_random_uuid(), 'version', d.version + 100, "
    "'is_current', false))).* "
    "FROM (SELECT * FROM app.contract_documents ORDER BY id LIMIT 1) d RETURNING 1"
)
# Marks one seeded field as OCR, verified, with no verifier.
OCR_VERIFIED_BY_NOBODY: Final = (
    "UPDATE app.contract_fields SET source = 'ocr', verified = true, "
    "verified_by = NULL, verified_at = NULL "
    "WHERE id = (SELECT id FROM app.contract_fields ORDER BY id LIMIT 1) RETURNING 1"
)
OCR_VERIFIED_BY_ADMIN: Final = (
    "UPDATE app.contract_fields SET source = 'ocr', verified = true, "
    "verified_by = (SELECT id FROM app.users WHERE is_service = false ORDER BY id LIMIT 1), "
    "verified_at = now() "
    "WHERE id = (SELECT id FROM app.contract_fields ORDER BY id LIMIT 1) RETURNING 1"
)


def test_t30_a_second_document_with_the_same_content_hash_is_refused(owner: Owner) -> None:
    with pytest.raises(asyncpg.UniqueViolationError, match="contract_documents_live_sha256_key"):
        owner.run(DOCS, DUPLICATE_DOCUMENT)


def test_t32_a_verified_ocr_field_needs_a_verifier(owner: Owner) -> None:
    with pytest.raises(asyncpg.CheckViolationError, match="contract_fields_ocr_verified_by_person"):
        owner.run((*FIELDS, "app.users"), OCR_VERIFIED_BY_NOBODY)


def test_t32_a_verified_ocr_field_with_a_verifier_is_accepted(owner: Owner) -> None:
    before = owner.run(FIELDS, "SELECT * FROM app.contract_fields ORDER BY id LIMIT 1")[0]
    try:
        assert owner.run((*FIELDS, "app.users"), OCR_VERIFIED_BY_ADMIN) == [(1,)]
    finally:
        owner.run(
            FIELDS,
            "UPDATE app.contract_fields SET source = $2, verified = $3, verified_by = $4, "
            "verified_at = $5 WHERE id = $1 RETURNING 1",
            before["id"],
            before["source"],
            before["verified"],
            before["verified_by"],
            before["verified_at"],
        )
