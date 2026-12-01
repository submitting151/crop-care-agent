"""FastAPI entry point for the crop inspection workflow."""

from asyncio import sleep
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import json
import logging
import os
from hashlib import sha256
from secrets import token_urlsafe
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal, cast

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator
from starlette.concurrency import run_in_threadpool

from .decision import Decision, FieldObservation, Observation
from .diagnosis_contracts import (
    AttachmentRef, CaseRef, DiagnosisRequest, DiagnosisResult, ImageFormat, ModelAttemptTiming, ProgressEvent, ResolvedPhoto,
)
from .diagnosis_service import AssessmentDeadlineExceeded, diagnose_turn, request_care_selection
from .vision import VisionAnalysisError
from .weather import WeatherEvidence
from .web_store import Conflict, DEFAULT_UPLOAD_LIMIT_MIB, EvidenceRejected, NotFound, PhotoTooLarge, TrialLimit, WebCaseStore

LOGGER = logging.getLogger(__name__)
ANALYSIS_BUDGET_SECONDS = 45
DEFAULT_DATA = Path(__file__).resolve().parents[1] / 'data' / 'web'
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
RESTORE_OBSERVATION = TypeAdapter(Observation)
RESTORE_DECISION = TypeAdapter(Decision)


class NewCase(BaseModel):
    model_config = ConfigDict(extra='forbid')

    crop_id: Identifier = 'wheat'
    region_id: Identifier | None = None
    plot_id: Identifier | None = None
    sample_id: Identifier | None = None


class TurnInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    submission_id: Identifier
    base_evidence_version: int = Field(ge=0, strict=True)
    attachment_ids: list[Identifier] = Field(default_factory=list, max_length=2)
    user_message: str = Field(default='', max_length=4000)
    photo_relation: Literal['same_leaf', 'different_leaf', 'unsure'] | None = None
    observed_at: AwareDatetime | None = None
    field_observation: FieldObservation | None = Field(
        default=None, description='按实填写现场观察。没有检查株数与异常株数时，省略这两个字段。',
    )
    weather: WeatherEvidence | None = Field(default=None, description='有实际天气记录时填写，可省略。')

    @model_validator(mode='after')
    def check_evidence(self):
        if (not self.attachment_ids and not self.user_message.strip()
                and self.field_observation is None and self.weather is None):
            raise ValueError('请上传照片或输入巡查观察。')
        if len(set(self.attachment_ids)) != len(self.attachment_ids):
            raise ValueError('同一轮请勿重复选择同一张照片。')
        return self


class UploadedPhoto(BaseModel):
    case_id: str
    attachment_id: str
    filename: str
    sha256: str
    size_bytes: int
    media_type: str
    width: int
    height: int


class UploadLimitDetail(BaseModel):
    code: Literal['photo_too_large']
    message: str
    max_bytes: int
    actual_bytes: int | None


class UploadLimitError(BaseModel):
    detail: UploadLimitDetail


class RunError(BaseModel):
    code: str
    message: str


class RunTiming(BaseModel):
    queue_ms: int | None
    execution_ms: int
    attempts: list[ModelAttemptTiming]


class RunView(BaseModel):
    run_id: str
    case_id: str
    submission_id: str | None
    retry_of: str | None
    evidence_version: int
    status: Literal['queued', 'running', 'completed', 'failed']
    created_at: str
    finished_at: str | None
    input: TurnInput
    events: list[ProgressEvent]
    result: DiagnosisResult | None
    error: RunError | None
    timing: RunTiming | None = None


class CaseDetail(BaseModel):
    case: CaseRef
    attachments: list[UploadedPhoto]
    runs: list[RunView]
    evidence_version: int


def _resolve_photo(store, case_id, attachment_id, *, required=True):
    attachment = store.attachment(case_id, attachment_id)
    path = store.photo_path(attachment)
    if required and not path.is_file():
        raise FileNotFoundError(path)
    return ResolvedPhoto(AttachmentRef(attachment_id), path)


def _run_diagnosis(store, case_id, run_id, *, assess=None, image_format: ImageFormat = 'png'):
    if not store.start(run_id):
        return
    start = monotonic()
    worker_started = datetime.now(timezone.utc)
    attempts: list[ModelAttemptTiming] = []
    queue_ms = None
    error = result = context = None
    try:
        run = store.get_run(case_id, run_id)
        created = datetime.fromisoformat(run['created_at'])
        queue_ms = max(0, round((worker_started - created).total_seconds() * 1000))
        turn = TurnInput.model_validate(run['input'])
        version = run['evidence_version']
        case, prior, previous = store.diagnosis_context(case_id, version)
        previous_photo_id = previous.get('photo_id')
        previous_observation = RESTORE_OBSERVATION.validate_python(previous['observation']) if previous else None
        previous_decision = RESTORE_DECISION.validate_python(previous['decision']) if previous else None
        prior_summary = '。'.join(
            part for observation in prior.get('observations', [])
            for part in (observation['location'], observation['description']) if part
        )
        outcome = diagnose_turn(
            DiagnosisRequest(
                case=CaseRef(**case),
                evidence_version=version,
                run_id=run_id,
                user_message=turn.user_message,
                photos=tuple(_resolve_photo(store, case_id, item) for item in turn.attachment_ids),
                observed_at=turn.observed_at.isoformat() if turn.observed_at else None,
                field_observation=turn.field_observation,
                weather=turn.weather,
                previous_observation=previous_observation,
                previous_decision=previous_decision,
                previous_question=prior.get('followup_question') or '',
                followup_exhausted=prior.get('next_action', {}).get('kind') == 'expert',
                previous_summary=prior_summary,
                previous_photo=_resolve_photo(store, case_id, previous_photo_id, required=False) if previous_photo_id else None,
            ),
            assess=assess,
            care_model=request_care_selection if assess is None else None,
            emit=store.record_event,
            budget_seconds=ANALYSIS_BUDGET_SECONDS,
            image_format=image_format,
            on_timing=attempts.append,
        )
        result = asdict(outcome.result)
        context = {
            'reuse_evidence': outcome.result.stop_reason not in ('unrelated_evidence', 'unsuitable_photo'),
            'observation': asdict(outcome.observation),
            'decision': asdict(outcome.decision),
            'care_handoff': asdict(outcome.care_handoff),
            'care_action': asdict(outcome.result.next_action),
            'photo_id': turn.attachment_ids[-1] if turn.attachment_ids else previous_photo_id,
        }
    except AssessmentDeadlineExceeded:
        error = {'code': 'assessment_timeout', 'message': '本轮达到 45 秒分析上限，已保存证据，可以重试。'}
    except VisionAnalysisError as exc:
        error = {'code': 'vision_unavailable', 'message': str(exc)}
    except FileNotFoundError:
        error = {'code': 'attachment_missing', 'message': '病例的照片文件缺失，请重新上传原图或提交新证据。'}
    except Exception:
        LOGGER.exception('Diagnosis run %s failed', run_id)
        error = {'code': 'diagnosis_failed', 'message': '诊断未完成，请重试。'}
    execution_ms = int((monotonic() - start) * 1000)
    stored_context = context or {}
    stored_context['timing'] = {
        'queue_ms': queue_ms, 'execution_ms': execution_ms, 'attempts': [asdict(item) for item in attempts],
    }
    store.finish(run_id, elapsed_ms=execution_ms, result=result if error is None else None,
                 context=stored_context, error=error)


async def _progress_stream(store, case_id, run_id, latest, cursor):
    yield ': connected\n\n'
    heartbeat = monotonic()
    while True:
        status, events = latest
        for event in events:
            if event['sequence'] > cursor:
                cursor = event['sequence']
                payload = json.dumps(event, ensure_ascii=False)
                yield f'id: {cursor}\ndata: {payload}\n\n'
                heartbeat = monotonic()
        if status in ('completed', 'failed'):
            yield f'event: finished\ndata: {json.dumps({"status": status})}\n\n'
            return
        if monotonic() - heartbeat >= 10:
            yield ': keep-alive\n\n'
            heartbeat = monotonic()
        await sleep(0.5)
        latest = await run_in_threadpool(store.get_events, case_id, run_id)


def _image_format():
    value = os.environ.get('CROP_WEB_IMAGE_FORMAT', 'png').strip().lower()
    if value not in ('png', 'jpeg'):
        raise ValueError('CROP_WEB_IMAGE_FORMAT 必须是 png 或 jpeg。')
    return cast(ImageFormat, value)


def _get_store(request: Request) -> WebCaseStore:
    store = request.app.state.case_store
    if store.shared and 'case_id' in request.path_params:
        store.check_owner(request.path_params['case_id'], _owner(request.cookies.get('__Host-crop-session', '')))
    return store


def _owner(token):
    return sha256(token.encode()).hexdigest()


Store = Annotated[WebCaseStore, Depends(_get_store)]


def create_app(data_dir: Path | None = None, *, assess=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        root = data_dir if data_dir is not None else Path(os.environ.get('CROP_WEB_DATA_DIR', DEFAULT_DATA))
        try:
            upload_limit_mib = int(os.environ.get('CROP_WEB_MAX_UPLOAD_MIB', str(DEFAULT_UPLOAD_LIMIT_MIB)))
            if upload_limit_mib < 1:
                raise ValueError
        except ValueError as exc:
            raise ValueError('CROP_WEB_MAX_UPLOAD_MIB 必须是正整数。') from exc
        app.state.image_format = _image_format()
        app.state.case_store = WebCaseStore(root, upload_limit_mib=upload_limit_mib,
                                           shared=os.getenv('CROP_SHARED_DEMO') == '1')
        app.state.case_store.recover_interrupted()
        yield

    app = FastAPI(title='农作物病害巡查 API', lifespan=lifespan)

    @app.get('/health')
    def health(store: Store):
        return {'status': 'ready', 'shared': store.shared,
                'model_configured': bool(os.getenv('DEEPSEEK_API_KEY', '').strip())}

    @app.exception_handler(TrialLimit)
    async def trial_limit(_request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=429)

    @app.exception_handler(NotFound)
    async def not_found(_request: Request, exc: NotFound):
        return JSONResponse({'detail': str(exc)}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request: Request, exc: Conflict):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(EvidenceRejected)
    async def invalid_evidence(_request: Request, exc: EvidenceRejected):
        return JSONResponse({'detail': str(exc)}, status_code=422)

    @app.post('/cases', status_code=201, response_model=CaseRef)
    def create_case(body: NewCase, store: Store, request: Request, response: Response):
        if not store.shared:
            return store.create_case(body.model_dump())
        token = request.cookies.get('__Host-crop-session') or token_urlsafe(32)
        case = store.create_case(body.model_dump(), _owner(token))
        response.set_cookie('__Host-crop-session', token, secure=True, httponly=True, samesite='strict', path='/')
        return case

    @app.get('/cases', response_model=list[CaseRef])
    def list_cases(store: Store, request: Request):
        return store.list_cases(_owner(request.cookies.get('__Host-crop-session', '')))

    @app.get('/cases/{case_id}', response_model=CaseDetail)
    def open_case(case_id: str, store: Store):
        return store.open_case(case_id)

    @app.post(
        '/cases/{case_id}/attachments', status_code=201, response_model=UploadedPhoto,
        responses={413: {'model': UploadLimitError, 'description': '照片超过单张上传上限'}},
    )
    def upload_photo(case_id: str, file: Annotated[UploadFile, File()], store: Store):
        try:
            return store.upload(case_id, file.filename or 'photo', file.file, size_hint=file.size)
        except NotFound:
            raise
        except TrialLimit:
            raise
        except PhotoTooLarge as exc:
            detail = UploadLimitDetail(
                code='photo_too_large', message=str(exc), max_bytes=exc.max_bytes, actual_bytes=exc.actual_bytes,
            )
            raise HTTPException(413, detail.model_dump()) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/cases/{case_id}/attachments/{attachment_id}', response_class=FileResponse)
    def read_photo(case_id: str, attachment_id: str, store: Store):
        photo = store.attachment(case_id, attachment_id)
        path = store.photo_path(photo)
        if not path.is_file():
            raise NotFound('照片文件缺失，请重新上传。')
        return FileResponse(path, media_type=photo['media_type'])

    @app.post('/cases/{case_id}/runs', status_code=202, response_model=RunView)
    def submit_turn(
        case_id: str,
        body: Annotated[TurnInput, Body(openapi_examples={
            'photo_only': {
                'summary': '单张照片初诊',
                'description': '用上传返回的附件 ID 替换示例值，证据版本填写病例当前版本。',
                'value': {
                    'submission_id': 'first-visit',
                    'base_evidence_version': 0,
                    'attachment_ids': ['填入实际附件 ID'],
                    'user_message': '请观察这张小麦叶片照片。',
                },
            },
        })],
        background: BackgroundTasks,
        store: Store,
        request: Request,
    ):
        if store.shared and not os.getenv('DEEPSEEK_API_KEY', '').strip():
            raise HTTPException(503, '试用站正在配置模型，请稍后再提交。')
        exclude = {'photo_relation'} if body.photo_relation is None else set()
        run, created = store.enqueue(case_id, body.model_dump(mode='json', exclude=exclude))
        if created:
            background.add_task(_run_diagnosis, store, case_id, run['run_id'], assess=assess,
                                image_format=request.app.state.image_format)
        return run

    @app.get('/cases/{case_id}/runs/{run_id}', response_model=RunView)
    def read_run(case_id: str, run_id: str, store: Store):
        return store.get_run(case_id, run_id)

    @app.get('/cases/{case_id}/runs/{run_id}/events', response_class=StreamingResponse)
    async def watch_run(
        case_id: str, run_id: str, store: Store,
        last_event_id: Annotated[int, Header(alias='Last-Event-ID', ge=0)] = 0,
    ):
        latest = await run_in_threadpool(store.get_events, case_id, run_id)
        return StreamingResponse(
            _progress_stream(store, case_id, run_id, latest, last_event_id),
            media_type='text/event-stream',
            headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
        )

    @app.post('/cases/{case_id}/runs/{run_id}/retry', status_code=202, response_model=RunView)
    def retry_run(case_id: str, run_id: str, background: BackgroundTasks, store: Store, request: Request):
        if store.shared and not os.getenv('DEEPSEEK_API_KEY', '').strip():
            raise HTTPException(503, '试用站正在配置模型，请稍后再提交。')
        run, created = store.retry(case_id, run_id)
        if created:
            background.add_task(_run_diagnosis, store, case_id, run['run_id'], assess=assess,
                                image_format=request.app.state.image_format)
        return run

    return app


app = create_app()
