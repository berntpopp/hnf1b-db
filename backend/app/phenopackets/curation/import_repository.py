"""Repository primitives for source import operational identities."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.phenopackets.curation.import_models import (
    ImportPayloadError,
    ImportRunStatus,
    PhenopacketSubjectBinding,
    SourceCorrectionRegistry,
    SourceDataset,
    SourceImportRun,
    SourceReportBinding,
    SourceSnapshot,
    sanitize_operational_payload,
)
from app.phenopackets.curation.source_manifest import (
    SourceManifest,
    SourceManifestPayload,
)


class SourceBindingConflict(ValueError):
    """An import attempted to move a source report or reuse a correction ID."""


class ImportRepository:
    """Async persistence boundary for non-clinical source import state."""

    def __init__(self, db: AsyncSession) -> None:
        """Bind the repository to a caller-owned async transaction."""
        self.db = db

    async def get_or_create_dataset(
        self, *, source_system: str, dataset_key: str, subject_namespace: str
    ) -> SourceDataset:
        """Return the stable dataset identity, locked until the caller commits.

        The lock serializes imports of one dataset: two of them would otherwise
        merge against, and retire bindings of, the same prior snapshot.
        """
        existing = (
            await self.db.execute(
                select(SourceDataset)
                .where(
                    SourceDataset.source_system == source_system,
                    SourceDataset.dataset_key == dataset_key,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        dataset = SourceDataset(
            source_system=source_system,
            dataset_key=dataset_key,
            subject_namespace=subject_namespace,
        )
        self.db.add(dataset)
        await self.db.flush()
        return dataset

    async def get_or_create_snapshot(
        self,
        *,
        dataset_id: UUID,
        manifest_sha256: str,
        source_manifest: SourceManifest | SourceManifestPayload,
        expected_counts: dict[str, Any] | None = None,
    ) -> SourceSnapshot:
        """Persist a sanitized structural manifest and return its immutable identity."""
        existing = (
            await self.db.execute(
                select(SourceSnapshot).where(
                    SourceSnapshot.dataset_id == dataset_id,
                    SourceSnapshot.manifest_sha256 == manifest_sha256,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        manifest_payload = (
            source_manifest
            if isinstance(source_manifest, SourceManifestPayload)
            else SourceManifestPayload.from_manifest(source_manifest)
        )
        if manifest_sha256 != manifest_payload.sha256:
            raise ImportPayloadError("snapshot digest does not match manifest")
        snapshot = SourceSnapshot(
            dataset_id=dataset_id,
            manifest_sha256=manifest_sha256,
            source_manifest=manifest_payload.to_storage(),
            expected_counts=sanitize_operational_payload(expected_counts or {}),
        )
        self.db.add(snapshot)
        await self.db.flush()
        return snapshot

    async def create_run(
        self,
        *,
        snapshot_id: UUID,
        transformer_version: str,
        projection_version: str,
        actor_id: int | None,
    ) -> SourceImportRun:
        """Create a retryable staged run in the caller-owned transaction."""
        run = SourceImportRun(
            snapshot_id=snapshot_id,
            transformer_version=transformer_version,
            projection_version=projection_version,
            status=ImportRunStatus.STAGED.value,
            actor_id=actor_id,
        )
        self.db.add(run)
        await self.db.flush()
        return run

    async def finish_run(
        self,
        run: SourceImportRun,
        *,
        status: ImportRunStatus,
        observed_counts: dict[str, Any] | None = None,
        summary: dict[str, Any] | None = None,
        error_report: dict[str, Any] | None = None,
    ) -> None:
        """Record only sanitized terminal run metadata."""
        run.status = status.value
        run.observed_counts = sanitize_operational_payload(observed_counts or {})
        run.summary_jsonb = sanitize_operational_payload(summary or {})
        run.error_report = (
            sanitize_operational_payload(error_report or {})
            if error_report is not None
            else None
        )
        run.completed_at = datetime.now(timezone.utc)
        await self.db.flush()

    async def supersede_applied_runs(self, dataset_id: UUID) -> None:
        """Mark a dataset's applied runs as replaced by the one now finishing.

        Only the newest applied snapshot describes the stored records, so an
        older snapshot that is supplied again has to be applied again.
        """
        await self.db.execute(
            update(SourceImportRun)
            .where(
                SourceImportRun.status == ImportRunStatus.APPLIED.value,
                SourceImportRun.snapshot_id.in_(
                    select(SourceSnapshot.id).where(
                        SourceSnapshot.dataset_id == dataset_id
                    )
                ),
            )
            .values(status=ImportRunStatus.SUPERSEDED.value)
        )

    async def bind_report(
        self,
        *,
        dataset_id: UUID,
        report_id: str,
        record_id: UUID,
        observation_id: UUID | str,
        run_id: UUID,
    ) -> SourceReportBinding:
        """Create or refresh a report binding without allowing reassignment."""
        canonical_observation_id = UUID(str(observation_id))
        binding = (
            await self.db.execute(
                select(SourceReportBinding)
                .where(
                    SourceReportBinding.dataset_id == dataset_id,
                    SourceReportBinding.report_id == report_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if binding is not None:
            if (
                binding.record_id != record_id
                or binding.observation_id != canonical_observation_id
            ):
                raise SourceBindingConflict(
                    "source report cannot move to a different record"
                )
            binding.last_seen_run_id = run_id
            binding.active = True
            await self.db.flush()
            return binding
        binding = SourceReportBinding(
            dataset_id=dataset_id,
            report_id=report_id,
            record_id=record_id,
            observation_id=canonical_observation_id,
            first_seen_run_id=run_id,
            last_seen_run_id=run_id,
            active=True,
        )
        self.db.add(binding)
        await self.db.flush()
        return binding

    async def bind_subject(
        self,
        *,
        dataset_id: UUID,
        source_subject_id: str,
        record_id: UUID,
    ) -> PhenopacketSubjectBinding:
        """Bind or reactivate a source subject without allowing reassignment."""
        binding = (
            await self.db.execute(
                select(PhenopacketSubjectBinding)
                .where(
                    PhenopacketSubjectBinding.dataset_id == dataset_id,
                    PhenopacketSubjectBinding.source_subject_id == source_subject_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if binding is not None:
            if binding.record_id != record_id:
                raise SourceBindingConflict(
                    "source subject cannot move to a different record"
                )
            binding.active = True
            await self.db.flush()
            return binding
        binding = PhenopacketSubjectBinding(
            dataset_id=dataset_id,
            source_subject_id=source_subject_id,
            record_id=record_id,
            active=True,
        )
        self.db.add(binding)
        await self.db.flush()
        return binding

    async def bound_subject_ids(self, dataset_id: UUID) -> set[str]:
        """Return every subject a dataset has ever bound, retired ones included."""
        return set(
            await self.db.scalars(
                select(PhenopacketSubjectBinding.source_subject_id).where(
                    PhenopacketSubjectBinding.dataset_id == dataset_id
                )
            )
        )

    async def get_subject_binding(
        self, *, dataset_id: UUID, source_subject_id: str
    ) -> PhenopacketSubjectBinding | None:
        """Lock and return the stable binding for one source subject."""
        return (
            await self.db.execute(
                select(PhenopacketSubjectBinding)
                .where(
                    PhenopacketSubjectBinding.dataset_id == dataset_id,
                    PhenopacketSubjectBinding.source_subject_id == source_subject_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()

    async def retire_missing_bindings(
        self,
        *,
        dataset_id: UUID,
        source_subject_ids: set[str],
        report_ids: set[str],
    ) -> None:
        """Retire bindings absent from one complete, successfully staged snapshot.

        A retired subject keeps its binding because its record survives: without
        it a subject that returns would be created a second time.
        """
        await self.db.execute(
            update(SourceReportBinding)
            .where(
                SourceReportBinding.dataset_id == dataset_id,
                SourceReportBinding.active.is_(True),
                SourceReportBinding.report_id.not_in(report_ids),
            )
            .values(active=False)
        )
        await self.db.execute(
            update(PhenopacketSubjectBinding)
            .where(
                PhenopacketSubjectBinding.dataset_id == dataset_id,
                PhenopacketSubjectBinding.active.is_(True),
                PhenopacketSubjectBinding.source_subject_id.not_in(source_subject_ids),
            )
            .values(active=False)
        )
        await self.db.flush()

    async def register_correction(
        self,
        *,
        correction_id: UUID,
        record_id: UUID,
        observation_id: UUID,
        canonical_sha256: str,
        created_revision_id: int,
    ) -> SourceCorrectionRegistry:
        """Register a correction once, refusing same-ID different-content reuse."""
        existing = (
            await self.db.execute(
                select(SourceCorrectionRegistry)
                .where(SourceCorrectionRegistry.correction_id == correction_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.canonical_sha256 != canonical_sha256:
                raise SourceBindingConflict(
                    "correction ID has different canonical content"
                )
            return existing
        registry = SourceCorrectionRegistry(
            correction_id=correction_id,
            record_id=record_id,
            observation_id=observation_id,
            canonical_sha256=canonical_sha256,
            created_revision_id=created_revision_id,
        )
        self.db.add(registry)
        await self.db.flush()
        return registry
