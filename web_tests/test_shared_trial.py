import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from crop_agent.web_api import create_app
from crop_agent.web_store import WebCaseStore, TrialLimit


class SharedTrialTest(unittest.TestCase):
    def test_visitors_only_see_their_own_cases(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {'CROP_SHARED_DEMO':'1','DEEPSEEK_API_KEY':''}):
            with TestClient(create_app(Path(folder)), base_url='https://trial.test') as client:
                case = client.post('/cases', json={}).json()['case_id']
                self.assertEqual(len(client.get('/cases').json()), 1)
                self.assertEqual(client.post(f'/cases/{case}/runs', json={
                    'submission_id':'first','base_evidence_version':0,'user_message':'巡查'}).status_code, 503)
                client.cookies.clear()
                self.assertEqual(client.get('/cases').json(), [])
                self.assertEqual(client.get(f'/cases/{case}').status_code, 404)

    def test_quota_counts_new_runs_only(self):
        with TemporaryDirectory() as folder:
            store = WebCaseStore(Path(folder), shared=True)
            for i in range(4):
                case = store.create_case(dict(crop_id='wheat',sample_id=None,region_id=None,plot_id=None),
                                         owner='visitor')['case_id']
                turn = dict(submission_id='first',base_evidence_version=0,attachment_ids=[],user_message='巡查')
                if i == 3:
                    with self.assertRaises(TrialLimit):
                        store.enqueue(case, turn)
                    break
                run, created = store.enqueue(case, turn)
                self.assertTrue(created)
                self.assertFalse(store.enqueue(case, turn)[1])
                store.recover_interrupted()
