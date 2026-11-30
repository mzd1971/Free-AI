"""Exercise current-conversation detail aggregation without opening Tk or storage."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from session_detail_records import collect_details


class SessionDetailTests(unittest.TestCase):
    def card(self, turn, *, identity='chat', workspace=None, **details):
        return SimpleNamespace(assistant_index=turn, identity=identity,
                               workspace=workspace or os.path.abspath('fixture-project'), result=details)

    @staticmethod
    def file(path, time='2026-12-01T00:00:00+00:00', **fields):
        return dict({'path': path, 'name': os.path.basename(path), 'recorded_at': time,
                     'size': 10, 'origin': 'file_tool', 'sha256': 'a' * 64,
                     'structure': 'unverified'}, **fields)

    def test_current_session_limits_all_sections_and_excludes_unlinked_exports(self):
        card = self.card(1, deliverables=[self.file('report.md')],
                         native_delegations=[{'name': 'reader', 'status': 'started'}],
                         web_sources=[{'url': 'https://example.org', 'kind': 'search'}])
        foreign = self.card(9, identity='other', deliverables=[self.file('foreign.md')],
                            team_reviews=[{'title': '另一对话', 'status': 'running'}],
                            web_sources=[{'url': 'https://example.net', 'kind': 'page'}])
        office = self.file(os.path.abspath('summary.docx'), origin='office', session_id='chat', assistant_index=1)
        details = collect_details([card, foreign], [office, dict(office, session_id=None),
                                                   dict(office, session_id='other')], 'chat')
        self.assertEqual(list(details), ['deliverables', 'subagents', 'sources'])
        self.assertEqual({row['title'] for row in details['deliverables']}, {'report.md', 'summary.docx'})
        self.assertEqual([row['title'] for row in details['subagents']], ['reader'])
        self.assertEqual([row['url'] for row in details['sources']], ['https://example.org/'])
        self.assertEqual(collect_details([card], [office], None), dict.fromkeys(details, []))

    def test_latest_file_version_and_checks_are_retained_without_losing_distinct_paths(self):
        workspace = os.path.abspath('first-workspace')
        other_workspace = os.path.abspath('second-workspace')
        first = self.file('notes.md')
        latest = self.file('notes.md', '2026-12-01T03:00:00+00:00', sha256='b' * 64)
        different = self.file('notes.md', '2026-12-01T01:00:00+00:00')
        check = {'status': 'passed', 'returncode': 0}
        cards = [self.card(1, workspace=workspace, deliverables=[first]),
                 self.card(3, workspace=other_workspace, deliverables=[different]),
                 self.card(5, workspace=workspace, deliverables=[latest], fixed_check=check)]
        export = self.file(os.path.abspath('report.docx'), '2026-12-01T02:00:00+00:00',
                           origin='office', session_id='chat', assistant_index=1)
        rows = collect_details(cards, [export], 'chat')['deliverables']
        self.assertEqual([(row['title'], row['turn']) for row in rows],
                         [('notes.md', 5), ('report.docx', 1), ('notes.md', 3)])
        self.assertEqual(rows[0]['receipt'], dict(latest, workspace=workspace, session_id='chat',
                                                  assistant_index=5, project_result=check))
        self.assertIsNone(rows[1]['receipt']['workspace'])
        self.assertEqual(rows[2]['receipt']['workspace'], other_workspace)
        self.assertNotIn('assistant_index', latest)

    def test_only_the_active_task_can_report_live_review_status(self):
        older = self.card(1, team_reviews=[{'title': '定位代码', 'status': 'running'},
                                         {'title': '追踪测试', 'status': 'completed'}])
        active = self.card(3, team_reviews=[{'title': '定位代码', 'status': 'running', 'model': 'test-model'},
                                          {'title': '检查文档', 'status': 'queued'}],
                           native_delegations=[{'name': 'source-review', 'status': 'started'}])
        rows = collect_details([older, active], [], 'chat', active=active)['subagents']
        self.assertEqual([row['turn'] for row in rows], [3, 3, 3, 1, 1])
        self.assertIn('进行中', rows[0]['description'])
        self.assertIn('test-model', rows[0]['description'])
        self.assertIn('等待', rows[1]['description'])
        self.assertEqual(rows[2]['description'], 'DeepSeek Harness · 已启动')
        self.assertIn('结果尚未记录', rows[3]['description'])
        self.assertIn('已返回建议', rows[4]['description'])
        restored = collect_details([older, active], [], 'chat')['subagents']
        self.assertIn('结果尚未记录', restored[0]['description'])
        self.assertIn('结果尚未记录', restored[1]['description'])

    def test_sources_prefer_read_pages_and_validate_public_url_syntax_without_dns(self):
        invalid = ('file:///C:/example.html', 'https://127.0.0.1/', 'https://guest@example.org/',
                   'https://example.org:9999/', 'https://example.org/some path')
        old = self.card(1, web_sources=[{'url': 'https://example.org/doc', 'kind': 'page',
                                       'title': '已经读过的正文', 'provider': '直接读取网页'}])
        new = self.card(3, web_sources=[{'url': 'https://news.example.org', 'kind': 'search',
                                       'provider': 'Bing RSS'},
                                      {'url': 'https://EXAMPLE.ORG/doc#section', 'kind': 'search'},
                                      *({'url': url, 'kind': 'page'} for url in invalid)])
        with patch('agent_web.socket.getaddrinfo') as resolve:
            rows = collect_details([old, new], [], 'chat')['sources']
        resolve.assert_not_called()
        self.assertEqual([(row['url'], row['kind'], row['turn']) for row in rows],
                         [('https://example.org/doc', 'page', 1), ('https://news.example.org/', 'search', 3)])
        self.assertEqual(rows[0]['title'], '已经读过的正文')
        self.assertIn('已读取网页', rows[0]['description'])
        self.assertEqual(rows[1]['title'], 'news.example.org')
        self.assertEqual(rows[1]['description'], '搜索结果 · news.example.org · Bing RSS')

    def test_projection_keeps_the_complete_list_and_bounds_display_text(self):
        cards = [self.card(index, web_sources=[{'url': f'https://example.org/{index}',
                                                'title': ' ' + '示例标题' * 200,
                                                'provider': '示例提供方' * 100,
                                                'kind': 'page'}]) for index in range(20)]
        rows = collect_details(cards, [], 'chat')['sources']
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[0]['turn'], 19)
        self.assertLessEqual(len(rows[0]['title'].encode('utf-8')), 180)
        self.assertLess(len(rows[0]['description']), 160)


if __name__ == '__main__':
    unittest.main()
