from asyncio import sleep
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from httpx2 import MockTransport, Response
from openai import DefaultAsyncHttpxClient
from PIL import Image

from crop_agent.vision import VisionAnalysisError
from crop_agent.web_api import create_app
from crop_agent.web_store import BYTES_PER_MIB, PhotoTooLarge, WebCaseStore


def leaf_photo():
    with BytesIO() as buffer:
        Image.new('RGB', (420, 380), 'green').save(buffer, format='PNG')
        return buffer.getvalue()


def assess_answer(*, pending=False):
    return ({
        'crop': '小麦', 'status': 'visible_symptoms', 'location': '叶尖', 'observation': '见橙色小斑',
        'gap': '无法核对隆起' if pending else '', 'candidate': '' if pending else '小麦锈病',
        'next': 'collect' if pending else 'done', 'question': '请核对同一片叶的橙斑是否隆起。',
    }, 60)


class WebCaseTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def case_url(self, client):
        response = client.post('/cases', json={'sample_id': 'A1', 'plot_id': 'wheat-plot'})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()['crop_id'], 'wheat')
        return '/cases/' + response.json()['case_id']

    def upload(self, client, url, *, data=None):
        response = client.post(url + '/attachments', files={
            'file': ('leaf.jpg', leaf_photo() if data is None else data, 'image/jpeg'),
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_named_crop_and_versioned_care_handoff(self):
        answer, tokens = assess_answer()
        model = Mock(return_value=({**answer, 'crop': '水稻', 'candidate': '疑似水稻叶斑'}, tokens))
        with TestClient(create_app(self.root, assess=model)) as client:
            self.assertEqual(client.post('/cases', json={'crop_id': '   '}).status_code, 422)
            case = client.post('/cases', json={'crop_id': ' 水稻 ', 'region_id': '甲乡', 'plot_id': 'B02'}).json()
            url = '/cases/' + case['case_id']
            photo = self.upload(client, url)
            turn = {'submission_id': 'rice-1', 'base_evidence_version': 0,
                    'attachment_ids': [photo['attachment_id']]}
            run_id = client.post(url + '/runs', json=turn).json()['run_id']
            run = client.get(url + '/runs/' + run_id).json()
            self.assertEqual(client.get(url).json()['case']['crop_id'], '水稻')
            self.assertEqual(run['result']['case'], case)
            self.assertEqual(model.call_args.args[0]['作物'], '水稻')
            with sqlite3.connect(self.root / 'web_cases.sqlite3') as db:
                context = json.loads(db.execute('SELECT context FROM runs WHERE run_id=?', (run_id,)).fetchone()[0])
            handoff = context['care_handoff']
            self.assertEqual((handoff['case'], handoff['run_id'], handoff['evidence_version']), (case, run_id, 1))
            self.assertEqual(handoff['attachment_ids'], turn['attachment_ids'])
            self.assertEqual(context['care_action'], run['result']['next_action'])
            self.assertEqual(model.call_count, 1)

    def test_upload_diagnose_reopen_and_supplement_same_wheat_case(self):
        model = Mock(side_effect=[assess_answer(pending=True), assess_answer()])
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            attachment = self.upload(client, url)
            photo_id = attachment['attachment_id']
            self.assertEqual(attachment['media_type'], 'image/png')
            self.assertEqual((attachment['width'], attachment['height']), (420, 380))
            self.assertEqual(self.upload(client, url)['attachment_id'], photo_id)
            image = client.get(url + '/attachments/' + photo_id)
            self.assertEqual(image.content, leaf_photo())
            self.assertEqual(image.headers['content-type'], 'image/png')
            initial = {'submission_id': 'first', 'base_evidence_version': 0,
                       'user_message': '叶尖有橙色小斑。', 'attachment_ids': [photo_id]}
            accepted = client.post(url + '/runs', json=initial)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            self.assertEqual(accepted.json()['status'], 'queued')
            run_url = url + '/runs/' + accepted.json()['run_id']
            diagnosis = client.get(run_url).json()
            self.assertEqual(diagnosis['status'], 'completed')
            self.assertEqual(diagnosis['result']['status'], 'pending')
            self.assertEqual(diagnosis['result']['next_action']['kind'], 'collect')
            self.assertEqual([event['stage'] for event in diagnosis['events']],
                             ['preparing_evidence', 'assessing', 'completed'])
            self.assertEqual(client.post(url + '/runs', json=initial).json()['run_id'], diagnosis['run_id'])
            self.assertEqual(model.call_count, 1)
            self.assertEqual(client.post(url + '/runs', json={**initial, 'user_message': '改写'}).status_code, 409)

        with TestClient(create_app(self.root, assess=model)) as client:
            reopened = client.get(url).json()
            self.assertEqual(reopened['case']['sample_id'], 'A1')
            self.assertEqual(reopened['evidence_version'], 1)
            self.assertEqual(reopened['attachments'], [attachment])
            self.assertEqual(reopened['runs'], [diagnosis])
            self.assertEqual(model.call_count, 1)
            followup = {'submission_id': 'reply', 'base_evidence_version': 1,
                        'user_message': '同一片叶上的橙斑隆起。',
                        'field_observation': {'pustules': 'present'}}
            accepted = client.post(url + '/runs', json=followup)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            run = client.get(url + '/runs/' + accepted.json()['run_id']).json()
            self.assertEqual(run['status'], 'completed', run)
            result = run['result']
            self.assertEqual(result['case'], reopened['case'])
            self.assertEqual(result['evidence_version'], 2)
            self.assertEqual(result['candidates'][0]['disease_id'], 'wheat_rust')
            self.assertEqual(result['observations'][0]['assessment_inputs'][0]['attachment_id'], photo_id)
            self.assertEqual(model.call_args.args[0]['上轮追问'], diagnosis['result']['followup_question'])
            self.assertEqual(model.call_args.args[0]['本轮现场']['pustules'], 'present')
            self.assertEqual(len(client.get(url).json()['runs']), 2)
            self.assertEqual(model.call_count, 2)
            self.assertEqual(client.post(url + '/runs', json={**initial, 'submission_id': 'stale'}).status_code, 409)

    def test_photo_supplement_rejects_unconfirmed_and_repeated_evidence_before_running(self):
        model = Mock(return_value=assess_answer(pending=True))
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            photo = self.upload(client, url)
            body = {'submission_id': 'first', 'base_evidence_version': 0,
                    'attachment_ids': [photo['attachment_id']]}
            self.assertEqual(client.post(url + '/runs', json=body).status_code, 202)
            supplement = {**body, 'submission_id': 'supplement', 'base_evidence_version': 1}
            for relation in (None, 'different_leaf', 'unsure', 'same_leaf'):
                with self.subTest(relation=relation):
                    self.assertEqual(client.post(url + '/runs', json={**supplement, 'photo_relation': relation}).status_code, 422)
            self.assertEqual(client.get(url).json()['evidence_version'], 1)
            model.assert_called_once()
            actual_observation = {**supplement, 'photo_relation': 'same_leaf', 'user_message': '同一片叶背面看不清。'}
            self.assertEqual(client.post(url + '/runs', json=actual_observation).status_code, 202)
            self.assertEqual(client.get(url).json()['runs'][-1]['result']['next_action']['kind'], 'expert')

    def test_unrelated_model_evidence_is_not_reused_and_expert_state_does_not_repeat_questions(self):
        first, tokens = assess_answer(pending=True)
        mismatch = {**first, 'next': 'compare', 'evidence_relation': 'unrelated',
                    'focus': {'photo': 1, 'box': [100, 100, 800, 800], 'feature': '检查橙斑'}}
        model = Mock(side_effect=[(first, tokens), (mismatch, tokens), (first, tokens), (first, tokens)])
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            first_photo = self.upload(client, url)
            other_bytes = BytesIO()
            Image.new('RGB', (430, 390), 'brown').save(other_bytes, format='PNG')
            other_photo = self.upload(client, url, data=other_bytes.getvalue())
            inputs = [
                {'attachment_ids': [first_photo['attachment_id']]},
                {'attachment_ids': [other_photo['attachment_id']], 'photo_relation': 'same_leaf'},
                {'user_message': '回到原来那片叶，背面看不清。'},
                {'user_message': '重新检查同一片叶，证据仍不足。'},
            ]
            for base, fields in enumerate(inputs):
                response = client.post(url + '/runs', json={
                    'submission_id': f'turn-{base}', 'base_evidence_version': base, **fields,
                })
                self.assertEqual(response.status_code, 202, response.text)
            runs = client.get(url).json()['runs']
            self.assertEqual(runs[1]['result']['stop_reason'], 'unrelated_evidence')
            self.assertEqual(runs[1]['result']['observations'], [])
            self.assertEqual([item['stage'] for item in runs[1]['events']],
                             ['preparing_evidence', 'assessing', 'evidence_rejected', 'completed'])
            self.assertEqual(model.call_args_list[2].args[1][0][1].ref.attachment_id, first_photo['attachment_id'])
            self.assertEqual(model.call_args_list[2].args[0]['上轮追问'], first['question'])
            for final in runs[2:]:
                self.assertEqual(final['result']['next_action']['kind'], 'expert')
                self.assertIsNone(final['result']['followup_question'])
            self.assertEqual(model.call_count, 4)

    def test_persists_queue_and_measures_actual_jpeg_request_bytes(self):
        captured = []

        def reply(request):
            captured.append(request.content)
            answer, _ = assess_answer()
            if len(captured) == 2:
                care_input = json.loads(json.loads(request.content)['messages'][1]['content'])
                self.assertEqual(care_input['区域'], '河南省')
                self.assertIn('hn_winter_cold', care_input['可选动作'])
                self.assertNotIn(b'image_url', request.content)
                answer = {'action_id': 'hn_winter_cold'}
            return Response(200, json={
                'id': 'model-probe', 'model': 'deepseek-flash', 'created': 0, 'object': 'chat.completion',
                'choices': [{'index': 0, 'finish_reason': 'stop',
                             'message': {'role': 'assistant', 'content': json.dumps(answer, ensure_ascii=False)}}],
            })

        def http_client(**options):
            return DefaultAsyncHttpxClient(transport=MockTransport(reply), **options)

        with patch.dict(os.environ, {'CROP_WEB_IMAGE_FORMAT': 'jpeg'}), \
                patch('crop_agent.diagnosis_service._read_key', return_value='test-only'), \
                patch('openai.DefaultAsyncHttpxClient', side_effect=http_client):
            with TestClient(create_app(self.root)) as client:
                case = client.post('/cases', json={'crop_id': '冬小麦', 'region_id': '河南省'}).json()
                url = '/cases/' + case['case_id']
                photo = self.upload(client, url)
                accepted = client.post(url + '/runs', json={
                    'submission_id': 'timing', 'base_evidence_version': 0,
                    'user_message': '【田间采录】\n生育期：越冬期',
                    'attachment_ids': [photo['attachment_id']],
                })
                self.assertEqual(accepted.status_code, 202, accepted.text)
                run = client.get(url + '/runs/' + accepted.json()['run_id']).json()
                self.assertEqual(run['status'], 'completed', run)
                self.assertGreaterEqual(run['timing']['queue_ms'], 0)
                attempt, = run['timing']['attempts']
                self.assertEqual((attempt['image_format'], attempt['image_count']), ('jpeg', 1))
                self.assertEqual(attempt['request_bytes'], len(captured[0]))
                self.assertIn(b'data:image/jpeg;base64,', captured[0])
                self.assertGreaterEqual(attempt['roundtrip_ms'], 0)
                self.assertEqual(len(captured), 2)
                self.assertEqual(run['result']['care_review']['selected'], 'hn_winter_cold')
                self.assertIn('苗情变化', run['result']['next_action']['instruction'])
                self.assertIn('河南', run['result']['care_review']['source']['name'])
        with TestClient(create_app(self.root)) as client:
            self.assertEqual(client.get(url).json()['runs'][0]['timing'], run['timing'])

    def test_initial_model_deadline_cancels_local_wait_and_keeps_retryable_evidence(self):
        async def slow_response(**_kwargs):
            await sleep(3)

        with patch('crop_agent.web_api.ANALYSIS_BUDGET_SECONDS', 0.2), \
                patch('crop_agent.diagnosis_service._read_key', return_value='test-only'), \
                patch('openai.AsyncOpenAI') as openai:
            complete = openai.return_value.__aenter__.return_value.chat.completions.create
            complete.side_effect = slow_response
            with TestClient(create_app(self.root)) as client:
                url = self.case_url(client)
                response = client.post(url + '/runs', json={
                    'submission_id': 'deadline', 'base_evidence_version': 0, 'user_message': '检查叶片。',
                })
                self.assertEqual(response.status_code, 202, response.text)
                run = client.get(url).json()['runs'][0]
                self.assertEqual(run['status'], 'failed')
                self.assertEqual(run['error']['code'], 'assessment_timeout')
                self.assertEqual(run['input']['user_message'], '检查叶片。')
                self.assertLess(run['events'][-1]['elapsed_ms'], 2000)
                complete.assert_awaited_once()

    def test_event_stream_replays_existing_events_and_respects_last_event_id(self):
        model = Mock(return_value=assess_answer())
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            response = client.post(url + '/runs', json={
                'submission_id': 'stream-test',
                'base_evidence_version': 0,
                'user_message': '请看现场记录。',
            })
            self.assertEqual(response.status_code, 202, response.text)
            run_id = response.json()['run_id']
            event_url = url + '/runs/' + run_id + '/events'

            stream = client.get(event_url)
            self.assertEqual(stream.status_code, 200, stream.text)
            self.assertIn('text/event-stream', stream.headers['content-type'])
            self.assertIn('id: 1\n', stream.text)
            self.assertIn('id: 2\n', stream.text)
            self.assertIn('id: 3\n', stream.text)
            self.assertIn('event: finished\n', stream.text)

            resumed = client.get(event_url, headers={'Last-Event-ID': '2'})
            self.assertNotIn('id: 1\n', resumed.text)
            self.assertNotIn('id: 2\n', resumed.text)
            self.assertIn('id: 3\n', resumed.text)
            self.assertIn('event: finished\n', resumed.text)
            finished = client.get(event_url, headers={'Last-Event-ID': '3'})
            self.assertNotIn('id: 3\n', finished.text)
            self.assertIn('event: finished\n', finished.text)
            self.assertEqual(client.get(
                self.case_url(client) + '/runs/' + run_id + '/events',
            ).status_code, 404)
            model.assert_called_once()

    def test_swagger_photo_example_submits_without_field_counts_or_weather(self):
        model = Mock(return_value=assess_answer())
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            photo = self.upload(client, url)
            operation = client.get('/openapi.json').json()['paths']['/cases/{case_id}/runs']['post']
            media_type = operation['requestBody']['content']['application/json']
            example = media_type['examples']['photo_only']['value']
            body = {**example, 'attachment_ids': [photo['attachment_id']]}
            self.assertNotIn('field_observation', body)
            self.assertNotIn('weather', body)

            invalid = {**body, 'field_observation': {'inspected_plants': 0, 'affected_plants': 0}}
            rejected = client.post(url + '/runs', json=invalid)
            self.assertEqual(rejected.status_code, 422)
            self.assertEqual(rejected.json()['detail'][0]['loc'], ['body', 'field_observation'])
            self.assertEqual(client.get(url).json()['evidence_version'], 0)
            model.assert_not_called()

            accepted = client.post(url + '/runs', json=body)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            run = client.get(url + '/runs/' + accepted.json()['run_id']).json()
            self.assertEqual(run['status'], 'completed')
            model.assert_called_once()

    def test_default_upload_keeps_a_photo_larger_than_old_limit(self):
        with BytesIO() as buffer:
            Image.new('RGB', (2304, 1700), 'green').save(buffer, format='PNG', compress_level=0)
            photo = buffer.getvalue()
        self.assertGreater(len(photo), 10 * BYTES_PER_MIB)
        with patch.dict(os.environ):
            os.environ.pop('CROP_WEB_MAX_UPLOAD_MIB', None)
            with TestClient(create_app(self.root)) as client:
                url = self.case_url(client)
                attachment = self.upload(client, url, data=photo)
                self.assertEqual(attachment['size_bytes'], len(photo))
                downloaded = client.get(url + '/attachments/' + attachment['attachment_id'])
                self.assertEqual(downloaded.content, photo)

    def test_configured_limit_returns_actual_and_allowed_sizes(self):
        photo = b'x' * (BYTES_PER_MIB + 1)
        with patch.dict(os.environ, {'CROP_WEB_MAX_UPLOAD_MIB': '1'}):
            with TestClient(create_app(self.root)) as client:
                url = self.case_url(client)
                result = client.post(url + '/attachments', files={'file': ('leaf.png', photo, 'image/png')})
                self.assertEqual(result.status_code, 413)
                detail = result.json()['detail']
                self.assertEqual(detail['code'], 'photo_too_large')
                self.assertEqual(detail['max_bytes'], BYTES_PER_MIB)
                self.assertEqual(detail['actual_bytes'], len(photo))
                self.assertEqual(client.get(url).json()['attachments'], [])

    def test_storage_enforces_limit_without_multipart_size_and_removes_temporary_file(self):
        store = WebCaseStore(self.root, upload_limit_mib=1)
        case_id = store.create_case({
            'crop_id': 'wheat', 'plot_id': None, 'region_id': None, 'sample_id': None,
        })['case_id']
        with self.assertRaises(PhotoTooLarge) as error:
            store.upload(case_id, 'leaf.png', BytesIO(b'x' * (BYTES_PER_MIB + 1)))
        self.assertIsNone(error.exception.actual_bytes)
        self.assertEqual(store.open_case(case_id)['attachments'], [])
        self.assertEqual(list((store.photos / case_id).iterdir()), [])

    def test_invalid_upload_and_foreign_attachment_are_rejected(self):
        model = Mock()
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            other = self.case_url(client)
            attachment = self.upload(client, other)
            response = client.post(url + '/attachments', files={'file': ('leaf.png', b'not an image', 'image/png')})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(client.get(url).json()['attachments'], [])
            self.assertEqual(client.get(url + '/attachments/' + attachment['attachment_id']).status_code, 404)
            response = client.post(url + '/runs', json={
                'submission_id': 'first', 'base_evidence_version': 0,
                'attachment_ids': [attachment['attachment_id']],
            })
            self.assertEqual(response.status_code, 404)
            self.assertEqual(client.get(url).json()['evidence_version'], 0)
            model.assert_not_called()

    def test_failed_run_retries_same_evidence_without_reupload(self):
        model = Mock(side_effect=[VisionAnalysisError('请求超时'), assess_answer()])
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            photo_id = self.upload(client, url)['attachment_id']
            accepted = client.post(url + '/runs', json={
                'submission_id': 'first', 'base_evidence_version': 0, 'attachment_ids': [photo_id],
            }).json()
            run_url = url + '/runs/' + accepted['run_id']
            failed = client.get(run_url).json()
            self.assertEqual(failed['status'], 'failed')
            self.assertEqual(failed['error']['code'], 'vision_unavailable')
            self.assertEqual(failed['events'][-1]['stage'], 'failed')
            retry = client.post(run_url + '/retry').json()
            self.assertNotEqual(retry['run_id'], failed['run_id'])
            self.assertEqual(retry['retry_of'], failed['run_id'])
            self.assertEqual(retry['evidence_version'], failed['evidence_version'])
            retried = client.get(url + '/runs/' + retry['run_id']).json()
            self.assertEqual(retried['input'], failed['input'])
            result = retried['result']
            self.assertEqual(result['observations'][0]['assessment_inputs'][0]['attachment_id'], photo_id)
            self.assertEqual(client.post(run_url + '/retry').json()['run_id'], retry['run_id'])
            self.assertEqual(model.call_count, 2)

    def test_failed_snapshot_cannot_be_retried_after_new_evidence(self):
        model = Mock(side_effect=[VisionAnalysisError('临时断开'), assess_answer()])
        with TestClient(create_app(self.root, assess=model)) as client:
            url = self.case_url(client)
            failed = client.post(url + '/runs', json={
                'submission_id': 'failed', 'base_evidence_version': 0, 'user_message': '最初观察',
            }).json()
            newest = client.post(url + '/runs', json={
                'submission_id': 'new-evidence', 'base_evidence_version': 1, 'user_message': '补充的新观察',
            })
            self.assertEqual(newest.status_code, 202)
            self.assertEqual(client.post(url + '/runs/' + failed['run_id'] + '/retry').status_code, 409)
            self.assertEqual(model.call_count, 2)
            self.assertEqual(len(client.get(url).json()['runs']), 2)

    def test_concurrent_submissions_create_only_one_run(self):
        entered, release = Event(), Event()

        def assess(*_args, **_kwargs):
            entered.set()
            if not release.wait(8):
                raise VisionAnalysisError('测试等待超时')
            return assess_answer()

        model = Mock(side_effect=assess)
        with TestClient(create_app(self.root, assess=model)) as client, ThreadPoolExecutor(max_workers=1) as pool:
            url = self.case_url(client) + '/runs'
            body = {'submission_id': 'first', 'base_evidence_version': 0, 'user_message': '巡查叶片'}
            first = pool.submit(client.post, url, json=body)
            try:
                self.assertTrue(entered.wait(5))
                duplicate = client.post(url, json=body)
                self.assertEqual(duplicate.status_code, 202)
                self.assertEqual(duplicate.json()['status'], 'running')
                competing = client.post(url, json={**body, 'submission_id': 'different'})
                self.assertEqual(competing.status_code, 409)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5).json()['run_id'], duplicate.json()['run_id'])
            self.assertEqual(model.call_count, 1)

    def test_restart_marks_unfinished_run_failed_and_allows_retry(self):
        store = WebCaseStore(self.root)
        case_id = store.create_case({
            'crop_id': 'wheat', 'plot_id': None, 'region_id': None, 'sample_id': None,
        })['case_id']
        run, _ = store.enqueue(case_id, {
            'submission_id': 'first', 'base_evidence_version': 0, 'attachment_ids': [], 'user_message': '文字巡查',
        })
        self.assertTrue(store.start(run['run_id']))
        model = Mock(return_value=assess_answer())
        with TestClient(create_app(self.root, assess=model)) as client:
            run_url = f"/cases/{case_id}/runs/{run['run_id']}"
            failed = client.get(run_url).json()
            self.assertEqual(failed['status'], 'failed')
            self.assertEqual(failed['error']['code'], 'interrupted')
            self.assertEqual(failed['events'][0]['sequence'], 1)
            model.assert_not_called()
            self.assertEqual(client.post(run_url + '/retry').status_code, 202)
            model.assert_called_once()
