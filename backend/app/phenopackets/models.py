"""Phenopackets v2 SQLAlchemy models and Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.schema import conv

from app.database import Base
from app.phenopackets.review.schemas import ActionCapability

if TYPE_CHECKING:
    from app.models.user import User


# SQLAlchemy Models
class Phenopacket(Base):
    """Core phenopacket storage model.

    Fields:
        - version: GA4GH Phenopackets schema version (String, e.g., "2.0")
        - schema_version: Detailed schema version (String, e.g., "2.0.0")
        - revision: Optimistic locking counter (Integer, increments on update)
    """

    __tablename__ = "phenopackets"
    __table_args__ = (
        CheckConstraint(
            "editing_revision_id IS NULL OR draft_owner_id IS NOT NULL",
            name=conv("ck_phenopackets_active_edit_owner"),
        ),
        Index("idx_phenopackets_editing_revision_id", "editing_revision_id"),
        Index(
            "idx_phenopackets_head_published_revision_id",
            "head_published_revision_id",
        ),
    )

    # Primary key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    # Core fields
    phenopacket_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    version: Mapped[str] = mapped_column(
        String(10),
        default="2.0",
        comment="GA4GH Phenopackets schema version (e.g., '2.0', '2.1')",
    )
    phenopacket: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)

    # Optimistic locking
    revision: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
        comment="Revision counter for optimistic locking (increments on each update)",
    )

    # Denormalized fields (computed from JSONB)
    subject_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    subject_sex: Mapped[Optional[str]] = mapped_column(String(20), index=True)
    provenance_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="legacy_unbound",
        server_default="legacy_unbound",
        comment="Operational provenance only: source_bound, legacy_unbound, or manual",
    )

    # Full-text search vector of the working copy, filled by a database trigger
    # that calls phenopacket_search_vector(). Deferred: only SQL ever uses it.
    search_vector: Mapped[Optional[Any]] = mapped_column(
        TSVECTOR, nullable=True, deferred=True
    )

    # Generated columns for server-side sorting (computed by PostgreSQL)
    # These are STORED generated columns that auto-update when phenopacket changes
    # SQLAlchemy Computed() tells ORM these are server-managed, preventing INSERT errors
    features_count: Mapped[Optional[int]] = mapped_column(
        Computed(
            "jsonb_array_length("
            "COALESCE(phenopacket->'phenotypicFeatures', '[]'::jsonb))",
            persisted=True,
        ),
        comment="Count of phenotypicFeatures (auto-computed by PostgreSQL)",
    )
    has_variant: Mapped[Optional[bool]] = mapped_column(
        Computed(
            "jsonb_array_length("
            "COALESCE(phenopacket->'interpretations', '[]'::jsonb)) > 0",
            persisted=True,
        ),
        comment="Has genomic interpretations (auto-computed by PostgreSQL)",
    )

    # Metadata
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Audit actor FKs (Wave 5a): reference users.id instead of storing a
    # free-form username. Nullable so we don't lose history when a user
    # is deleted (ON DELETE SET NULL). Username is rendered through the
    # ``*_by_user`` relationships below for API responses.
    created_by_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    updated_by_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    schema_version: Mapped[str] = mapped_column(String(20), default="2.0.0")

    # Soft delete fields
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Timestamp when record was soft-deleted (NULL if active)",
    )
    deleted_by_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="User id who performed the soft delete",
    )

    # Relationships to resolve username from FK. ``viewonly=True`` so
    # ORM flushes don't try to back-populate the User side — we only
    # read these relationships when rendering responses. The
    # repository's ``_with_actor_eager_loads`` helper applies
    # ``selectinload`` on every read path that is eventually rendered
    # through ``build_phenopacket_response``; after ``session.refresh``
    # on a freshly-committed phenopacket, callers that need the
    # username must re-fetch via ``get_by_id`` to re-apply the eager
    # loads (the service layer does this).
    created_by_user: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[created_by_id], viewonly=True
    )
    updated_by_user: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[updated_by_id], viewonly=True
    )
    deleted_by_user: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[deleted_by_id], viewonly=True
    )

    # Wave 7 D.1: state machine columns
    state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="draft",
        server_default="draft",
        index=True,
    )
    editing_revision_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("phenopacket_revisions.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    head_published_revision_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("phenopacket_revisions.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    draft_owner_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    draft_owner: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[draft_owner_id], viewonly=True
    )
    editing_revision: Mapped[Optional["PhenopacketRevision"]] = relationship(
        "PhenopacketRevision",
        foreign_keys=[editing_revision_id],
        viewonly=True,
        primaryjoin="Phenopacket.editing_revision_id==PhenopacketRevision.id",
    )


class Family(Base):
    """Family relationships model."""

    __tablename__ = "families"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    family_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    family_phenopacket: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    proband_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    pedigree: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB)
    files: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, default=list)
    meta_data: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Cohort(Base):
    """Cohort model for population studies."""

    __tablename__ = "cohorts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    cohort_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    cohort_phenopacket: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    members: Mapped[List[str]] = mapped_column(JSONB, default=list)
    meta_data: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Resource(Base):
    """Resource metadata for ontologies and data sources."""

    __tablename__ = "resources"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    resource_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    namespace_prefix: Mapped[Optional[str]] = mapped_column(String(50))
    url: Mapped[Optional[str]] = mapped_column(String(500))
    version: Mapped[Optional[str]] = mapped_column(String(50))
    iri_prefix: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PhenopacketAudit(Base):
    """Audit log for phenopacket changes."""

    __tablename__ = "phenopacket_audit"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    phenopacket_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    old_value: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB)
    new_value: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB)
    changed_by_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="User id of the actor who performed the change",
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    change_reason: Mapped[Optional[str]] = mapped_column(Text)
    change_patch: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB)
    change_summary: Mapped[Optional[str]] = mapped_column(Text)

    # Relationship for resolving the actor's username on read. viewonly
    # because audit rows are immutable once written.
    changed_by_user: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[changed_by_id], viewonly=True
    )


class PhenopacketRevision(Base):
    """Immutable snapshot of a phenopacket at a state transition.

    Each row represents one revision of a phenopacket, created when the
    record transitions between workflow states or when a draft is saved.

    See .planning/specs/2026-04-12-wave-7-d1-state-machine-design.md §5.2.
    """

    __tablename__ = "phenopacket_revisions"
    __table_args__ = (
        CheckConstraint(
            "actor_role IS NULL OR actor_role IN ('viewer', 'curator', 'admin')",
            name=conv("ck_phenopacket_revisions_actor_role"),
        ),
        CheckConstraint(
            "content_sha256 IS NULL OR content_sha256 ~ '^sha256:[0-9a-f]{64}$'",
            name=conv("ck_phenopacket_revisions_content_sha256"),
        ),
        CheckConstraint(
            "ledger_version IS NULL OR ledger_version = 2",
            name=conv("ck_phenopacket_revisions_ledger_version"),
        ),
        CheckConstraint(
            "decision_metadata IS NULL OR "
            "(ledger_version IS NOT NULL AND ledger_version = 2)",
            name=conv("ck_phenopacket_revisions_decision_metadata_ledger"),
        ),
        Index(
            "idx_phenopacket_revisions_parent_revision_id",
            "parent_revision_id",
        ),
        Index("idx_phenopacket_revisions_actor_id", "actor_id"),
        # Curated searchable text, computed by PostgreSQL.
        Column(
            "search_vector",
            TSVECTOR,
            Computed("phenopacket_search_vector(content_jsonb)", persisted=True),
        ),
        Index(
            "idx_phenopacket_revisions_search_vector",
            "search_vector",
            postgresql_using="gin",
            postgresql_where=text("state = 'published'"),
        ),
    )
    # A mapped generated column is read back by every INSERT. Only searches need
    # this one; they reach it through __table__.
    __mapper_args__ = {"exclude_properties": ["search_vector"]}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("phenopackets.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_revision_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("phenopacket_revisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    content_jsonb: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    change_patch: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSONB)
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=False,
    )
    import_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("source_import_runs.id", ondelete="RESTRICT", use_alter=True),
        nullable=True,
    )
    from_state: Mapped[Optional[str]] = mapped_column(Text)
    to_state: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="snapshot", server_default="snapshot"
    )
    profile_schema_version: Mapped[Optional[str]] = mapped_column(String(128))
    projection_version: Mapped[Optional[str]] = mapped_column(String(128))
    ledger_hash: Mapped[Optional[str]] = mapped_column(String(128))
    projection_hash: Mapped[Optional[str]] = mapped_column(String(128))
    actor_role: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decision_metadata: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB, nullable=True
    )
    content_sha256: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ledger_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    actor: Mapped["User"] = relationship("User", foreign_keys=[actor_id], viewonly=True)

    # Kept as a transient compatibility shim for legacy ORM call sites while
    # migrations remove the stored flag. The only persisted head authority is
    # ``Phenopacket.head_published_revision_id``.
    @property
    def is_head_published(self) -> bool:
        """Return the legacy constructor hint; never use it for authorization."""
        return getattr(self, "_legacy_is_head_published", False)

    @is_head_published.setter
    def is_head_published(self, value: bool) -> None:
        self._legacy_is_head_published = value


# The relationships above reference ``User`` by string name. SQLAlchemy resolves
# those names against the declarative registry at mapper-configuration time
# (first ORM query), so the ``User`` class must already be imported by then.
# The ``TYPE_CHECKING`` import alone is not enough — it never runs at runtime.
# Without this line, configuring the ``Phenopacket`` mapper before any module
# that imports ``User`` raises ``InvalidRequestError: expression 'User' failed
# to locate a name``. Importing here (after every model above is defined, to
# avoid a circular import via ``app.database``) guarantees registration.
# See https://docs.sqlalchemy.org/en/20/orm/basic_relationships.html
from app.models.user import User  # noqa: E402,F401


# Pydantic Schemas for API
class OntologyClass(BaseModel):
    """Ontology term reference."""

    id: str
    label: Optional[str] = None


class TimeElement(BaseModel):
    """Time element for onset, age, and other temporal data."""

    age: Optional[Dict[str, str]] = None  # iso8601duration
    age_range: Optional[Dict[str, Any]] = None
    ontology_class: Optional[OntologyClass] = None
    timestamp: Optional[str] = None
    interval: Optional[Dict[str, Any]] = None


class Evidence(BaseModel):
    """Evidence for an assertion."""

    evidence_code: OntologyClass
    reference: Optional[Dict[str, str]] = None


class PhenotypicFeature(BaseModel):
    """Phenotypic feature observation."""

    type: OntologyClass
    excluded: Optional[bool] = False
    severity: Optional[OntologyClass] = None
    modifiers: Optional[List[OntologyClass]] = None
    onset: Optional[TimeElement] = None
    resolution: Optional[TimeElement] = None
    evidence: Optional[List[Evidence]] = None


class Measurement(BaseModel):
    """Clinical measurement."""

    assay: OntologyClass
    value: Dict[str, Any]  # Can be Quantity, OntologyClass, or other types
    time_observed: Optional[TimeElement] = None
    procedure: Optional[Dict[str, Any]] = None
    interpretation: Optional[OntologyClass] = None


class Disease(BaseModel):
    """Disease diagnosis."""

    term: OntologyClass
    excluded: Optional[bool] = False
    onset: Optional[TimeElement] = None
    resolution: Optional[TimeElement] = None
    disease_stage: Optional[List[OntologyClass]] = None
    clinical_tnm_finding: Optional[List[OntologyClass]] = None
    primary_site: Optional[OntologyClass] = None


class VariationDescriptor(BaseModel):
    """Genomic variation descriptor."""

    id: Optional[str] = None
    variation: Optional[Dict[str, Any]] = None
    label: Optional[str] = None
    description: Optional[str] = None
    gene_context: Optional[Dict[str, str]] = None
    expressions: Optional[List[Dict[str, Any]]] = None
    vcf_record: Optional[Dict[str, Any]] = None
    molecule_context: Optional[str] = None
    structural_type: Optional[OntologyClass] = None
    allelic_state: Optional[OntologyClass] = None


class VariantInterpretation(BaseModel):
    """Interpretation of a genomic variant."""

    acmg_pathogenicity_classification: Optional[str] = None
    therapeutic_actionability: Optional[str] = None
    variation_descriptor: VariationDescriptor


class GenomicInterpretation(BaseModel):
    """Genomic interpretation."""

    subject_or_biosample_id: str
    interpretation_status: str
    variant_interpretation: Optional[VariantInterpretation] = None


class Diagnosis(BaseModel):
    """Clinical diagnosis with genomic interpretations."""

    disease: OntologyClass
    genomic_interpretations: Optional[List[GenomicInterpretation]] = None


class Interpretation(BaseModel):
    """Clinical interpretation."""

    id: str
    progress_status: str
    diagnosis: Optional[Diagnosis] = None


class Treatment(BaseModel):
    """Medical treatment."""

    agent: OntologyClass
    route_of_administration: Optional[OntologyClass] = None
    dose_intervals: Optional[List[Dict[str, Any]]] = None
    drug_type: Optional[str] = None


class MedicalAction(BaseModel):
    """Medical action taken."""

    treatment: Optional[Treatment] = None
    procedure: Optional[Dict[str, Any]] = None
    radiation_therapy: Optional[Dict[str, Any]] = None
    therapeutic_regimen: Optional[OntologyClass] = None
    treatment_target: Optional[OntologyClass] = None
    treatment_intent: Optional[OntologyClass] = None
    response_to_treatment: Optional[OntologyClass] = None
    adverse_events: Optional[List[OntologyClass]] = None
    treatment_termination_reason: Optional[OntologyClass] = None


class Individual(BaseModel):
    """Individual/subject information."""

    id: str
    alternate_ids: Optional[List[str]] = None
    date_of_birth: Optional[str] = None
    time_at_last_encounter: Optional[TimeElement] = None
    vital_status: Optional[Dict[str, Any]] = None
    sex: Optional[str] = None
    karyotypic_sex: Optional[str] = None
    gender: Optional[OntologyClass] = None
    taxonomy: Optional[OntologyClass] = None


class File(BaseModel):
    """File reference."""

    uri: str
    individual_to_file_identifiers: Optional[Dict[str, str]] = None
    file_attributes: Optional[Dict[str, str]] = None


class MetaData(BaseModel):
    """Metadata for the phenopacket."""

    created: str
    created_by: str
    submitted_by: Optional[str] = None
    resources: List[Dict[str, str]]
    phenopacket_schema_version: str = "2.0.0"
    external_references: Optional[List[Dict[str, str]]] = None


class PhenopacketSchema(BaseModel):
    """Complete phenopacket schema."""

    id: str
    subject: Individual
    phenotypic_features: Optional[List[PhenotypicFeature]] = None
    measurements: Optional[List[Measurement]] = None
    biosamples: Optional[List[Dict[str, Any]]] = None
    interpretations: Optional[List[Interpretation]] = None
    diseases: Optional[List[Disease]] = None
    medical_actions: Optional[List[MedicalAction]] = None
    files: Optional[List[File]] = None
    meta_data: MetaData

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        """Validate phenopacket ID format."""
        if not v.startswith("phenopacket:"):
            v = f"phenopacket:HNF1B:{v}"
        return v


# API Request/Response Models
class PhenopacketCreate(BaseModel):
    """Request model for creating a phenopacket.

    Note: ``created_by`` is no longer accepted in the request body —
    the authenticated actor's user id is always used (Wave 5a FK-ify).
    Any ``created_by`` field in the incoming JSON is silently ignored.
    """

    phenopacket: Dict[str, Any]


class PhenopacketUpdate(BaseModel):
    """Request model for updating a phenopacket.

    Includes optimistic locking support via revision field and audit trail
    support via change_reason field. ``updated_by`` is no longer accepted —
    the authenticated actor is always used.
    """

    phenopacket: Dict[str, Any]
    revision: Optional[int] = Field(
        None,
        description=(
            "Optimistic-locking revision (required unless supplied via If-Match "
            "header). Update returns 409 Conflict when the current row revision "
            "differs."
        ),
    )
    change_reason: str = Field(
        ..., min_length=1, description="Reason for the change (audit trail)"
    )


class PhenopacketDelete(BaseModel):
    """Request model for deleting a phenopacket.

    Uses request body to avoid URL length limitations with query parameters.
    """

    change_reason: str = Field(
        ..., min_length=1, description="Reason for deletion (audit trail)"
    )
    revision: int = Field(
        ...,
        description=(
            "Required optimistic-locking revision. Delete returns 409 Conflict "
            "when the current row revision differs."
        ),
    )


class PhenopacketResponse(BaseModel):
    """Response model for phenopacket queries."""

    id: str
    phenopacket_id: str
    version: str  # GA4GH schema version
    revision: int  # Optimistic locking counter
    phenopacket: Dict[str, Any]
    created_at: datetime
    updated_at: datetime
    schema_version: str
    created_by: Optional[str] = None
    updated_by: Optional[str] = None

    # Wave 7 D.1: state machine fields
    # Optional so non-curator callers receive state=None (spec §7.2).
    state: Optional[str] = "draft"
    head_published_revision_id: Optional[int] = None
    editing_revision_id: Optional[int] = None
    draft_owner_id: Optional[int] = None
    draft_owner_username: Optional[str] = None
    # Wave 7 D.2: derived from editing_revision.state when in-flight, else pp.state.
    # None when include_state=False (non-curator callers).
    effective_state: Optional[str] = None
    transition_capabilities: List[ActionCapability] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class PhenopacketSearchQuery(BaseModel):
    """Search query parameters."""

    phenotypes: Optional[List[str]] = Field(
        None, description="HPO term IDs to search for"
    )
    diseases: Optional[List[str]] = Field(
        None, description="MONDO disease IDs to search for"
    )
    variants: Optional[List[str]] = Field(
        None, description="Variant labels to search for"
    )
    measurements: Optional[List[Dict[str, str]]] = Field(
        None, description="LOINC codes for measurements"
    )
    sex: Optional[str] = Field(None, description="Subject sex filter")
    min_age: Optional[int] = Field(None, description="Minimum age in years")
    max_age: Optional[int] = Field(None, description="Maximum age in years")


class PhenopacketAuditResponse(BaseModel):
    """Response model for phenopacket audit trail entries.

    Unified view over two underlying sources:
    - ``source='audit'``    — rows from ``phenopacket_audit`` (CREATE + legacy
      pre-Wave-7 UPDATE/DELETE entries).
    - ``source='revision'`` — rows from ``phenopacket_revisions`` (Wave 7 D.1
      state-machine transitions and inplace-save drafts).

    Both sources share the common fields; revision-only fields (``state_transition``)
    are ``None`` for audit-source entries and vice versa (``old_value``,
    ``new_value``, ``change_summary``).
    """

    id: str
    phenopacket_id: str
    action: str
    changed_by: Optional[str] = None
    changed_at: datetime
    change_reason: Optional[str] = None
    change_summary: Optional[str] = None
    change_patch: Optional[Any] = None  # JSONB can store arrays or objects
    old_value: Optional[Dict[str, Any]] = None
    new_value: Optional[Dict[str, Any]] = None
    # Wave 7 D.1: merged audit view
    source: str = "audit"  # 'audit' | 'revision'
    state_transition: Optional[Dict[str, Optional[str]]] = None  # {from, to}

    model_config = ConfigDict(from_attributes=True)


class AggregationResult(BaseModel):
    """Result of aggregation queries."""

    label: str
    count: int
    percentage: Optional[float] = None
    hpo_id: Optional[str] = None
    details: Optional[Dict[str, Any]] = None


# Wave 7 D.1: state-machine Pydantic schemas (§7.3)


class ApprovalAttestation(BaseModel):
    """Affirmative statements required for an independent approval decision."""

    independent_review: Literal[True]
    no_unmanaged_conflict: Literal[True]


class TransitionRequest(BaseModel):
    """Request body for POST /phenopackets/{id}/transitions.

    See .planning/specs/2026-04-12-wave-7-d1-state-machine-design.md §7.3.
    """

    to_state: Literal[
        "draft",
        "in_review",
        "changes_requested",
        "approved",
        "published",
        "archived",
    ]
    reason: str = Field(..., min_length=1, max_length=500)
    revision: int
    candidate_revision_id: Optional[int] = Field(None, gt=0)
    candidate_content_sha256: Optional[str] = Field(
        None, pattern=r"^sha256:[0-9a-f]{64}$"
    )
    approved_revision_id: Optional[int] = Field(None, gt=0)
    approved_content_sha256: Optional[str] = Field(
        None, pattern=r"^sha256:[0-9a-f]{64}$"
    )
    attestation: Optional[ApprovalAttestation] = None

    @model_validator(mode="before")
    @classmethod
    def validate_approval_attestation(cls, value: Any) -> Any:
        """Give every missing/false approval attestation one stable error code."""
        if not isinstance(value, dict) or value.get("to_state") != "approved":
            return value
        attestation = value.get("attestation")
        if not isinstance(attestation, dict) or any(
            attestation.get(field) is not True
            for field in ("independent_review", "no_unmanaged_conflict")
        ):
            raise PydanticCustomError(
                "attestation_required",
                "Approval requires affirmative independent-review and "
                "no-conflict attestations.",
            )
        return value

    @model_validator(mode="after")
    def validate_conditional_fields(self) -> "TransitionRequest":
        """Require only the exact-snapshot fields for the selected transition."""
        candidate_fields_present = bool(
            self.model_fields_set
            & {
                "candidate_revision_id",
                "candidate_content_sha256",
                "attestation",
            }
        )
        approved_fields_present = bool(
            self.model_fields_set
            & {
                "approved_revision_id",
                "approved_content_sha256",
            }
        )

        if self.to_state == "approved":
            if approved_fields_present:
                raise ValueError("approval rejects approved snapshot fields")
            if (
                self.candidate_revision_id is None
                or self.candidate_content_sha256 is None
                or self.attestation is None
            ):
                raise ValueError(
                    "approval requires candidate snapshot fields and attestation"
                )
            return self

        if self.to_state == "published":
            if candidate_fields_present:
                raise ValueError("publication rejects candidate and attestation fields")
            if (
                self.approved_revision_id is None
                or self.approved_content_sha256 is None
            ):
                raise ValueError("publication requires approved snapshot fields")
            return self

        if candidate_fields_present or approved_fields_present:
            raise ValueError("conditional snapshot fields are not allowed")
        return self


class RevisionResponse(BaseModel):
    """Response model for a single phenopacket revision row.

    See .planning/specs/2026-04-12-wave-7-d1-state-machine-design.md §7.3.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    record_id: str  # UUID serialized as string
    # populated via join with phenopackets table
    phenopacket_id: str
    revision_number: int
    state: str
    from_state: Optional[str] = None
    to_state: str
    is_head_published: bool
    change_reason: str
    actor_id: int
    actor_username: Optional[str] = None
    actor_role: Optional[str] = None
    actor_role_at_decision_recorded: bool = False
    decision_metadata: Optional[Dict[str, Any]] = None
    content_sha256: Optional[str] = None
    ledger_version: Optional[int] = None
    change_patch: Optional[List[Dict[str, Any]]] = None
    created_at: datetime
    # populated only on /{id}/revisions/{rev_id}
    content_jsonb: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def derive_recorded_role_flag(self) -> "RevisionResponse":
        """Label only immutable role snapshots as recorded decision evidence."""
        self.actor_role_at_decision_recorded = self.actor_role is not None
        return self


class BatchImportRequest(BaseModel):
    """Request model for batch import of phenopackets."""

    phenopackets: list[dict[str, Any]] = Field(
        ..., min_length=1, max_length=200, description="List of raw phenopacket objects"
    )


class BatchImportRowResult(BaseModel):
    """Validation and execution result for a single batch import row."""

    row_index: int = Field(..., description="0-based index of row in batch")
    phenopacket_id: str = Field(..., description="Phenopacket identifier")
    subject_id: str = Field(..., description="Subject identifier")
    valid: bool = Field(
        ..., description="Whether row passed validations and does not conflict"
    )
    errors: list[str] = Field(
        default_factory=list, description="Validation or conflict errors"
    )
    warnings: list[str] = Field(default_factory=list, description="Advisory warnings")
    already_exists: bool = Field(
        False, description="Whether phenopacket ID already exists in DB"
    )


class BatchImportResponse(BaseModel):
    """Response model for batch import execution or dry-run."""

    dry_run: bool = Field(..., description="Whether this execution was a dry-run")
    total_rows: int = Field(..., description="Total rows in submitted batch")
    valid_rows: int = Field(..., description="Count of valid rows")
    invalid_rows: int = Field(..., description="Count of invalid rows")
    committed_rows: int = Field(..., description="Count of rows committed to database")
    results: list[BatchImportRowResult] = Field(
        ..., description="Per-row validation and execution details"
    )
