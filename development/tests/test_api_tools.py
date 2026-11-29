"""Exercise Chat Completions over localhost using a fixture credential."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue
import threading
import unittest

from remote_api import APICancelled, APIClient, APIError, MAX_TOOL_ARGUMENT_BYTES


KEY = 'fixture-key-for-localhost'
MESSAGE = {'role': 'user', 'content': 'Read the sample document.'}
TOOL = {'type': 'function', 'function': {'name': 'read_file', 'parameters': {
    'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path'],
}}}
CALL = {'id': 'call_sample', 'type': 'function', 'function': {
    'name': 'read_file', 'arguments': '{"path":"sample.txt"}',
}}


def reply(finish, content=None, **fields):
    return {'choices': [{'finish_reason': finish,
                         'message': {'role': 'assistant', 'content': content, **fields}}]}


def event(delta, finish=None):
    data = {'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
    return f'data: {json.dumps(data)}\r\n\r\n'.encode('utf-8')


DONE = b'data: [DONE]\r\n\r\n'


class ToolAPITests(unittest.TestCase):
    def setUp(self):
        self.requests, self.responses = Queue(), Queue()
        self.release = threading.Event()
        requests, responses, release = self.requests, self.responses, self.release

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                requests.put((self.path, self.headers.get('Authorization'), json.loads(body)))
                response = responses.get(timeout=3)
                if response is None:
                    release.wait(3)
                    return
                if isinstance(response, tuple):
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                    self.end_headers()
                    try:
                        for chunk in response:
                            if chunk is None:
                                release.wait(3)
                            else:
                                self.wfile.write(chunk)
                                self.wfile.flush()
                    except OSError:
                        pass
                    return
                raw = json.dumps(response).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.01,), daemon=True)
        self.thread.start()
        self.client = APIClient(f'http://127.0.0.1:{self.server.server_port}/v1', 'fixture', KEY)

    def tearDown(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)

    def test_round_trip_tools_and_final_text(self):
        self.responses.put(reply('tool_calls', tool_calls=[CALL], reasoning_content='fixture reasoning'))
        assistant = self.client.complete_tools([MESSAGE], [TOOL])
        self.assertEqual(assistant, {'role': 'assistant', 'content': None, 'tool_calls': [CALL],
                                     'reasoning_content': 'fixture reasoning'})
        path, authorization, payload = self.requests.get_nowait()
        self.assertEqual(path, '/v1/chat/completions')
        self.assertEqual(authorization, f'Bearer {KEY}')
        self.assertEqual(payload['messages'], [MESSAGE])
        self.assertEqual(payload['tools'], [TOOL])
        self.assertIs(payload['stream'], False)
        result = {'role': 'tool', 'tool_call_id': 'call_sample', 'content': 'Fixture document contents.'}
        history = [MESSAGE, assistant, result]
        self.responses.put(reply('stop', 'This is the fixture document.'))
        final = self.client.complete_tools(history, [TOOL])
        self.assertEqual(final, {'role': 'assistant', 'content': 'This is the fixture document.', 'tool_calls': []})
        self.assertEqual(self.requests.get_nowait()[2]['messages'], history)

    def test_project_usage_accepts_final_stream_counter_without_double_counting(self):
        from task_usage import RequestUsage, combine_request_usage, usage_lines

        usage = {'choices': [], 'usage': {'prompt_tokens': 20, 'completion_tokens': 3,
                 'prompt_tokens_details': {'cached_tokens': 9}, 'cost': 0.0012, 'currency': 'USD'}}
        chunk = f'data: {json.dumps(usage)}\r\n\r\n'.encode()
        self.responses.put((event({'content': 'Answer.'}, 'stop'), chunk, DONE))
        self.client.complete_tools([MESSAGE], [], on_reasoning=lambda _text: None)
        meter = RequestUsage('api')
        meter.add(self.client.last_usage)
        self.responses.put(reply('stop', 'Second response without usage.'))
        self.client.complete_tools([MESSAGE], [])
        self.assertEqual(self.client.last_usage, {})
        meter.add(self.client.last_usage)
        result = meter.export()
        self.assertEqual(result['tokens'], {'prompt_tokens': 20, 'completion_tokens': 3, 'total_tokens': 23,
                                           'cached_tokens': 9})
        self.assertEqual(result['reported'], 1)
        self.assertEqual(result['costs'], {'USD': '0.0012'})
        self.assertIn('部分请求', usage_lines(None, result)[-1])
        combined, = combine_request_usage([result, result])
        self.assertEqual(combined['requests'], 4)
        self.assertEqual(combined['tokens']['cached_tokens'], 18)
        self.assertEqual(combined['costs'], {'USD': '0.0024'})

    def test_rejects_truncated_filtered_and_invalid_calls(self):
        malformed = {**CALL, 'function': {**CALL['function'], 'arguments': '["' + KEY + '"]'}}
        oversized = {**CALL, 'function': {**CALL['function'], 'arguments': '{"path":"' + 'x' * MAX_TOOL_ARGUMENT_BYTES + '"}'}}
        responses = [reply('length', tool_calls=[CALL]), reply('content_filter', tool_calls=[CALL]),
                     reply('tool_calls', tool_calls=[CALL, CALL]), reply('tool_calls', tool_calls=[malformed]),
                     reply('tool_calls', tool_calls=[oversized]), reply('stop', 'text', tool_calls=[CALL])]
        for index, response in enumerate(responses):
            with self.subTest(index=index):
                self.responses.put(response)
                with self.assertRaises(APIError) as error:
                    self.client.complete_tools([MESSAGE], [TOOL])
                self.assertNotIn(KEY, str(error.exception))
                self.requests.get_nowait()

    def test_rejects_unmatched_history_and_invalid_definition_before_sending(self):
        assistant = {'role': 'assistant', 'content': None, 'tool_calls': [CALL]}
        wrong_result = {'role': 'tool', 'tool_call_id': 'wrong', 'content': 'result'}
        with self.assertRaisesRegex(APIError, '未配对'):
            self.client.complete_tools([MESSAGE, assistant], [TOOL])
        with self.assertRaisesRegex(APIError, '未配对'):
            self.client.complete_tools([MESSAGE, assistant, wrong_result], [TOOL])
        with self.assertRaisesRegex(APIError, '清单'):
            self.client.complete_tools([MESSAGE], [TOOL, TOOL])
        self.assertTrue(self.requests.empty())

    def test_context_rejection_does_not_send_or_trim(self):
        assistant = {'role': 'assistant', 'content': None, 'tool_calls': [CALL]}
        result = {'role': 'tool', 'tool_call_id': 'call_sample', 'content': '文' * 2048}
        with self.assertRaisesRegex(APIError, '超过估算容量'):
            self.client.complete_tools([MESSAGE, assistant, result], [TOOL], context=4096)
        self.assertTrue(self.requests.empty())

    def test_cancel_inflight_request(self):
        self.responses.put(None)
        cancellation = threading.Event()
        result = Queue()

        def run():
            try:
                result.put(self.client.complete_tools([MESSAGE], [TOOL], cancellation))
            except APIError as error:
                result.put(error)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        self.requests.get(timeout=3)
        cancellation.set()
        self.assertIsInstance(result.get(timeout=2), APICancelled)
        worker.join(timeout=1)

    def test_streams_reasoning_before_fragmented_tool_call_completes(self):
        self.responses.put((
            event({'role': 'assistant', 'reasoning_content': 'fixture '}),
            None,
            event({'reasoning': 'reasoning', 'tool_calls': [{
                'index': 0, 'id': CALL['id'], 'type': 'function',
                'function': {'name': 'read_', 'arguments': '{"path":'},
            }]}),
            event({'tool_calls': [{
                'index': 0, 'function': {'name': 'file', 'arguments': '"sample.txt"}'},
            }]}),
            event({}, 'tool_calls'), DONE,
        ))
        thoughts, results = Queue(), Queue()

        def run():
            try:
                results.put(self.client.complete_tools([MESSAGE], [TOOL], on_reasoning=thoughts.put))
            except APIError as error:
                results.put(error)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        try:
            self.assertIs(self.requests.get(timeout=2)[2]['stream'], True)
            self.assertEqual(thoughts.get(timeout=2), 'fixture ')
            self.assertTrue(results.empty())
        finally:
            self.release.set()
        self.assertEqual(thoughts.get(timeout=2), 'reasoning')
        assistant = results.get(timeout=2)
        worker.join(timeout=1)
        self.assertEqual(assistant, {'role': 'assistant', 'content': None, 'tool_calls': [CALL],
                                     'reasoning_content': 'fixture reasoning'})
        history = [MESSAGE, assistant, {'role': 'tool', 'tool_call_id': CALL['id'], 'content': 'Read.'}]
        self.responses.put(reply('stop', 'Done.'))
        self.assertEqual(self.client.complete_tools(history, [TOOL], on_reasoning=thoughts.put)['content'],
                         'Done.')
        self.assertEqual(self.requests.get_nowait()[2]['messages'], history)
        self.assertTrue(thoughts.empty())

    def test_tool_json_fallback_separates_reasoning_and_does_not_resend(self):
        self.responses.put(reply('stop', '<think>fixture</think>Final.', reasoning_content='fixture'))
        thoughts = []
        result = self.client.complete_tools([MESSAGE], [TOOL], on_reasoning=thoughts.append)
        self.assertEqual(thoughts, ['fixture'])
        self.assertEqual(result, {'role': 'assistant', 'content': 'Final.', 'tool_calls': [],
                                  'reasoning_content': 'fixture'})
        self.assertIs(self.requests.get_nowait()[2]['stream'], True)
        self.assertTrue(self.requests.empty())

    def test_text_stream_separates_split_think_tags_and_deduplicates_mirror(self):
        self.responses.put((
            event({'content': '<thi'}),
            event({'content': 'nk>first part</thi'}),
            event({'reasoning_content': 'first'}),
            event({'reasoning_content': ' part continued', 'content': 'nk>The answer.'}),
            event({}, 'stop'), DONE,
        ))
        tokens, thoughts = [], []
        answer = self.client.generate('Question.', on_token=tokens.append, on_reasoning=thoughts.append)
        self.assertEqual(''.join(tokens), answer)
        self.assertEqual(answer, 'The answer.')
        self.assertEqual(''.join(thoughts), 'first part continued')
        self.assertEqual(self.client.last_reasoning, 'first part continued')

    def test_streaming_tools_require_a_completed_valid_response(self):
        complete_delta = {'tool_calls': [dict(CALL, index=0)]}
        bad_chunks = (
            (event(complete_delta), event({}, 'tool_calls')),
            (event(complete_delta), event({}, 'stop'), DONE),
            (event({'tool_calls': [dict(CALL, index=16)]}), event({}, 'tool_calls'), DONE),
        )
        for chunks in bad_chunks:
            with self.subTest(chunks=chunks):
                self.responses.put(chunks)
                with self.assertRaises(APIError):
                    self.client.complete_tools([MESSAGE], [TOOL], on_reasoning=lambda _text: None)
                self.requests.get_nowait()

    def test_cancel_from_reasoning_callback_prevents_tool_result(self):
        self.responses.put((
            event({'reasoning_content': 'first'}),
            event({'reasoning_content': 'discard'}),
            event({'tool_calls': [dict(CALL, index=0)]}, 'tool_calls'), DONE,
        ))
        cancelled, thoughts = threading.Event(), []

        def receive(text):
            thoughts.append(text)
            cancelled.set()

        with self.assertRaises(APICancelled):
            self.client.complete_tools([MESSAGE], [TOOL], cancel_event=cancelled, on_reasoning=receive)
        self.assertEqual(thoughts, ['first'])
        self.assertFalse(self.client._request_lock.locked())

    def test_existing_text_generation(self):
        self.responses.put(reply('stop', 'Fixture answer.'))
        self.assertEqual(self.client.generate('A text prompt.'), 'Fixture answer.')
        payload = self.requests.get_nowait()[2]
        self.assertIs(payload['stream'], True)
        self.assertNotIn('tools', payload)


if __name__ == '__main__':
    unittest.main()
