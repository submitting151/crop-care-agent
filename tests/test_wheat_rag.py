from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from PIL import Image

from crop_agent.diagnosis_contracts import AttachmentRef, CaseRef, DiagnosisRequest, ResolvedPhoto
from crop_agent.diagnosis_service import diagnose_turn
from crop_agent.weather import WeatherEvidence
from crop_agent.wheat_rag import search


class WheatRoutingTest(unittest.TestCase):
    def test_optional_temperature_shares_the_photo_assessor(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'sample.jpg'
            Image.new('RGB', (256, 256), 'green').save(path)
            photo = ResolvedPhoto(AttachmentRef('sample'), path)
            for weather in (None, WeatherEvidence('2026-11-28', '现场', temperature_c=0)):
                with self.subTest(weather=weather):
                    assessor = Mock(return_value=({'crop': '小麦', 'status': 'unclear', 'location': '叶面',
                                                   'observation': '照片不清楚', 'gap': '需补拍',
                                                   'next': 'collect', 'question': '能否补拍？', 'candidate': ''}, 10))
                    req = DiagnosisRequest(CaseRef('case', 'wheat'), 1, 'run', '', (photo,), weather=weather)
                    result = diagnose_turn(req, assess=assessor).result
                    data, images = assessor.call_args.args
                    self.assertEqual((assessor.call_count, len(images), result.next_action.kind), (1, 1, 'collect'))
                    self.assertEqual(data.get('本轮天气', {}).get('temperature_c'), 0 if weather else None)

    def test_matching_fact_is_passed_to_review_and_trace(self):
        answer = dict(crop='小麦', status='visible_symptoms', location='叶面',
                      observation='老病斑的坏死组织内可见针尖样细小黑点', gap='需要鉴别',
                      next='compare', question='', candidate='')
        final = {**answer, 'next': 'collect', 'question': '能否拍清黑点所在的位置？'}
        assessor = Mock(side_effect=[(answer, 5), (final, 5)])
        events = []
        req = DiagnosisRequest(CaseRef('case', 'wheat'), 2, 'run', '同一片叶的近处观察')
        result = diagnose_turn(req, assess=assessor, emit=events.append).result
        card = assessor.call_args.args[2][0]
        self.assertEqual(card[1], ('s_black',))
        self.assertIn('s_black', next(e.message for e in events if e.stage == 'retrieved_references'))
        self.assertEqual(result.references[0].url, card[3])
        self.assertEqual(result.status, 'pending')

    def test_empty_and_weather_only_queries_abstain(self):
        for query in ('', '气温 19 度，昨天没有下雨'):
            self.assertFalse(search(query))
