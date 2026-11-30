"""One diagnosis turn and the data a host can persist or send over HTTP."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal

from .decision import Decision, FieldObservation, Observation, PhotoEvidence, PhotoRegion
from .weather import WeatherEvidence


@dataclass(frozen=True)
class CaseRef:
    case_id: str | None
    crop_id: str
    region_id: str | None = None
    plot_id: str | None = None
    sample_id: str | None = None


@dataclass(frozen=True)
class AttachmentRef:
    attachment_id: str
    original_attachment_id: str | None = None
    region: PhotoRegion | None = None
    processing_version: str | None = None

    def crop(self, region: PhotoRegion, version: str) -> 'AttachmentRef':
        original_id = self.original_attachment_id or self.attachment_id
        key = repr((original_id, region, version)).encode()
        return AttachmentRef('crop:' + sha256(key).hexdigest(), original_id, region, version)


@dataclass(frozen=True)
class ResolvedPhoto:
    """Internal input resolved by the host from a case-owned attachment ID."""

    ref: AttachmentRef
    path: Path
    quality: PhotoEvidence | None = None

    @property
    def region(self) -> PhotoRegion | None:
        return self.ref.region


@dataclass(frozen=True)
class DiagnosisRequest:
    case: CaseRef
    evidence_version: int
    run_id: str
    user_message: str
    photos: tuple[ResolvedPhoto, ...] = ()
    observed_at: str | None = None
    field_observation: FieldObservation | None = None
    weather: WeatherEvidence | None = None
    previous_observation: Observation | None = None
    previous_decision: Decision | None = None
    previous_question: str = ''
    previous_summary: str = ''
    previous_photo: ResolvedPhoto | None = None
    followup_exhausted: bool = False


DiagnosisStatus = Literal['candidate', 'no_visible_symptoms', 'pending']
ProgressStage = Literal[
    'preparing_evidence', 'assessing', 'reviewing_crop', 'crop_review_failed', 'retrieved_references',
    'reviewing_references', 'reviewing_examples', 'planning_care', 'evidence_rejected', 'analysis_limit_reached', 'completed', 'failed',
]


@dataclass(frozen=True)
class ProgressEvent:
    run_id: str
    sequence: int
    stage: ProgressStage
    elapsed_ms: int
    message: str


@dataclass(frozen=True)
class DiseaseCandidate:
    disease_id: str | None
    name: str


@dataclass(frozen=True)
class EvidenceSummary:
    location: str
    description: str
    assessment_inputs: tuple[AttachmentRef, ...]


@dataclass(frozen=True)
class Reference:
    name: str
    url: str


@dataclass(frozen=True)
class CareReview:
    status: str
    attempts: int = 0
    tokens: int = 0
    selected: str | None = None
    retrieved: tuple[str, ...] = ()
    source: Reference | None = None


@dataclass(frozen=True)
class AutoCrop:
    attachment: AttachmentRef
    photo_number: int
    feature: str


@dataclass(frozen=True)
class NextAction:
    kind: Literal['collect', 'observe', 'recheck', 'expert']
    reason: str
    instruction: str


@dataclass(frozen=True)
class Usage:
    model: str
    assessment_attempts: int
    total_tokens: int


ImageFormat = Literal['png', 'jpeg']


@dataclass(frozen=True)
class ModelAttemptTiming:
    image_format: ImageFormat
    image_count: int
    encoding_ms: int
    image_bytes: int
    request_bytes: int | None
    roundtrip_ms: int | None


@dataclass(frozen=True)
class DiagnosisResult:
    case: CaseRef
    evidence_version: int
    run_id: str
    observed_at: str | None
    status: DiagnosisStatus
    candidates: tuple[DiseaseCandidate, ...]
    observations: tuple[EvidenceSummary, ...]
    evidence_gaps: tuple[str, ...]
    next_action: NextAction
    followup_question: str | None
    references: tuple[Reference, ...]
    auto_crop: AutoCrop | None
    usage: Usage
    elapsed_ms: int
    stop_reason: Literal['unrelated_evidence', 'unsuitable_photo', 'time_limit', 'call_limit'] | None = None
    care_review: CareReview | None = None


@dataclass(frozen=True)
class CareHandoff:
    case: CaseRef
    run_id: str
    evidence_version: int
    status: DiagnosisStatus
    observation: Observation
    location: str
    gap: str
    proposed_question: str
    rejected_question: str | None
    already_requested: bool
    previous_decision: Decision | None
    attachment_ids: tuple[str, ...]


@dataclass(frozen=True)
class DiagnosisOutcome:
    result: DiagnosisResult
    observation: Observation
    care_handoff: CareHandoff
    decision: Decision
