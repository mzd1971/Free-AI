"""Run the installed llama.cpp quantizer while preserving the source model."""
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

FORMATS = ('Q4_K_M', 'Q5_K_M', 'Q8_0')


def quantize_model(tool, source, fmt, output_root, cancel):
    source = Path(source).expanduser().resolve()
    if fmt not in FORMATS:
        raise ValueError('请选择支持的量化精度。')
    if not source.is_file() or source.suffix.lower() != '.gguf':
        raise ValueError('请选择一个本地 GGUF 基础模型文件。')
    with source.open('rb') as handle:
        if handle.read(4) != b'GGUF':
            raise ValueError('文件头无效，请选择完整的 GGUF 模型文件。')
    if not Path(tool).is_file():
        raise FileNotFoundError('未找到 llama.cpp 量化工具，请先准备量化组件。')
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    final = output_root / f'{source.stem[:90]}-{fmt}-{uuid4().hex[:12]}.gguf'
    with tempfile.TemporaryDirectory(prefix='.quantize-', dir=output_root) as temporary:
        part = Path(temporary) / 'output.gguf'
        if cancel.is_set():
            raise InterruptedError('已取消量化。')
        with tempfile.TemporaryFile() as log:
            args = [str(tool), str(source), str(part), fmt]
            with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                while process.poll() is None:
                    if cancel.wait(.15):
                        process.kill()
                        process.wait()
                        raise InterruptedError('已取消量化，未完成的输出已清理。')
                if process.returncode:
                    log.seek(max(0, log.tell() - 1800))
                    detail = log.read().decode('utf-8', errors='replace').strip()
                    raise ValueError('量化失败。请使用未量化的 F16、BF16 或 F32 GGUF 基础模型。\n' + detail)
        if cancel.is_set():
            raise InterruptedError('已取消量化。')
        with part.open('rb') as handle:
            if handle.read(4) != b'GGUF' or part.stat().st_size < 24:
                raise ValueError('量化工具没有生成完整的 GGUF 文件。')
        os.rename(part, final)
    return final, source.stat().st_size, final.stat().st_size
