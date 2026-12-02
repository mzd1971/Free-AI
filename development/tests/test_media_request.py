"""Pure tests for the conservative media composer grammar."""

import unittest

from media_request import MediaRequest, parse_media_request


class MediaRequestTests(unittest.TestCase):
    def test_explicit_slash_commands(self):
        cases = (
            ('/视频', MediaRequest('video', '')),
            ('/图片：', MediaRequest('image', '')),
            (' /ViDeO : A rolling apple ', MediaRequest('video', 'A rolling apple')),
            ('/IMAGE\n白墙上的剪影\n画面保留引号“日落”', MediaRequest('image', '白墙上的剪影\n画面保留引号“日落”')),
            ('/图片: 写着“计划”的海报', MediaRequest('image', '写着“计划”的海报')),
            ('/video: 说明片头怎么生成视频？', MediaRequest('video', '说明片头怎么生成视频？')),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_media_request(text), expected)

    def test_precise_chinese_requests(self):
        cases = (
            ('生成一段苹果滚动的视频', MediaRequest('video', '苹果滚动')),
            ('生成一个苹果滚动视频', MediaRequest('video', '苹果滚动')),
            (' 帮我画一张小猫的图。 ', MediaRequest('image', '小猫')),
            ('制作视频：苹果滚动', MediaRequest('video', '苹果滚动')),
            ('麻烦帮我制作一段苹果滚到窗边的短视频吧！', MediaRequest('video', '苹果滚到窗边')),
            ('请绘制插画：夜晚的猫', MediaRequest('image', '夜晚的猫')),
            ('给我生成一幅下雨的街景图片', MediaRequest('image', '下雨的街景')),
            ('生成一个过年时烟花亮起的视频', MediaRequest('video', '过年时烟花亮起')),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_media_request(text), expected)

    def test_extracts_leading_video_duration_without_enforcing_panel_limits(self):
        cases = (
            ('生成一段5秒的苹果滚动视频', MediaRequest('video', '苹果滚动', 5)),
            ('生成一段五秒的苹果滚动视频', MediaRequest('video', '苹果滚动', 5)),
            ('/视频 3秒 苹果滚动', MediaRequest('video', '苹果滚动', 3)),
            ('/视频 两秒 苹果滚动', MediaRequest('video', '苹果滚动', 2)),
            ('/视频 十秒 苹果滚动', MediaRequest('video', '苹果滚动', 10)),
            ('制作视频: １２ 秒钟，落日', MediaRequest('video', '落日', 12)),
            ('/video: 12345秒', MediaRequest('video', '', 12345)),
            ('/视频 0秒 苹果滚动', MediaRequest('video', '苹果滚动', 0)),
            ('/视频：5秒后天亮', MediaRequest('video', '5秒后天亮')),
            ('/图片 5秒倒计时画面', MediaRequest('image', '5秒倒计时画面')),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_media_request(text), expected)

    def test_does_not_capture_other_chat(self):
        cases = (
            None, '', '图片', '生成视频', '我想了解怎么生成视频', '请问怎么生成视频？',
            '生成视频：这台电脑可以吗', '能帮我画一张图吗？', '生成一张小猫图片？',
            '介绍一下图片生成', '制作一段苹果短视频的脚本', '制作一份苹果滚动的拍摄方案',
            '生成一份图片提示词模板', '生成苹果滚动的视频教程', '制作一个拍视频的教程视频',
            '生成一个拍摄计划示例视频', '生成图像：提示词模板', '生成一张小猫的图，解释怎么做',
            '生成视频还是图片', '生成视频和图片', '生成什么图片', '生成了一个苹果滚动视频',
            '画家正在画一张小猫图', '做饭的时候我看了一个视频',
            '绘制一段苹果滑动的视频', '生成这个视频', '这句话“帮我画一张小猫的图”是例子',
            '> 生成一段苹果滚动的视频', '“制作视频：苹果滚动”', '`/video`',
            '```text\n/视频 苹果滚动\n```', '生成 `print("ok")` 的图片', 'print("/video 苹果滚动")',
            '/videography', '/视频生成', '/image/example.png',
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertIsNone(parse_media_request(text))
