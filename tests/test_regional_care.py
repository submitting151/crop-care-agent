from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from crop_agent.decision import Observation
from crop_agent.diagnosis_contracts import CareHandoff, CaseRef, NextAction
from crop_agent.regional_care import review_care
from crop_agent.vision import VisionAnalysisError


class RegionalCareTest(TestCase):
    def setUp(self):
        self.handoff = CareHandoff(CaseRef('c', '小麦', region_id='河南省郑州市'), 'r', 1,
                                   'candidate', Observation(crop='小麦', note='【田间采录】\n生育期：越冬期'),
                                   '叶面', '', '', None, False, None, ())
        self.action = NextAction('recheck', '疑似', '复查同一地块')

    def test_region_stage_crop_mismatch_and_spurious_citation(self):
        response = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop', message=
                                   SimpleNamespace(content='{"action_id":"hn_winter_cold"}'))])
        for h in (replace(self.handoff, case=CaseRef('c','小麦',region_id='河北省')),
                  replace(self.handoff, observation=Observation(crop='水稻', note=self.handoff.observation.note)),
                  replace(self.handoff, observation=Observation(crop='小麦', note='【田间采录】\n生育期：抽穗期'))):
            review, action = review_care(h, self.action, Mock(return_value=response), None)
            self.assertEqual((review.retrieved, review.status, review.source, action),
                             ((), 'invalid_response', None, self.action))

    def test_optional_model_failure_preserves_plan(self):
        review, action = review_care(self.handoff, self.action, Mock(side_effect=VisionAnalysisError('error')), None)
        self.assertEqual((review.status, review.attempts, action), ('model_unavailable', 1, self.action))
        self.assertIn('hn_winter_cold', review.retrieved)

    def test_budget_and_required_referral(self):
        decide = Mock()
        self.assertEqual(review_care(self.handoff, self.action, decide, 0)[0].status, 'budget_exhausted')
        expert = NextAction('expert', '', '请转植保人员')
        self.assertEqual(review_care(self.handoff, expert, decide, None)[1], expert)
        decide.assert_not_called()
