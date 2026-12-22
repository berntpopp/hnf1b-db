"""Transactional persistence for fully validated typed source observations."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User
from app.phenopackets.curation.adapters import (
    CurationProjectionError,
    canonicalize_curation_document,
)
from app.phenopackets.curation.import_models import ImportRunStatus, SourceImportRun
from app.phenopackets.curation.import_repository import ImportRepository
from app.phenopackets.curation.models import (
    Hnf1bCurationProfile,
    ReportObservation,
)
from app.phenopackets.curation.source_manifest import SourceManifest
from app.phenopackets.models import (
    BatchImportResponse,
    BatchImportRowResult,
    Phenopacket,
    PhenopacketCreate,
    PhenopacketRevision,
)
from app.phenopackets.repositories import PhenopacketRepository
from app.phenopackets.repositories.visibility import resolve_curator_content
from app.phenopackets.services.phenopacket_service import PhenopacketService
from app.phenopackets.services.state_service import PhenopacketStateService
from app.phenopackets.validation.domain import DomainValidator
from app.phenopackets.validator import PhenopacketSanitizer, PhenopacketValidator
from migration.reimport_merge import ReimportConflict, merge_reimport

TRANSFORMER_VERSION = "hnf1b-source-import/2.1"
PROJECTION_VERSION = "1.0"
# Enough identifiers to start fixing a refused import without flooding a log.
_REPORTED_IDS = 20


class TypedImportApplyError(RuntimeError):
    """A typed import cannot be applied atomically."""


@dataclass(frozen=True)
class TypedImportApplyResult:
    """Sanitized result of an apply or exact-snapshot no-op."""

    applied: bool
    records: int
    observations: int
    outcomes: Mapping[str, int] = field(default_factory=dict)


@cache
def _validator() -> PhenopacketValidator:
    """Share one compiled document schema across all subjects of an import."""
    return PhenopacketValidator()


class TypedObservationImportService:
    """Persist a complete typed snapshot in one caller-owned transaction."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        actor: User,
        stage_hook: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        """Bind a session and accountable actor to one import transaction."""
        self.db = db
        self.actor = actor
        self._stage_hook = stage_hook

    async def _checkpoint(self, stage: str) -> None:
        """Expose flushed persistence boundaries for deterministic failure tests."""
        if self._stage_hook is not None:
            await self._stage_hook(stage)

    @staticmethod
    def _flatten(
        observations_by_subject: Mapping[str, list[ReportObservation]],
    ) -> list[ReportObservation]:
        return [
            observation
            for subject in sorted(observations_by_subject)
            for observation in observations_by_subject[subject]
        ]

    @classmethod
    def _validate_input(
        cls,
        manifest: SourceManifest,
        observations_by_subject: Mapping[str, list[ReportObservation]],
    ) -> list[ReportObservation]:
        """Validate a complete pinned source ledger before any database write."""
        observations = cls._flatten(observations_by_subject)
        if not observations or any(
            not items for items in observations_by_subject.values()
        ):
            raise TypedImportApplyError("typed import requires complete observations")
        if manifest.sheets["Individuals"].row_count != len(observations):
            raise TypedImportApplyError("manifest observation count invariant failed")
        for subject_id, subject_observations in observations_by_subject.items():
            for observation in subject_observations:
                if observation.identifiers.source_subject_id != subject_id:
                    raise TypedImportApplyError(
                        "observation map key violates provenance"
                    )
                if observation.identifiers.individual_id != subject_id:
                    raise TypedImportApplyError(
                        "observation individual identity violates subject binding"
                    )
                if (
                    observation.source.provider != manifest.source_system
                    or observation.source.dataset_id != manifest.dataset_key
                    or observation.source.manifest_sha256 != manifest.sha256
                ):
                    raise TypedImportApplyError(
                        "observation provenance does not match manifest"
                    )
        return observations

    @staticmethod
    def _with_import_run(
        observations: list[ReportObservation], run_id: str
    ) -> list[ReportObservation]:
        """Attach the generated operational run identity to immutable evidence."""
        return [
            observation.model_copy(
                update={
                    "source": observation.source.model_copy(
                        update={"import_run_id": run_id}
                    )
                }
            )
            for observation in observations
        ]

    @classmethod
    def _document_for_subject(
        cls, subject_id: str, observations: list[ReportObservation]
    ) -> dict[str, Any]:
        """Store the v2 profile ledger and its deterministic GA4GH projection."""
        return cls._canonical_document(
            Hnf1bCurationProfile(
                source_subject_id=subject_id,
                observations_by_id={
                    str(observation.observation_id): observation
                    for observation in observations
                },
            )
        )

    @staticmethod
    def _canonical_document(
        profile: Hnf1bCurationProfile, *, existing: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Project a ledger through its active corrections and resolutions.

        Contradicting reports are stored as blocking conflicts of the draft;
        publication refuses them until a curator decides.
        """
        document: dict[str, Any] = deepcopy(dict(existing or {}))
        document["hnf1bCuration"] = profile.model_dump(by_alias=True, mode="json")
        try:
            canonical = canonicalize_curation_document(document)
        except CurationProjectionError as exc:
            raise TypedImportApplyError(
                f"{profile.source_subject_id}: source ledger cannot be projected "
                f"({exc.code})"
            ) from exc
        validation_errors = _validator().validate(canonical)
        if validation_errors:
            raise TypedImportApplyError(
                f"{profile.source_subject_id}: projected phenopacket violates schema "
                f"constraints: {validation_errors}"
            )
        return canonical

    async def _imported_baselines(
        self, record_id: UUID, observations: Iterable[ReportObservation]
    ) -> dict[str, ReportObservation]:
        """Return each observation as its own import run originally wrote it.

        The append-only ledger is the only place that still separates what the
        importer stated from what a curator changed afterwards.
        """
        ids_by_run: dict[str, set[str]] = {}
        for observation in observations:
            if observation.source.import_run_id is not None:
                ids_by_run.setdefault(observation.source.import_run_id, set()).add(
                    str(observation.observation_id)
                )
        if not ids_by_run:
            return {}
        revisions = await self.db.execute(
            select(PhenopacketRevision.import_run_id, PhenopacketRevision.content_jsonb)
            .where(
                PhenopacketRevision.record_id == record_id,
                PhenopacketRevision.import_run_id.in_(
                    [UUID(run_id) for run_id in ids_by_run]
                ),
            )
            .order_by(PhenopacketRevision.revision_number)
        )
        baselines: dict[str, ReportObservation] = {}
        for run_id, content in revisions:
            stored = content["hnf1bCuration"]["observationsById"]
            for observation_id in ids_by_run[str(run_id)] & stored.keys():
                baselines.setdefault(
                    observation_id,
                    ReportObservation.model_validate(stored[observation_id]),
                )
        return baselines

    async def _refuse_unbound_collisions(
        self, dataset_id: UUID, subject_ids: Iterable[str]
    ) -> None:
        """Refuse new subjects whose record ID already belongs to another record.

        Whether such a record is the same person is a curator's decision; the
        database would only report a bare unique-constraint violation.
        """
        bound = await ImportRepository(self.db).bound_subject_ids(dataset_id)
        candidates = {
            f"phenopacket-{subject_id}"
            for subject_id in subject_ids
            if subject_id not in bound
        }
        existing = sorted(
            await self.db.scalars(
                select(Phenopacket.phenopacket_id)
                .where(Phenopacket.phenopacket_id.in_(candidates))
                # A soft-deleted record still occupies its unique ID.
                .execution_options(include_deleted=True)
            )
        )
        if existing:
            raise TypedImportApplyError(
                f"{len(existing)} records already exist without a source binding: "
                + ", ".join(existing[:_REPORTED_IDS])
            )

    async def _create_record(
        self, subject_id: str, observations: list[ReportObservation], run_id: UUID
    ) -> Phenopacket:
        """Create the draft record of a subject this dataset has not bound yet."""
        document = self._document_for_subject(subject_id, observations)
        record = Phenopacket(
            phenopacket_id=document["id"],
            phenopacket=document,
            revision=0,
            subject_id=subject_id,
            subject_sex=document["subject"].get("sex", "UNKNOWN_SEX"),
            provenance_status="source_bound",
            created_by_id=self.actor.id,
            draft_owner_id=self.actor.id,
        )
        self.db.add(record)
        await self.db.flush()
        await self._checkpoint("record")
        revision = await PhenopacketStateService(self.db)._append_revision(
            record,
            state="draft",
            content=document,
            change_patch=None,
            change_reason="typed source import",
            actor=self.actor,
            from_state=None,
            to_state="draft",
            event_type="source_imported",
            import_run_id=run_id,
        )
        record.editing_revision_id = revision.id
        return record

    async def _update_record(
        self,
        record: Phenopacket,
        observations: list[ReportObservation],
        run_id: UUID,
        manifest: SourceManifest,
    ) -> bool:
        """Merge new rows into a bound record; return whether it changed.

        Raises:
            ReimportConflict: if curator-owned work would be overwritten.
        """
        content = resolve_curator_content(record)
        profile = Hnf1bCurationProfile.model_validate(content["hnf1bCuration"])
        merged = merge_reimport(
            profile=profile,
            baselines=await self._imported_baselines(
                record.id, profile.observations_by_id.values()
            ),
            incoming=observations,
            provider=manifest.source_system,
            dataset_id=manifest.dataset_key,
        )
        if merged is None:
            return False
        if record.deleted_at is not None or record.state == "archived":
            raise ReimportConflict("changed source belongs to a retired record")
        if record.editing_revision_id is not None:
            raise ReimportConflict("changed source overlaps an active draft")
        document = self._canonical_document(
            profile.model_copy(update={"observations_by_id": merged}), existing=content
        )
        await self._checkpoint("record")
        await PhenopacketStateService(self.db).edit_record(
            record.id,
            new_content=document,
            change_reason="typed source reimport",
            expected_revision=record.revision,
            actor=self.actor,
            import_run_id=run_id,
        )
        return True

    async def _apply_subject(
        self,
        repository: ImportRepository,
        *,
        dataset_id: UUID,
        subject_id: str,
        observations: list[ReportObservation],
        run_id: UUID,
        manifest: SourceManifest,
    ) -> str:
        """Create, update or leave one record, refresh its bindings, name which."""
        binding = await repository.get_subject_binding(
            dataset_id=dataset_id, source_subject_id=subject_id
        )
        if binding is None:
            record = await self._create_record(subject_id, observations, run_id)
            outcome = "created"
        else:
            existing = await self.db.scalar(
                select(Phenopacket)
                .where(Phenopacket.id == binding.record_id)
                .options(selectinload(Phenopacket.editing_revision))
                .execution_options(include_deleted=True)
            )
            if existing is None:
                raise TypedImportApplyError("source binding points to no record")
            record = existing
            try:
                changed = await self._update_record(
                    record, observations, run_id, manifest
                )
            except ReimportConflict as exc:
                raise ReimportConflict(f"{record.phenopacket_id}: {exc}") from exc
            outcome = "updated" if changed else "unchanged"
        await repository.bind_subject(
            dataset_id=dataset_id, source_subject_id=subject_id, record_id=record.id
        )
        await self.db.flush()
        await self._checkpoint("revision")
        for observation in observations:
            await repository.bind_report(
                dataset_id=dataset_id,
                report_id=observation.identifiers.report_id,
                record_id=record.id,
                observation_id=observation.observation_id,
                run_id=run_id,
            )
        return outcome

    async def _already_applied(self, snapshot_id: Any) -> bool:
        """Return whether this exact transform/projection snapshot is complete."""
        return (
            await self.db.execute(
                select(SourceImportRun.id).where(
                    SourceImportRun.snapshot_id == snapshot_id,
                    SourceImportRun.transformer_version == TRANSFORMER_VERSION,
                    SourceImportRun.projection_version == PROJECTION_VERSION,
                    SourceImportRun.status == ImportRunStatus.APPLIED.value,
                )
            )
        ).scalar_one_or_none() is not None

    async def apply(
        self,
        *,
        manifest: SourceManifest,
        observations_by_subject: Mapping[str, list[ReportObservation]],
    ) -> TypedImportApplyResult:
        """Create operational provenance and clinical revisions atomically."""
        observations = self._validate_input(manifest, observations_by_subject)
        transaction = (
            self.db.begin_nested() if self.db.in_transaction() else self.db.begin()
        )
        async with transaction:
            repository = ImportRepository(self.db)
            dataset = await repository.get_or_create_dataset(
                source_system=manifest.source_system,
                dataset_key=manifest.dataset_key,
                subject_namespace=manifest.dataset_key,
            )
            await self._checkpoint("dataset")
            snapshot = await repository.get_or_create_snapshot(
                dataset_id=dataset.id,
                manifest_sha256=manifest.sha256,
                source_manifest=manifest,
                expected_counts={
                    "records": len(observations_by_subject),
                    "observations": len(observations),
                },
            )
            await self._checkpoint("snapshot")
            if await self._already_applied(snapshot.id):
                return TypedImportApplyResult(
                    applied=False,
                    records=len(observations_by_subject),
                    observations=len(observations),
                )
            run = await repository.create_run(
                snapshot_id=snapshot.id,
                transformer_version=TRANSFORMER_VERSION,
                projection_version=PROJECTION_VERSION,
                actor_id=self.actor.id,
            )
            run.status = ImportRunStatus.APPLYING.value
            await self.db.flush()
            await self._checkpoint("run")
            await self._refuse_unbound_collisions(dataset.id, observations_by_subject)
            outcomes: Counter[str] = Counter()
            conflicts: list[str] = []
            for subject_id, source_observations in sorted(
                observations_by_subject.items()
            ):
                try:
                    outcome = await self._apply_subject(
                        repository,
                        dataset_id=dataset.id,
                        subject_id=subject_id,
                        observations=self._with_import_run(
                            source_observations, str(run.id)
                        ),
                        run_id=run.id,
                        manifest=manifest,
                    )
                except ReimportConflict as exc:
                    # Keep going so one attempt names every record to review;
                    # the raise below still rolls all of them back.
                    conflicts.append(str(exc))
                    continue
                outcomes[outcome] += 1
            if conflicts:
                raise ReimportConflict(
                    f"{len(conflicts)} records need review before this import: "
                    + "; ".join(conflicts[:_REPORTED_IDS])
                )
            await repository.retire_missing_bindings(
                dataset_id=dataset.id,
                source_subject_ids=set(observations_by_subject),
                report_ids={
                    observation.identifiers.report_id for observation in observations
                },
            )
            await self._checkpoint("binding")
            await repository.supersede_applied_runs(dataset.id)
            await repository.finish_run(
                run,
                status=ImportRunStatus.APPLIED,
                observed_counts={
                    "records": len(observations_by_subject),
                    "observations": len(observations),
                },
                summary={"manifest": manifest.sha256, "outcomes": dict(outcomes)},
            )
        return TypedImportApplyResult(
            applied=True,
            records=len(observations_by_subject),
            observations=len(observations),
            outcomes=dict(outcomes),
        )


async def run_batch_import(
    db: AsyncSession,
    phenopackets: list[dict[str, Any]],
    *,
    dry_run: bool,
    actor: User,
) -> BatchImportResponse:
    """Validate and optionally commit a batch of phenopackets.

    In dry-run mode, all rows are checked against schema, variant formats,
    ontology conformance, and DB duplicate keys, but no rows are written.
    In live mode (dry_run=False), valid rows that do not already exist are
    committed as draft phenopackets via PhenopacketService.create.
    """
    results: list[BatchImportRowResult] = []
    seen_batch_ids: set[str] = set()
    sanitizer = PhenopacketSanitizer()
    validator = PhenopacketValidator()

    candidate_ids = {
        str(doc.get("id")).strip()
        for doc in phenopackets
        if isinstance(doc, dict)
        and doc.get("id") is not None
        and str(doc.get("id")).strip()
    }
    existing_ids: set[str] = set()
    if candidate_ids:
        existing_rows = await db.scalars(
            select(Phenopacket.phenopacket_id).where(
                Phenopacket.phenopacket_id.in_(candidate_ids)
            )
        )
        existing_ids = set(existing_rows.all())

    for idx, doc in enumerate(phenopackets):
        errors: list[str] = []
        warnings: list[str] = []

        raw_id = doc.get("id") if isinstance(doc, dict) else None
        phenopacket_id = str(raw_id).strip() if raw_id is not None else ""

        subject_id = ""
        if isinstance(doc, dict) and isinstance(doc.get("subject"), dict):
            raw_subj = doc["subject"].get("id")
            if raw_subj is not None:
                subject_id = str(raw_subj).strip()

        if not phenopacket_id:
            errors.append("Missing required field: id")
        if not subject_id:
            errors.append("Missing required field: subject.id")

        already_exists = False
        if phenopacket_id:
            if phenopacket_id in seen_batch_ids:
                errors.append(
                    f"Duplicate phenopacket ID '{phenopacket_id}' within batch"
                )
            else:
                seen_batch_ids.add(phenopacket_id)

            if phenopacket_id in existing_ids:
                already_exists = True
                errors.append(
                    f"Phenopacket with ID '{phenopacket_id}' already exists in database"
                )

        sanitized_doc: dict[str, Any] = doc if isinstance(doc, dict) else {}
        if isinstance(doc, dict):
            try:
                sanitized_doc = sanitizer.sanitize_phenopacket(doc)
                schema_errors = validator.validate(sanitized_doc)
                if schema_errors:
                    errors.extend(schema_errors)

                domain_errors = await DomainValidator(db).validate(sanitized_doc)
                if domain_errors:
                    errors.extend(domain_errors)
            except Exception as exc:
                errors.append(f"Validation error: {exc}")

        is_valid = len(errors) == 0 and not already_exists
        results.append(
            BatchImportRowResult(
                row_index=idx,
                phenopacket_id=phenopacket_id,
                subject_id=subject_id,
                valid=is_valid,
                errors=errors,
                warnings=warnings,
                already_exists=already_exists,
            )
        )

    committed_rows = 0
    if not dry_run:
        service = PhenopacketService(PhenopacketRepository(db))
        pending_rows: list[BatchImportRowResult] = []
        for row_result in results:
            if row_result.valid and not row_result.already_exists:
                doc = phenopackets[row_result.row_index]
                try:
                    async with db.begin_nested():
                        await service.create(
                            PhenopacketCreate(phenopacket=doc),
                            actor_id=actor.id,
                        )
                    pending_rows.append(row_result)
                except Exception as exc:
                    row_result.valid = False
                    row_result.errors.append(f"Commit failed: {exc}")
        if pending_rows:
            try:
                await db.commit()
                committed_rows = len(pending_rows)
            except Exception as exc:
                await db.rollback()
                for row_result in pending_rows:
                    row_result.valid = False
                    row_result.errors.append(f"Commit failed: {exc}")
    else:
        # Guarantee dry-run writes nothing
        await db.rollback()

    total_rows = len(phenopackets)
    valid_rows = sum(1 for r in results if r.valid)
    invalid_rows = total_rows - valid_rows

    return BatchImportResponse(
        dry_run=dry_run,
        total_rows=total_rows,
        valid_rows=valid_rows,
        invalid_rows=invalid_rows,
        committed_rows=committed_rows,
        results=results,
    )
