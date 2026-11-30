"""Free AI's local simulated light experiment."""
import tkinter as tk
from tkinter import ttk

from light_experiment import DAY_MINUTES, MAX_READING, SAMPLE_INTERVAL, LightDay
from ui_kit import COLORS as C, FlatButton, display_scale, label, ui_font
from ui_motion import dismiss_dialog, show_dialog
from ui_popover import _absolute_geometry, _monitor_work_area


class LightExperimentDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg=C['surface'])
        self.withdraw()
        self.title('光照实验')
        self.transient(app.root)
        self.protocol('WM_DELETE_WINDOW', self.dismiss)
        self.bind('<Escape>', self.dismiss)
        self.day = LightDay(app.ai_id)
        self.records = app.sessions.path.parent / 'experiments' / 'light'
        self.clock = tk.StringVar(self, '模拟时间 00:00')
        self.observation_summary = tk.StringVar(self)
        self.notice = tk.StringVar(self)
        scale = display_scale(self)

        def px(value):
            return round(value * scale)

        body = tk.Frame(self, bg=C['surface'])
        body.pack(fill='both', expand=True, padx=px(20), pady=px(16))
        label(body, '光照实验', size=16, bold=True).pack(anchor='w')
        profile = app.sessions.ai_profile(app.ai_id)
        label(body, f"{profile['name']} · 模拟一天 · 本地假设检验", color=C['muted']).pack(anchor='w', pady=(px(4), px(9)))
        label(body, textvariable=self.clock, bold=True).pack(anchor='w')
        label(body, textvariable=self.observation_summary, color=C['muted'], size=10).pack(anchor='w')
        self.chart = tk.Canvas(body, height=px(75), bg=C['bg'], highlightthickness=0)
        self.chart.pack(fill='x', pady=(px(4), 0))
        self.chart.bind('<Configure>', lambda _: self.draw_observations())
        self.refresh_observations()

        footer = tk.Frame(body, bg=C['surface'])
        footer.pack(side='bottom', fill='x', pady=(px(8), 0))
        status = label(footer, textvariable=self.notice, color=C['muted'], anchor='w', justify='left',
                       wraplength=px(500), size=10)
        status.pack(fill='x')
        status.bind('<Configure>', lambda event: status.configure(wraplength=max(1, event.width)))
        self.next_button = FlatButton(footer, '下一时刻', self.advance, variant='secondary', height=34)
        self.next_button.pack(side='left', padx=(0, px(8)), pady=(px(5), 0))
        self.run_button = FlatButton(footer, '运行一整天', self.run_all, variant='primary', height=34)
        self.run_button.pack(side='left', pady=(px(5), 0))
        FlatButton(footer, '关闭', self.dismiss, variant='ghost', height=34).pack(side='right', pady=(px(5), 0))

        timeline = tk.Frame(body, bg=C['surface'])
        timeline.pack(fill='both', expand=True, pady=(px(8), 0))
        self.log = tk.Text(timeline, width=1, height=1, wrap='word', bd=0, padx=px(12), pady=px(10),
                           bg=C['input'], fg=C['text'], font=ui_font(self, 11), spacing3=px(5))
        scroll = ttk.Scrollbar(timeline, orient='vertical', command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.log.pack(fill='both', expand=True)
        self.append('00:00  开始收集未标注的传感器读数。\n\n')

        left, top, right, bottom = _monitor_work_area(app.root)
        width, height = min(px(620), right - left), min(px(530), bottom - top)
        x = min(max(left, app.root.winfo_rootx() + (app.root.winfo_width() - width) // 2), right - width)
        y = min(max(top, app.root.winfo_rooty() + (app.root.winfo_height() - height) // 2), bottom - height)
        self.geometry(_absolute_geometry(width, height, x, y))
        self.minsize(min(px(420), width), min(px(280), height))
        show_dialog(self)
        self.grab_set()
        self.next_button.focus_set()

    def dismiss(self, event=None):
        return dismiss_dialog(self, self.destroy)

    def append(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', text)
        self.log.configure(state='disabled')
        self.log.see('end')

    def refresh_observations(self):
        latest = self.day.observations[-1]
        hour, minute = divmod(latest['minute'], 60)
        state = '已激活' if latest['active'] else '未激活'
        self.observation_summary.set(
            f"原始读数 {len(self.day.observations)}/{DAY_MINUTES // SAMPLE_INTERVAL}"
            f" · {hour:02}:{minute:02}  {latest['raw']}  {state}"
        )
        self.draw_observations()

    def draw_observations(self):
        chart = self.chart
        chart.delete('all')
        margin = round(8 * display_scale(self))
        width = max(1, chart.winfo_width() - 2 * margin)
        height = max(1, chart.winfo_height() - 2 * margin)
        chart.create_line(margin, height + margin, width + margin, height + margin, fill=C['line'])
        points = [(margin + width * sample['minute'] / DAY_MINUTES,
                   margin + height * (1 - sample['raw'] / MAX_READING))
                  for sample in self.day.observations]
        if len(points) == 1:
            x, y = points[0]
            chart.create_oval(x - 2, y - 2, x + 2, y + 2, fill=C['accent'], outline='', tags='observations')
        else:
            chart.create_line(*points, fill=C['accent'], width=2, tags='observations')

    def advance(self):
        event = self.day.advance()
        if event is None:
            return
        time = f"{event['hour']:02}:00"
        self.clock.set(f'模拟时间 {time}')
        self.refresh_observations()
        title = {'sensor': '传感器输入', 'explanation': '收到解释', 'review': '日终复核'}[event['kind']]
        lines = [f'{time}  {title}']
        if event['input']:
            lines.append(event['input'])
        lines.extend(f"{turn['role']}  {turn['text']}" for turn in event['dialogue'])
        self.append('\n'.join(lines) + '\n\n')
        if self.day.finished:
            self.next_button.configure(state='disabled')
            self.run_button.configure(state='disabled')
            self.save()

    def run_all(self):
        while not self.day.finished:
            self.advance()

    def challenge(self):
        revision = self.day.challenge()
        if revision is None:
            return
        lines = ['日后验证']
        lines.extend(f"{turn['role']}  {turn['text']}" for turn in revision['dialogue'])
        self.append('\n'.join(lines) + '\n\n')
        self.save()

    def save(self):
        try:
            record = self.day.save(self.records)
        except OSError:
            self.notice.set('无法保存记录，请检查数据目录后重试。')
            self.run_button.configure(text='重试保存', command=self.save, state='normal')
        else:
            self.notice.set(f'已保存实验记录  {record}')
            if self.day.probe_plan is not None and self.day.revision is None:
                self.run_button.configure(text='运行反例测试', command=self.challenge, state='normal')
            else:
                self.run_button.configure(text='实验完成', state='disabled')
