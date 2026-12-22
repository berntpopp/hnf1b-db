"""Three-way re-import policy: source baseline, curated record, incoming row."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import Enum

from app.phenopackets.curation.hashing import semantic_observation
from app.phenopackets.curation.models import (
    Hnf1bCurationProfile,
    ObservationOrigin,
    ReportObservation,
)


class ReimportDisposition(str, Enum):
    """Allowed result of comparing one prior and incoming imported row."""

    NOOP = "noop"
    REPLACE_IMPORTED_OBSERVATION = "replace_imported_observation"


class ReimportConflict(RuntimeError):
    """A changed source row overlaps curator-owned work and must be reviewed."""


def _same(left: ReportObservation, right: ReportObservation) -> bool:
    """Compare content without the audit fields every import run renews."""
    return semantic_observation(left) == semantic_observation(right)


def classify_reimport(
    *,
    baseline: ReportObservation | None,
    current: ReportObservation,
    incoming: ReportObservation,
    has_correction: bool,
) -> ReimportDisposition:
    """Decide whether an incoming row may replace the stored observation.

    Args:
        baseline: The observation as its import run wrote it, if known.
        current: The observation as curators see it now.
        incoming: The observation extracted from the new snapshot.
        has_correction: Whether a curator correction targets the observation.

    Returns:
        ``NOOP`` when the stored observation stands, including any curator edit
        of a row whose source did not change.

    Raises:
        ReimportConflict: if both the source row and the record changed.
    """
    if _same(current, incoming):
        return ReimportDisposition.NOOP
    if baseline is not None and _same(baseline, incoming):
        return ReimportDisposition.NOOP
    if baseline is not None and _same(baseline, current) and not has_correction:
        return ReimportDisposition.REPLACE_IMPORTED_OBSERVATION
    written = baseline or current
    if (
        written.source.row_hmac_sha256 is not None
        and written.source.row_hmac_sha256 == incoming.source.row_hmac_sha256
    ):
        # The row is identical; only the importer reads it differently now. That
        # is no reason to discard, or to block on, a curator's decision.
        return ReimportDisposition.NOOP
    raise ReimportConflict("changed source row overlaps a curator edit or correction")


def has_correction_for(profile: Hnf1bCurationProfile, observation_id: str) -> bool:
    """Return whether a curator correction targets one report observation."""
    prefix = f"/observationsById/{observation_id}/"
    return any(
        correction.json_pointer.startswith(prefix)
        for correction in profile.corrections_by_id.values()
    )


def _owned_by(observation: ReportObservation, provider: str, dataset_id: str) -> bool:
    return (
        observation.origin is ObservationOrigin.IMPORTED
        and observation.source.provider == provider
        and observation.source.dataset_id == dataset_id
    )


def merge_reimport(
    *,
    profile: Hnf1bCurationProfile,
    baselines: Mapping[str, ReportObservation],
    incoming: Iterable[ReportObservation],
    provider: str,
    dataset_id: str,
) -> dict[str, ReportObservation] | None:
    """Merge one subject's complete new report set into its curated profile.

    Manual observations and reports from other datasets are never touched.

    Args:
        profile: The curator-visible ledger.
        baselines: Imported observations as their import runs wrote them.
        incoming: Every report the snapshot has for this subject.
        provider: Source system of the snapshot.
        dataset_id: Dataset key of the snapshot.

    Returns:
        The merged observations by ID, or ``None`` when nothing changed.

    Raises:
        ReimportConflict: if a changed or withdrawn row was also curated.
    """
    merged = dict(profile.observations_by_id)
    incoming_by_id = {str(item.observation_id): item for item in incoming}
    changed = False
    for observation_id, observation in incoming_by_id.items():
        current = merged.get(observation_id)
        if current is not None and (
            classify_reimport(
                baseline=baselines.get(observation_id),
                current=current,
                incoming=observation,
                has_correction=has_correction_for(profile, observation_id),
            )
            is ReimportDisposition.NOOP
        ):
            continue
        merged[observation_id] = observation
        changed = True
    for observation_id, current in profile.observations_by_id.items():
        if observation_id in incoming_by_id or not _owned_by(
            current, provider, dataset_id
        ):
            continue
        baseline = baselines.get(observation_id)
        if (
            baseline is None
            or not _same(baseline, current)
            or has_correction_for(profile, observation_id)
        ):
            raise ReimportConflict("withdrawn source report was edited by a curator")
        del merged[observation_id]
        changed = True
    return merged if changed else None
