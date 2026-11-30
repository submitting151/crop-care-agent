"""Ground a separate text model decision in scoped field actions."""
from dataclasses import asdict, replace
from functools import lru_cache
import json
from pathlib import Path
from time import monotonic

from .diagnosis_contracts import CareReview, Reference
from .vision import VisionAnalysisError


@lru_cache(maxsize=1)
def regional_library():
    path = Path(__file__).with_name('knowledge') / 'regional_care.json'
    return json.loads(path.read_text(encoding='utf8'))


def review_care(handoff, action, decide, deadline):
    note = handoff.observation.note
    rows = note.rpartition('【田间采录】')[2].splitlines() if '【田间采录】' in note else ()
    fields = dict(line.split('：', 1) for line in rows if '：' in line)
    region = (handoff.case.region_id or '').strip()
    stage = fields.get('生育期', '').strip()
    facts = [f for f in regional_library()
             if (region == f['region'] or region.startswith(f['region'] + '省'))
             and handoff.observation.crop in (f['crop'], '冬' + f['crop']) and stage in f['stages']]
    # An additional local task must never override a required retake or expert referral.
    if action.kind not in ('observe', 'recheck'):
        facts = []
    retrieved = tuple(f['id'] for f in facts)
    choices = {'base': action.instruction, **{f['id']: f['instruction'] for f in facts}}
    if action.kind in ('recheck', 'observe'):
        choices['record_change'] = '复查同一样点时对照上次照片，记录异常部位和分布是否有变化。'
    elif action.kind == 'collect' and not handoff.rejected_question:
        choices['annotated_closeup'] = '请补拍同一片叶的异常处近照，并指出它在原图中的位置。'
    if len(choices) == 1:
        return CareReview('required_action'), action
    if deadline is not None and deadline - monotonic() < 1:
        return CareReview('budget_exhausted', retrieved=retrieved), action
    vision = handoff.observation.vision
    payload = {'区域': region, '生育期': stage, '作物': handoff.observation.crop,
               '状态': handoff.status, '候选': vision.candidates if vision else (),
               '所见': vision.symptoms if vision else (), '证据缺口': handoff.gap,
               '现场记录': fields,
               '田间检查': asdict(handoff.observation.field_observation) if handoff.observation.field_observation else None,
               '天气': asdict(handoff.observation.weather) if handoff.observation.weather else None,
               '下一步类型': action.kind, '规则依据': action.reason, '可选动作': choices,
               '地域资料': facts}
    try:
        response = decide(payload, deadline)
    except (VisionAnalysisError, TimeoutError):
        return CareReview('model_unavailable', attempts=1, retrieved=retrieved), action
    used = response.usage.total_tokens if response.usage else 0
    try:
        choice = response.choices[0]
        selected = json.loads(choice.message.content)['action_id']
        if choice.finish_reason != 'stop' or selected not in choices:
            raise ValueError('invalid care selection')
    except (IndexError, KeyError, TypeError, ValueError, AttributeError):
        return CareReview('invalid_response', attempts=1, tokens=used, retrieved=retrieved), action
    fact = next((f for f in facts if f['id'] == selected), None)
    if fact:
        ref = Reference(fact['title'] + ' · ' + fact['published'], fact['url'])
        action = replace(action, instruction=action.instruction + ' ' + fact['instruction'])
    else:
        ref = None
        if selected == 'record_change':
            action = replace(action, instruction=action.instruction + ' ' + choices[selected])
        elif selected == 'annotated_closeup':
            action = replace(action, instruction=choices[selected])
    return CareReview('completed', attempts=1, tokens=used, selected=selected,
                      retrieved=retrieved, source=ref), action
