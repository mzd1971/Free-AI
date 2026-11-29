"""Use the installed llama.cpp service for project tool conversations."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from remote_api import APICancelled, APIClient, APIError


class _LocalToolClient(APIClient):
    def __init__(self, url, model, token, *, max_output_tokens, reasoning_style):
        super().__init__(url, model, token, max_output_tokens=max_output_tokens)
        self._reasoning_style = reasoning_style

    def _prefilled_thinking(self, messages):
        # The DeepSeek R1 template puts <think> in the generation prompt,
        # except when resuming after tool output.
        return self._reasoning_style == 'deepseek' and messages[-1]['role'] != 'tool'

    def _request(self, endpoint, state, data=None):
        if data is not None and endpoint == '/chat/completions':
            data = dict(data, temperature=.1, parallel_tool_calls=False)
            if data.get('stream'):
                data['stream_options'] = {'include_usage': True}
            if self._reasoning_style == 'deepseek':
                data['reasoning_format'] = 'deepseek'
        return super()._request(endpoint, state, data)


def _loopback_api_url(value):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == 'http' and ipaddress.ip_address(parsed.hostname).is_loopback
                and parsed.port and parsed.username is None and parsed.password is None
                and parsed.path in ('', '/') and not parsed.query and not parsed.fragment):
            return f'http://{parsed.netloc}/v1'
    except (TypeError, ValueError):
        pass
    raise APIError('本地模型返回了无效的本机服务地址。')


class LocalProjectModel:
    """Project-model adapter. An explicitly supplied runtime remains caller-owned."""

    supports_reasoning_callback = True
    model_usage_source = 'local'

    def __init__(self, runtime=None, model_id='text-default', max_output_tokens=2048):
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError('请选择本地项目模型。')
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 32768:
            raise ValueError('回答长度上限必须是 1 到 32768 的整数。')
        self._runtime = runtime
        self.model_id = model_id
        self.max_output_tokens = max_output_tokens
        self.last_usage = {}

    def complete_tools(self, messages, tools, cancel_event=None, context=16384, on_reasoning=None):
        self.last_usage = {}
        from local_runtime import MissingCapability, RuntimeCancelled
        from compute_guard import ComputeBusy

        cancelled_message = '已停止本地项目模型的本次生成。'
        if cancel_event is not None and cancel_event.is_set():
            raise APICancelled(cancelled_message)
        runtime = self._runtime
        if runtime is None:
            from qwen_chat import runtime as shared_runtime

            try:
                runtime = shared_runtime()
            except Exception:
                raise APIError('无法初始化本地运行组件，请检查能力中心和本机配置。') from None
        if not runtime._request_lock.acquire(blocking=False):
            raise APIError('另一个本地任务正在进行，请等它完成或先停止。')

        cancelled = False
        try:
            try:
                url = runtime.ensure_server(context, False, cancel_event, self.model_id)
            except (RuntimeCancelled, APICancelled):
                raise
            except ComputeBusy:
                raise APIError('本地模型正被另一个 Free AI 窗口或训练任务占用。'
                               '请等待任务结束，或在那个窗口的设置中释放模型后重试。') from None
            except MissingCapability as error:
                if error.package_id in ('engine-cpu', 'engine-cuda'):
                    message = '本地运行组件缺失或不完整，请在能力中心安装或修复。'
                else:
                    message = '所选本地模型缺失或不完整，请在能力中心下载或修复。'
                raise APIError(message) from None
            except ValueError:
                raise APIError('所选本地模型或上下文档位不可用。请检查模型库和上下文设置。') from None
            except Exception:
                raise APIError('无法启动本地模型。请检查能力中心、可用内存和本地运行记录。') from None
            try:
                model_spec = getattr(runtime, '_model_spec', None)
                reasoning_style = model_spec(self.model_id).get('reasoning_style') if model_spec else None
                client = _LocalToolClient(_loopback_api_url(url), runtime._alias(self.model_id),
                                          runtime._token, max_output_tokens=self.max_output_tokens,
                                          reasoning_style=reasoning_style)
            except (AttributeError, TypeError, ValueError):
                raise APIError('本地工具调用连接配置无效。') from None
            client.request_timeout = max(client.request_timeout, getattr(runtime, 'request_timeout', 300), 300)
            try:
                return client.complete_tools(messages, tools, cancel_event=cancel_event, context=context,
                                             on_reasoning=on_reasoning)
            finally:
                self.last_usage = client.last_usage
        except (RuntimeCancelled, APICancelled):
            cancelled = True
            raise APICancelled(cancelled_message) from None
        finally:
            try:
                if self._runtime is None and (cancelled or cancel_event is not None and cancel_event.is_set()):
                    try:
                        runtime.shutdown()
                    except Exception:
                        pass
            finally:
                runtime._request_lock.release()
