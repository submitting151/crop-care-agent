"""Plan the next field action from one version of the diagnostic evidence."""
from .decision import Decision, evaluate
from .diagnosis_contracts import CareHandoff, NextAction


def plan_care(handoff: CareHandoff) -> tuple[Decision, NextAction, str | None]:
    case = handoff.case
    point = ' / '.join(x for x in (case.region_id, case.plot_id, case.sample_id) if x) or '本次样点'
    decision = evaluate(handoff.observation, point=point, previous=handoff.previous_decision)
    if handoff.rejected_question:
        return decision, NextAction('collect', handoff.gap, handoff.rejected_question), handoff.rejected_question
    if handoff.status != 'pending':
        return decision, NextAction(decision.action, decision.reason, decision.next_step), None
    if handoff.already_requested:
        return decision, NextAction('expert', handoff.gap or '回传后证据仍不足。',
                                    '请保留两次记录，交植保人员复核。取得新证据后可继续此病例。'), None
    question = handoff.proposed_question or '请补充最明显异常处的现场所见，或拍同一片叶子的对焦近照。'
    return decision, NextAction('collect', handoff.gap or '当前证据不足，需要核对现场所见。', question), question
