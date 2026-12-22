"""Forward clone-cycle: submit/approve/publish from a cloned draft."""

import pytest

from app.phenopackets.services.state_service import PhenopacketStateService


@pytest.mark.asyncio
async def test_submit_from_clone_cycle_keeps_pp_state_published(
    db_session, published_record, curator_user
):
    """Submit after clone advances revision state but not pp.state.

    A published record stays published while a clone of it goes through review.
    The transition is checked against the effective state of the open revision.
    """
    svc = PhenopacketStateService(db_session)
    pp = published_record

    # Clone to draft
    pp = await svc.edit_record(
        pp.id,
        new_content={"subject": {"id": "clone-1"}},
        change_reason="fix typo",
        expected_revision=pp.revision,
        actor=curator_user,
    )
    assert pp.state == "published"

    # Submit
    pp, rev = await svc.transition(
        pp.id,
        to_state="in_review",
        reason="ready for review",
        expected_revision=pp.revision,
        actor=curator_user,
    )

    # pp.state sticky (I8)
    assert pp.state == "published"
    # Editing pointer advanced to the new in_review row
    assert pp.editing_revision_id == rev.id
    # The in_review row's from_state is 'draft' (effective state before), not 'published'
    assert rev.from_state == "draft"
    assert rev.to_state == "in_review"
    assert rev.state == "in_review"
