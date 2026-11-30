"""Reproduce a valid old answer being echoed after the constraints change."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from answer_review import AnswerReview, log_path, method_path, notes_directory, requested
from project_agent import ProjectAgent
import qwen_chat


OLD = '阅读角固定使用插座供电的台灯，每天晚上六点开灯，阅读结束后拔掉插头，并检查桌面是否收拾干净。'
ECHO = '如果阅读角最近停电，可以每天晚上六点开灯，阅读结束后拔掉插头并检查桌面是否整洁。'
OTHER = '每人预算上限为六十元。'
NEW = '停电时改用可充电台灯，保持原来的阅读时间。先核对满电续航和六十元预算，再选型号。'
QUESTION = '阅读角现在经常停电，还能怎么照明？请给可以实施的做法。'
MEMORY = f'历史资料\n- [用户 · 项目] 阅读角方案：{OLD}\n- [用户 · 项目] 预算：{OTHER}'
HISTORY = [{'role': 'user', 'content': '原来的阅读角灯怎么用？'}, {'role': 'assistant', 'content': OLD}]
CUSTOM = '先列出停电时能做的检查。'


class MemoryFixture:
    def before_call(self, *_args, **_kwargs):
        return {'memory_ids': ['light', 'budget'], 'context': MEMORY, 'has_topic_match': True}

    def mark_used(self, _ids):
        pass


class AnswerReviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.method = method_path(self.root, 'freeai')
        self.method.write_text('# 思考\n' + CUSTOM, encoding='utf-8')
        self.review = AnswerReview(self.root, 'freeai', 'a' * 32)

    def test_chat_displays_only_the_revision_and_preserves_other_memory(self):
        class Backend:
            supports_background_context = True

            def generate(self, question, history, **options):
                calls.append((question, history, options['background_context']))
                answer = ECHO if len(calls) == 1 else NEW
                if options['on_token'] is not None:
                    options['on_token'](answer)
                return answer

        calls, rendered = [], []
        with patch.object(qwen_chat, '_runtime', Backend()):
            result = qwen_chat.chat(QUESTION, HISTORY, use_memory=False, personal_memory=MemoryFixture(),
                read_personal_memory=True, answer_review=self.review, return_details=True, on_token=rendered.append)
        self.assertEqual(result['answer'], NEW)
        self.assertEqual(rendered, [NEW])
        self.assertEqual([call[0] for call in calls], [QUESTION, QUESTION])
        self.assertIn(OLD, calls[0][2])
        self.assertEqual(calls[1][1], [])
        self.assertNotIn(OLD, calls[1][2])
        self.assertIn(OTHER, calls[1][2])
        self.assertIn(CUSTOM, calls[1][2])
        self.assertIn('跳过 1 段', (self.method.parent / '思考过程.md').read_text(encoding='utf-8'))
        self.assertNotIn(QUESTION, log_path(self.root, 'freeai').read_text(encoding='utf-8'))
        self.assertEqual(self.method.read_text(encoding='utf-8'), '# 思考\n' + CUSTOM)

    def test_explicit_quote_keeps_old_answer_and_new_chat_can_detect_an_echo(self):
        def unexpected(*_args):
            self.fail('原话请求不能触发重答')

        self.assertEqual(self.review.revise('请引用上次的原话。', HISTORY, OLD, MEMORY, unexpected), OLD)
        self.assertEqual(self.review.revise('上次我们怎么修的？检查来源是什么？', [], OLD, MEMORY, unexpected), OLD)
        self.assertEqual(self.review.revise('How did we fix the reading lamp and what verified it?',
                                           [], OLD, MEMORY, unexpected), OLD)
        self.assertFalse((self.method.parent / '思考过程.md').exists())
        self.assertEqual(self.review.revise(QUESTION, [], ECHO, MEMORY, lambda *_args: NEW), NEW)
        self.assertTrue(self.review.observe('上次怎么照明？这次停电时改用什么？', MEMORY))
        self.assertFalse(requested('请引用台词「重新回答」。'))
        self.assertTrue(requested('刚才重复了。请重新分析。'))

    def test_changed_question_retries_even_with_memory_off(self):
        calls, streamed = [], []

        class Backend:
            supports_background_context = True

            def generate(self, question, history, **options):
                answer = OLD if history else NEW
                calls.append((question, history))
                if options.get('on_token'):
                    options['on_token'](answer)
                return answer

        with patch.object(qwen_chat, '_runtime', Backend()):
            result = qwen_chat.chat(QUESTION, HISTORY, use_memory=False, answer_review=self.review,
                                    return_details=True, on_token=streamed.append)

        self.assertEqual(result['answer'], NEW)
        self.assertEqual(calls, [(QUESTION, HISTORY), (QUESTION, [])])
        self.assertEqual(streamed, [OLD])
        self.assertIn('已按当前问题复盘', result['answer_review'])

    def test_acknowledgement_and_stop_leave_model_idle(self):
        with patch.object(qwen_chat, 'runtime', side_effect=AssertionError('简短收尾不需要调用模型')):
            for message, expected in (('别说了。', '好，我先停在这里。'), ('嗯知道了', '好。')):
                with self.subTest(message=message):
                    self.assertEqual(qwen_chat.chat(message, HISTORY, use_memory=False, answer_review=self.review), expected)

    def test_failed_retry_does_not_keep_an_unrelated_history_echo(self):
        result = self.review.revise(QUESTION, HISTORY, OLD, '', lambda *_args: OLD + '。')
        self.assertNotIn(OLD, result)
        self.assertIn('刚才的回答重复', self.review.notice)

    def test_cloud_uses_builtin_methods_and_unchanged_answer_remains_usable(self):
        cloud = AnswerReview(self.root, 'b' * 32, 'c' * 32, read_method=False, force=True)

        def generate(guidance, _memory):
            self.assertNotIn(CUSTOM, guidance)
            return OLD + '。'

        self.assertEqual(cloud.revise(QUESTION, HISTORY, OLD, MEMORY, generate), OLD)
        directory = notes_directory(self.root, 'b' * 32)
        self.assertFalse((directory / '思考.md').exists())
        self.assertIn('保留首次答复', (directory / '思考过程.md').read_text(encoding='utf-8'))

    def test_assistant_revises_a_text_reply_with_no_second_tool_work(self):
        calls = []

        class Model:
            def complete_tools(self, messages, tools, **_options):
                calls.append((messages, tools))
                return {'role': 'assistant', 'content': OLD if len(calls) == 1 else NEW}

        workspace = self.root / 'workspace'
        workspace.mkdir()
        runner = ProjectAgent(workspace, Model(), runs_root=self.root / 'runs', approve_command=None,
                              capability_mode='assistant', personal_memory=MemoryFixture(), write_memory=False,
                              answer_review=self.review)
        result = runner.run(QUESTION, HISTORY)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['answer'], NEW)
        self.assertEqual(calls[1][1], [])
        self.assertNotIn(OLD, calls[1][0][0]['content'])
        self.assertIn(CUSTOM, calls[1][0][0]['content'])
        self.assertIn('已按当前问题复盘', result['answer_review'])
