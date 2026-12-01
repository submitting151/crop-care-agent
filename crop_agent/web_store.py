"""SQLite and local photo storage for the web case workflow."""

from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
from uuid import uuid4

from PIL import Image

from .diagnosis_contracts import ProgressEvent
from .photo import load_upright_photo

BYTES_PER_MIB = 1024 * 1024
DEFAULT_UPLOAD_LIMIT_MIB = 32
MEDIA_TYPES = {'JPEG': 'image/jpeg', 'MPO': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}


class NotFound(ValueError):
    pass


class Conflict(ValueError):
    pass


class TrialLimit(ValueError):
    pass


class EvidenceRejected(ValueError):
    pass


class PhotoTooLarge(ValueError):
    def __init__(self, max_bytes: int, actual_bytes: int | None = None):
        super().__init__(f'照片大小不能超过 {max_bytes // BYTES_PER_MIB} MiB。')
        self.max_bytes = max_bytes
        self.actual_bytes = actual_bytes


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def required(row, message):
    if row is None:
        raise NotFound(message)
    return dict(row)


def run_view(row):
    run = dict(row)
    context = run.pop('context')
    run['timing'] = json.loads(context).get('timing') if context else None
    for field in ('input', 'events', 'result', 'error'):
        run[field] = json.loads(run[field]) if run[field] is not None else None
    return run


class WebCaseStore:
    def __init__(self, root: Path, *, upload_limit_mib: int = DEFAULT_UPLOAD_LIMIT_MIB, shared=False):
        self.shared = shared
        if upload_limit_mib < 1:
            raise ValueError('上传上限至少为 1 MiB。')
        self.max_upload_bytes = upload_limit_mib * BYTES_PER_MIB
        self.root = Path(root).resolve()
        self.photos = self.root / 'attachments'
        self.photos.mkdir(parents=True, exist_ok=True)
        self.database = self.root / 'web_cases.sqlite3'
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cases (
                    case_id TEXT PRIMARY KEY, crop_id TEXT NOT NULL,
                    region_id TEXT, plot_id TEXT, sample_id TEXT
                );
                CREATE TABLE IF NOT EXISTS visitors (
                    case_id TEXT PRIMARY KEY REFERENCES cases(case_id), owner TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attachments (
                    attachment_id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(case_id),
                    filename TEXT NOT NULL, sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL,
                    media_type TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
                    UNIQUE (case_id, sha256)
                );
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(case_id),
                    evidence_version INTEGER NOT NULL, submission_id TEXT,
                    retry_of TEXT UNIQUE REFERENCES runs(run_id),
                    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'completed', 'failed')),
                    created_at TEXT NOT NULL, finished_at TEXT,
                    input TEXT NOT NULL, events TEXT NOT NULL DEFAULT '[]', result TEXT, error TEXT, context TEXT,
                    UNIQUE (case_id, submission_id)
                );
                CREATE INDEX IF NOT EXISTS runs_by_case ON runs(case_id, evidence_version);
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_run
                    ON runs(case_id) WHERE status IN ('queued', 'running');
            """)

    @contextmanager
    def connection(self, *, write=False):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    @staticmethod
    def _case(db, case_id):
        return required(db.execute('SELECT * FROM cases WHERE case_id = ?', (case_id,)).fetchone(),
                        '找不到该病例。')

    def check_owner(self, case_id, owner):
        with self.connection() as db:
            required(db.execute('SELECT 1 FROM visitors WHERE case_id=? AND owner=?', (case_id, owner)).fetchone(),
                     '找不到该病例。')

    def create_case(self, fields, owner=None):
        case = {'case_id': uuid4().hex, **fields}
        with self.connection(write=True) as db:
            if self.shared:
                if not owner:
                    raise ValueError('缺少试用会话。')
                if db.execute('SELECT COUNT(*) FROM visitors WHERE created_at >= ?', (now()[:10],)).fetchone()[0] >= 120:
                    raise TrialLimit('今天的建档额度已用完。')
            db.execute("""INSERT INTO cases (case_id, crop_id, region_id, plot_id, sample_id)
                          VALUES (:case_id, :crop_id, :region_id, :plot_id, :sample_id)""", case)
            if self.shared:
                db.execute('INSERT INTO visitors VALUES (?,?,?)', (case['case_id'], owner, now()))
        return case

    def list_cases(self, owner=None):
        with self.connection() as db:
            if self.shared:
                return [dict(row) for row in db.execute(
                    'SELECT c.* FROM cases c JOIN visitors v USING(case_id) WHERE v.owner=? ORDER BY c.rowid DESC',
                    (owner,))]
            return [dict(row) for row in db.execute('SELECT * FROM cases ORDER BY rowid DESC')]

    def open_case(self, case_id):
        with self.connection() as db:
            case = self._case(db, case_id)
            attachments = [dict(row) for row in db.execute(
                'SELECT * FROM attachments WHERE case_id = ? ORDER BY rowid', (case_id,))]
            runs = [run_view(row) for row in db.execute(
                'SELECT * FROM runs WHERE case_id = ? ORDER BY rowid', (case_id,))]
        return {'case': case, 'attachments': attachments, 'runs': runs,
                'evidence_version': runs[-1]['evidence_version'] if runs else 0}

    @staticmethod
    def _attachment(db, case_id, attachment_id):
        return required(db.execute(
            'SELECT * FROM attachments WHERE case_id = ? AND attachment_id = ?',
            (case_id, attachment_id),
        ).fetchone(), '找不到该病例中的附件。')

    def attachment(self, case_id, attachment_id):
        with self.connection() as db:
            return self._attachment(db, case_id, attachment_id)

    def photo_path(self, attachment):
        return self.photos / attachment['case_id'] / attachment['sha256']

    def upload(self, case_id, filename, source, *, size_hint: int | None = None):
        with self.connection() as db:
            self._case(db, case_id)
        if size_hint is not None and size_hint > self.max_upload_bytes:
            raise PhotoTooLarge(self.max_upload_bytes, size_hint)
        folder = self.photos / case_id
        folder.mkdir(exist_ok=True)
        digest = sha256()
        size = 0
        staging = None
        try:
            with NamedTemporaryFile(dir=folder, suffix='.upload', delete=False) as temp:
                staging = Path(temp.name)
                for block in iter(lambda: source.read(64 * 1024), b''):
                    size += len(block)
                    if size > self.max_upload_bytes:
                        raise PhotoTooLarge(self.max_upload_bytes)
                    digest.update(block)
                    temp.write(block)
            with load_upright_photo(staging) as image:
                width, height = image.size
            with Image.open(staging) as original:
                media_type = MEDIA_TYPES[original.format]
            attachment = {
                'attachment_id': uuid4().hex, 'case_id': case_id,
                'filename': filename.replace('\\', '/').rsplit('/', 1)[-1][:255] or 'photo',
                'sha256': digest.hexdigest(), 'size_bytes': size, 'media_type': media_type,
                'width': width, 'height': height,
            }
            target = self.photo_path(attachment)
            with self.connection(write=True) as db:
                existing = db.execute(
                    'SELECT * FROM attachments WHERE case_id = ? AND sha256 = ?',
                    (case_id, attachment['sha256']),
                ).fetchone()
                if self.shared and existing is None:
                    used = db.execute('SELECT COALESCE(SUM(size_bytes),0) FROM attachments').fetchone()[0]
                    if used + size > 128 * BYTES_PER_MIB:
                        raise TrialLimit('试用站临时图片空间已满，请稍后再试。')
                if existing is None or not target.is_file():
                    staging.replace(target)
                if existing is not None:
                    return dict(existing)
                db.execute("""INSERT INTO attachments
                              VALUES (:attachment_id, :case_id, :filename, :sha256, :size_bytes,
                                      :media_type, :width, :height)""", attachment)
            return attachment
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)

    @staticmethod
    def _run(db, case_id, run_id):
        return required(db.execute('SELECT * FROM runs WHERE case_id = ? AND run_id = ?',
                                   (case_id, run_id)).fetchone(), '找不到该病例中的诊断运行。')

    def get_run(self, case_id, run_id):
        with self.connection() as db:
            return run_view(self._run(db, case_id, run_id))

    @staticmethod
    def _idle_version(db, case_id):
        active = db.execute(
            "SELECT 1 FROM runs WHERE case_id = ? AND status IN ('queued', 'running')", (case_id,)
        ).fetchone()
        if active:
            raise Conflict('病例已有诊断运行，请先等待结果。')
        return db.execute('SELECT COALESCE(MAX(evidence_version), 0) FROM runs WHERE case_id = ?',
                          (case_id,)).fetchone()[0]

    def _insert_run(self, db, case_id, version, payload, *, submission_id=None, retry_of=None):
        if self.shared:
            active = db.execute("SELECT COUNT(*) FROM runs WHERE status IN ('queued','running')").fetchone()[0]
            if active:
                raise TrialLimit('试用站正在分析另一份样本，请稍后重新提交。')
            total, personal = db.execute("""
                SELECT COUNT(*), COALESCE(SUM(v.owner=(SELECT owner FROM visitors WHERE case_id=?)),0)
                FROM runs r JOIN visitors v ON v.case_id=r.case_id WHERE r.created_at >= ?""",
                (case_id, now()[:10])).fetchone()
            if total >= 24 or personal >= 3:
                raise TrialLimit('今天的试用额度已用完。')
        run_id = uuid4().hex
        db.execute("""INSERT INTO runs
                      (run_id, case_id, evidence_version, submission_id, retry_of, status, created_at, input)
                      VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)""",
                   (run_id, case_id, version, submission_id, retry_of, now(), payload))
        return run_view(self._run(db, case_id, run_id))

    def enqueue(self, case_id, turn):
        payload = encode(turn)
        with self.connection(write=True) as db:
            self._case(db, case_id)
            prior = db.execute('SELECT * FROM runs WHERE case_id = ? AND submission_id = ?',
                               (case_id, turn['submission_id'])).fetchone()
            if prior is not None:
                if prior['input'] != payload:
                    raise Conflict('同一个 submission_id 已用于不同的提交。')
                return run_view(prior), False
            current = self._idle_version(db, case_id)
            if turn['base_evidence_version'] != current:
                raise Conflict('病例已有新证据，请刷新后再提交。')
            for attachment_id in turn['attachment_ids']:
                self._attachment(db, case_id, attachment_id)
            if current and turn['attachment_ids']:
                if turn.get('photo_relation') != 'same_leaf':
                    raise EvidenceRejected('请确认补证照片来自同一片叶；其他叶片可新建巡查。')
                if not (turn['user_message'].strip() or turn.get('field_observation') or turn.get('weather')):
                    used = {row[0] for row in db.execute("""
                        SELECT photo.value FROM runs, json_each(runs.input, '$.attachment_ids') AS photo
                        WHERE case_id = ? AND status = 'completed'
                    """, (case_id,))}
                    if used.issuperset(turn['attachment_ids']):
                        raise EvidenceRejected('这些照片已用于前面的诊断，请换一张同一片叶的新照片或补充实际观察。')
            return self._insert_run(db, case_id, current + 1, payload, submission_id=turn['submission_id']), True

    def retry(self, case_id, run_id):
        with self.connection(write=True) as db:
            old = self._run(db, case_id, run_id)
            existing = db.execute('SELECT * FROM runs WHERE retry_of = ?', (run_id,)).fetchone()
            if existing is not None:
                return run_view(existing), False
            if old['status'] != 'failed':
                raise Conflict('只有失败的运行可以重试。')
            if old['evidence_version'] != self._idle_version(db, case_id):
                raise Conflict('已有更新的证据版本，请从当前病例继续。')
            return self._insert_run(db, case_id, old['evidence_version'], old['input'], retry_of=run_id), True

    def start(self, run_id):
        with self.connection(write=True) as db:
            return db.execute("UPDATE runs SET status = 'running' WHERE run_id = ? AND status = 'queued'",
                              (run_id,)).rowcount == 1

    def diagnosis_context(self, case_id, version):
        with self.connection() as db:
            case = self._case(db, case_id)
            previous = db.execute("""
                SELECT result, context FROM runs WHERE case_id = ? AND evidence_version < ?
                    AND status = 'completed' AND COALESCE(json_extract(context, '$.reuse_evidence'), 1) = 1
                    ORDER BY evidence_version DESC LIMIT 1
            """, (case_id, version)).fetchone()
        return case, (json.loads(previous['result']) if previous else {}), (
            json.loads(previous['context']) if previous else {}
        )

    def get_events(self, case_id, run_id):
        with self.connection() as db:
            run = required(db.execute(
                'SELECT status, events FROM runs WHERE case_id = ? AND run_id = ?', (case_id, run_id),
            ).fetchone(), '找不到该病例中的诊断运行。')
        return run['status'], json.loads(run['events'])

    def record_event(self, event: ProgressEvent):
        with self.connection(write=True) as db:
            row = db.execute('SELECT events FROM runs WHERE run_id = ?', (event.run_id,)).fetchone()
            events = json.loads(row['events'])
            events.append(asdict(event))
            db.execute("UPDATE runs SET events = ? WHERE run_id = ? AND status = 'running'",
                       (encode(events), event.run_id))

    @staticmethod
    def _finish(db, run_id, *, elapsed_ms, result=None, context=None, error=None):
        events = json.loads(db.execute('SELECT events FROM runs WHERE run_id = ?', (run_id,)).fetchone()['events'])
        stage = 'failed' if error else 'completed'
        event = ProgressEvent(run_id, len(events) + 1, stage, elapsed_ms, error['message'] if error else '诊断已保存。')
        events.append(asdict(event))
        db.execute("""UPDATE runs SET status = ?, finished_at = ?, events = ?, result = ?, context = ?, error = ?
                      WHERE run_id = ? AND status IN ('queued', 'running')""",
                   (stage, now(), encode(events), encode(result) if result else None,
                    encode(context) if context else None, encode(error) if error else None, run_id))

    def finish(self, run_id, **outcome):
        with self.connection(write=True) as db:
            self._finish(db, run_id, **outcome)

    def recover_interrupted(self):
        with self.connection(write=True) as db:
            interrupted = db.execute("SELECT run_id, events FROM runs WHERE status IN ('queued', 'running')").fetchall()
            for row in interrupted:
                events = json.loads(row['events'])
                self._finish(db, row['run_id'], elapsed_ms=events[-1]['elapsed_ms'] if events else 0,
                             error={'code': 'interrupted', 'message': '上次运行因服务重启中断，可以重试。'})
