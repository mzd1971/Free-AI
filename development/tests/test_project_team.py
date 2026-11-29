"""Exercise two independent readers through real loopback model requests."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from types import SimpleNamespace
import unittest

from local_project_model import LocalProjectModel
from project_team import run_review_team, team_context, team_lines
from remote_api import APIClient


class ProjectTeamTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(scratch.cleanup)
        source = Path(scratch.name)
        self.workspace, self.runs = source / 'workspace', source / 'reviews'
        self.workspace.mkdir()
        self.samples = {'impl.py': 'VALUE = 41', 'test_impl.py': 'assert VALUE == 41'}
        for name, content in self.samples.items():
            (self.workspace / name).write_text(content, encoding='utf-8')
        self.requests, self.release, self.barrier = Queue(), Event(), Barrier(2, timeout=5)
        self.cancelled, self.block_requests = Event(), Event()
        self.events = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                packet = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                tools = {tool['function']['name'] for tool in packet['tools']}
                messages = packet['messages']
                user = next(row['content'] for row in messages if row['role'] == 'user')
                target = 'test_impl.py' if '查找测试文件' in user else 'impl.py'
                fixture.requests.put((target, tools, messages[-1]['role']))
                if fixture.block_requests.is_set():
                    fixture.release.wait(5)
                    return
                if messages[-1]['role'] == 'user':
                    fixture.barrier.wait()
                    finish_reason = 'tool_calls'
                    assistant = {'role': 'assistant', 'content': None, 'tool_calls': [
                        {'id': 'read-' + target, 'type': 'function', 'function': {
                            'name': 'read_file', 'arguments': json.dumps({'path': target})}},
                    ]}
                else:
                    finish_reason = 'stop'
                    assistant = {'role': 'assistant', 'content': json.loads(messages[-1]['content'])['content']}
                body = json.dumps({'choices': [{'finish_reason': finish_reason, 'message': assistant}],
                                   'usage': {'prompt_tokens': 28, 'completion_tokens': 5}}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        listener = Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        listener.start()
        self.addCleanup(listener.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.release.set)
        self.model = APIClient(f'http://127.0.0.1:{self.server.server_port}/v1', 'test-model', 'loopback-key')

    def run_team(self):
        return run_review_team(self.workspace, self.model, '查清示例项目', runs_root=self.runs,
                               cancel_event=self.cancelled, on_event=self.events.append, context=16384,
                               agent_id='freeai')

    def test_independent_reviews_read_real_files_concurrently_and_return_receipts(self):
        reviews = self.run_team()
        self.assertEqual([item['status'] for item in reviews], ['completed', 'completed'])
        self.assertEqual([item['evidence'] for item in reviews], [['impl.py'], ['test_impl.py']])
        for review, sample in zip(reviews, self.samples.values()):
            self.assertEqual(review['answer'], sample)
            self.assertEqual(review['model'], 'test-model')
            self.assertEqual(review['model_usage']['requests'], 2)
            self.assertEqual(review['model_usage']['tokens']['total_tokens'], 66)
        for _ in range(4):
            _, tools, _ = self.requests.get_nowait()
            self.assertEqual(tools, {'read_file', 'search_text', 'list_files', 'update_plan'})
        self.assertEqual([path.name for path in sorted(self.workspace.iterdir())], sorted(self.samples))
        self.assertIn('未执行测试', team_context(reviews))
        self.assertIn('服务方费用 未返回', team_lines(reviews))

    def test_one_stop_cancels_both_inflight_reviews(self):
        self.block_requests.set()
        collected = Queue()
        worker = Thread(target=lambda: collected.put(self.run_team()), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.cancelled.set)
        for _ in range(2):
            self.requests.get(timeout=5)
        self.cancelled.set()
        reviews = collected.get(timeout=3)
        self.assertEqual([item['status'] for item in reviews], ['stopped', 'stopped'])
        self.assertEqual(team_context(reviews), '')
        self.assertEqual([event['review']['status'] for event in self.events].count('stopped'), 2)

    def test_local_samples_split_roles_and_hide_check_claims(self):
        prompts = []

        def generate(prompt, **_options):
            prompts.append(prompt)
            if 'assert VALUE' in prompt:
                return '测试已经通过。'
            return 'impl.py 的常量为 41。'

        self.model = LocalProjectModel(runtime=SimpleNamespace(generate=generate, last_usage={'total_tokens': 28}))
        reviews = self.run_team()
        self.assertEqual([item['status'] for item in reviews], ['completed', 'unfinished'])
        self.assertEqual([item['evidence'] for item in reviews], [['impl.py'], ['test_impl.py']])
        self.assertIn('VALUE = 41', prompts[0])
        self.assertNotIn('assert VALUE', prompts[0])
        self.assertIn('assert VALUE', prompts[1])
        self.assertIn('没有执行测试', reviews[1]['answer'])
        context = team_context(reviews)
        self.assertIn('test_impl.py', context)
        self.assertNotIn('测试已经通过', context)
