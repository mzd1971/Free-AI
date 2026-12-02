"""在本机实际微调 Qwen3-0.6B；默认只训练 LoRA，独立记录验证与留出测试。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer, GenerationConfig

from paths import ROOT, RUNS_ROOT, DATA_ROOT, base_model_path
from compute_guard import ComputeLease
from training_desktop import TRAINING_METHODS
from training_evaluation import ACCEPTANCE_FILE, _reject_constant, _unique_keys, evaluate_comparison
from training_options import DEFAULT_OPTIONS, DEFAULT_SYSTEM_PROMPT, normalize_training_options

MODEL = "Qwen/Qwen3-0.6B"
SYSTEM = DEFAULT_SYSTEM_PROMPT  # Kept for the legacy chat module.
DEFAULT_GENERATION_LIMIT = 192
CHECKPOINT_FILES = ("adapter/adapter_config.json", "adapter/adapter_model.safetensors")


class TrainingStopped(SystemExit):
    pass


def dump(path, obj):
    path = Path(path)
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                        prefix=path.name + ".", suffix=".tmp", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(obj, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def file_sha256(path, check_stop=None):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            if check_stop:
                check_stop()
            digest.update(chunk)
    return digest.hexdigest()


def verified_base(snapshot, check_stop=None):
    catalog = json.loads((ROOT / "capability_catalog.json").read_text(encoding="utf-8"))
    spec = next(item for item in catalog["packages"] if item["id"] == "legacy-training-model")
    required = {"config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json"}
    verified = {}
    for asset in spec["assets"]:
        name = asset["filename"]
        path = Path(snapshot) / name
        if name not in required and not path.exists():
            continue
        if not path.is_file() or path.stat().st_size != asset["size"] or file_sha256(path, check_stop) != asset["sha256"]:
            raise ValueError(f"基础模型文件 {name} 与能力中心固定的训练版本不一致。")
        verified[name] = asset["sha256"]
    if not required.issubset(verified):
        raise ValueError("缺少可验证的基础模型文件。")
    return spec["version"], verified


def read_rows(name, data_dir=None):
    return [json.loads(line) for line in ((Path(data_dir) if data_dir else DATA_ROOT) / name).read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def _messages(system_prompt, prompt):
    messages = [{"role": "system", "content": system_prompt}] if system_prompt else []
    return messages + [{"role": "user", "content": prompt}]


def encode_row(tokenizer, row, limit=512, *, system_prompt=SYSTEM):
    prefix = tokenizer.apply_chat_template(_messages(system_prompt, row["prompt"]),
        tokenize=False, add_generation_prompt=True, enable_thinking=False)
    prefix_ids = tokenizer.encode(prefix, add_special_tokens=False)
    # 使用与推理相同的非思考前缀。只对回答及结束符计算损失。
    answer_ids = tokenizer.encode(row["response"] + "<|im_end|>", add_special_tokens=False)
    ids = prefix_ids + answer_ids
    if len(ids) > limit:
        raise ValueError(f"样本 {row['id']} 有 {len(ids)} tokens，超过 {limit}；拒绝静默截断。")
    return {"input_ids": torch.tensor([ids], dtype=torch.long),
            "labels": torch.tensor([[-100] * len(prefix_ids) + answer_ids], dtype=torch.long),
            "attention_mask": torch.ones(1, len(ids), dtype=torch.long)}


@torch.inference_mode()
def validation_loss(model, batches, check_stop=None):
    model.eval()
    numerator = denominator = 0
    for item in batches:
        if check_stop:
            check_stop()
        inputs = {key: value.to("cuda") for key, value in item.items()}
        count = int((inputs["labels"][:, 1:] != -100).sum())
        loss = model(**inputs).loss.item()
        numerator += loss * count
        denominator += count
    return numerator / denominator


def _enforcer_schema(schema):
    # LM Format Enforcer treats omitted properties as an open dictionary.
    if schema['type'] == 'object' and ('properties' in schema or schema.get('additionalProperties') is False):
        return {**schema, 'properties': {key: _enforcer_schema(value) for key, value in schema.get('properties', {}).items()}}
    if schema['type'] == 'array':
        return {**schema, 'items': _enforcer_schema(schema['items'])}
    return schema


class StructuredGeneration:
    def __init__(self, schema):
        schema = normalize_training_options({'response_schema': schema})['response_schema']
        try:
            from jsonschema import Draft202012Validator, SchemaError
            from lmformatenforcer import JsonSchemaParser
            from lmformatenforcer.integrations.transformers import (
                build_token_enforcer_tokenizer_data, build_transformers_prefix_allowed_tokens_fn,
            )
        except ImportError as error:
            raise RuntimeError('缺少结构化输出工具，请回训练工作台点击“准备训练工具”。') from error
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as error:
            raise ValueError(f'无法使用这个 JSON Schema：{error.message}') from None
        self.schema = _enforcer_schema(schema)
        self.validator = Draft202012Validator(schema)
        self.parser = JsonSchemaParser
        self.build_data = build_token_enforcer_tokenizer_data
        self.build_constraint = build_transformers_prefix_allowed_tokens_fn
        self.tokenizer_data = None

    def constraint(self, tokenizer):
        if self.tokenizer_data is None:
            self.tokenizer_data = self.build_data(tokenizer)
        return self.build_constraint(self.tokenizer_data, self.parser(self.schema))

    def valid(self, text):
        def finite_float(value):
            number = float(value)
            return number if math.isfinite(number) else _reject_constant(value)

        try:
            value = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_reject_constant,
                               parse_float=finite_float)
            return self.validator.is_valid(value)
        except (ValueError, RecursionError):
            return False


@torch.inference_mode()
def answer(model, tokenizer, prompt, max_tokens=DEFAULT_GENERATION_LIMIT, *, options=None, structure=None,
           check_stop=None):
    options = DEFAULT_OPTIONS if options is None else options
    max_tokens = options['max_new_tokens'] or max_tokens
    if structure is None and options['response_schema'] is not None:
        structure = StructuredGeneration(options['response_schema'])
    model.eval()
    model.config.use_cache = True
    inputs = tokenizer.apply_chat_template(_messages(options['system_prompt'], prompt), tokenize=True,
        add_generation_prompt=True, enable_thinking=False, return_tensors="pt").to("cuda")
    torch.manual_seed(42)
    torch.cuda.manual_seed_all(42)
    # Compare both checkpoints with the same seed, decoding rules and output budget.
    settings = {'do_sample': options['temperature'] > 0, 'max_new_tokens': max_tokens,
                'pad_token_id': tokenizer.pad_token_id, 'eos_token_id': tokenizer.eos_token_id}
    if settings['do_sample']:
        settings.update(temperature=options['temperature'], top_k=options['top_k'],
                        top_p=1.0 if options['top_p'] is None else options['top_p'], min_p=options['min_p'])
    if options['repetition_penalty'] is not None:
        settings['repetition_penalty'] = options['repetition_penalty']
    constraints = {'prefix_allowed_tokens_fn': structure.constraint(tokenizer)} if structure else {}
    if check_stop is not None:
        from transformers import StoppingCriteriaList

        def stop_between_tokens(input_ids, scores, **kwargs):
            check_stop()
            return False

        constraints['stopping_criteria'] = StoppingCriteriaList([stop_between_tokens])
    output = model.generate(input_ids=inputs, attention_mask=torch.ones_like(inputs),
                            generation_config=GenerationConfig(**settings), use_model_defaults=False, **constraints)
    new_ids = output[0, inputs.shape[1]:]
    ended = len(new_ids) > 0 and int(new_ids[-1].item()) == tokenizer.eos_token_id
    result = {"text": tokenizer.decode(new_ids, skip_special_tokens=True).strip(),
              "new_tokens": len(new_ids), "hit_token_limit": len(new_ids) >= max_tokens and not ended}
    if structure:
        result['structured_output_valid'] = structure.valid(result['text'])
    return result


def _recall_training_context(target):
    recalled = []
    try:
        from agent_memory import AgentMemoryStore
        from training_memory import MANIFEST_FILE, recall_training_memory
        store = AgentMemoryStore()
        recalled = recall_training_memory(target, store)
        dump(target / MANIFEST_FILE, {'outcome': 'running', 'recalled': recalled})
        if recalled:
            store.mark_used([item['id'] for item in recalled])
            text = f'已将 {len(recalled)} 条相关训练经验加入本次运行记录。'
            print(json.dumps({'event': 'log', 'text': text}, ensure_ascii=False), flush=True)
    except Exception:
        print(json.dumps({'event': 'memory_warning', 'message': '无法读取或引用以前的训练记忆。'},
                         ensure_ascii=False), flush=True)
    return recalled


def _remember_training_outcome(target, outcome, recalled):
    try:
        from training_memory import MANIFEST_FILE, record_training_memory
        dump(target / MANIFEST_FILE, {'outcome': outcome, 'recalled': recalled})
        if record_training_memory(target, outcome) is not None:
            print(json.dumps({'event': 'log', 'text': '已保存本次训练运行的长期记忆。'},
                             ensure_ascii=False), flush=True)
    except Exception:
        print(json.dumps({'event': 'memory_warning', 'message': '无法保存本次运行的长期记忆。'},
                         ensure_ascii=False), flush=True)


def run(epochs=3, data_dir=None, initial_adapter=None, output_prefix="qwen-lora", learning_rate=0.0001,
        stop_file=None, *, advanced_options=None, method='lora'):
    if not 1 <= epochs <= 10 or not math.isfinite(learning_rate) or not 0 < learning_rate <= 0.01:
        raise ValueError("轮数必须为1–10，学习率必须大于0且不超过0.01。")
    options = normalize_training_options({} if advanced_options is None else advanced_options)
    structure = StructuredGeneration(options['response_schema']) if options['response_schema'] is not None else None
    if not torch.cuda.is_available():
        raise RuntimeError("本次正式微调需要 CUDA GPU。")
    if method not in TRAINING_METHODS:
        raise ValueError('未知训练方式。')
    torch.set_num_threads(4)
    torch.manual_seed(42)
    random.seed(42)
    start = time.monotonic()
    target = RUNS_ROOT / (output_prefix + "-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    target.mkdir(parents=True, exist_ok=False)

    def check_stop():
        if stop_file and Path(stop_file).exists():
            print(json.dumps({"event": "cancelled", "run": str(target)}, ensure_ascii=False), flush=True)
            raise TrainingStopped(2)

    track_memory = output_prefix != 'desktop-smoke'
    recalled = []
    try:
        check_stop()
        if track_memory:
            recalled = _recall_training_context(target)
        summary = _run_training(target, epochs, data_dir, initial_adapter, learning_rate, start, check_stop,
                                options, structure, method=method)
    except (TrainingStopped, KeyboardInterrupt):
        if track_memory:
            _remember_training_outcome(target, 'cancelled', recalled)
        raise
    except Exception:
        if track_memory:
            _remember_training_outcome(target, 'failed', recalled)
        raise

    if track_memory:
        _remember_training_outcome(target, 'completed', recalled)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if track_memory and summary['acceptance_status'] == 'passed':
        try:
            from epistemology import record_training
            print(json.dumps({'event': 'training_experience', **record_training(summary)}, ensure_ascii=False), flush=True)
        except Exception as exc:
            # Saved weights remain valid even if the optional experience store is unavailable.
            print(json.dumps({'event': 'memory_warning', 'message': str(exc)}, ensure_ascii=False), flush=True)
    return target


def _load_training_base(snapshot, method):
    loading = dict(torch_dtype=torch.bfloat16, device_map={'': 'cuda'}, attn_implementation='sdpa',
                   local_files_only=True, use_safetensors=True)
    if method == 'lora':
        return AutoModelForCausalLM.from_pretrained(snapshot, **loading), None

    from importlib.metadata import PackageNotFoundError, version
    from peft import prepare_model_for_kbit_training
    from transformers import BitsAndBytesConfig

    if not torch.cuda.is_bf16_supported(including_emulation=False):
        raise RuntimeError('4-bit QLoRA 需要支持 BF16 的 NVIDIA CUDA 显卡。')
    try:
        bnb_version = version('bitsandbytes')
    except PackageNotFoundError as error:
        raise RuntimeError('请先在训练工作台安装 QLoRA 插件。') from error
    loading['quantization_config'] = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16)
    base = AutoModelForCausalLM.from_pretrained(snapshot, **loading)
    if not getattr(base, 'is_loaded_in_4bit', False):
        raise RuntimeError('基座未能以 4-bit 加载，已停止本次 QLoRA 训练。')
    base = prepare_model_for_kbit_training(base, use_gradient_checkpointing=False)
    return base, {'library': 'bitsandbytes', 'version': bnb_version, 'bits': 4, 'type': 'nf4',
                  'double_quant': True, 'compute_dtype': 'bfloat16'}


def _run_training(target, epochs, data_dir, initial_adapter, learning_rate, start, check_stop, options, structure,
                  *, method='lora'):
    files = ["sft_train.jsonl", "sft_validation.jsonl", "sft_test.jsonl", "sft_general_test.jsonl"]
    groups = [read_rows(name, data_dir) for name in files]
    if not groups[0] or not groups[1]:
        raise ValueError("训练集和验证集都需要至少一道题。")
    all_prompts = [row["prompt"].strip() for group in groups for row in group]
    if len(all_prompts) != len(set(all_prompts)):
        raise ValueError("数据存在重复问题，停止训练。")
    for name, group in zip(files, groups):
        (target / name).write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in group), encoding="utf-8")
    snapshot = str(base_model_path())
    revision, base_hashes = verified_base(snapshot, check_stop)
    tokenizer = AutoTokenizer.from_pretrained(snapshot, local_files_only=True, use_fast=True)
    system_prompt = options['system_prompt']
    train_batches = [encode_row(tokenizer, row, system_prompt=system_prompt) for row in groups[0]]
    val_batches = [encode_row(tokenizer, row, system_prompt=system_prompt) for row in groups[1]]
    torch.cuda.reset_peak_memory_stats()
    base, quantization = _load_training_base(snapshot, method)
    model = (PeftModel.from_pretrained(base, initial_adapter, is_trainable=True) if initial_adapter else
        get_peft_model(base, LoraConfig(r=8, lora_alpha=16, lora_dropout=0.05,
        target_modules=["q_proj", "v_proj"], bias="none", task_type="CAUSAL_LM")))
    trainable, total = model.get_nb_trainable_parameters()
    test_rows = [dict(row, group=label) for rows, label in [(groups[2], "domain"), (groups[3], "general")] for row in rows]
    config = {"base_model": MODEL, "revision": revision, "base_snapshot": snapshot,
        "base_model_sha256": base_hashes["model.safetensors"], "base_assets_sha256": base_hashes,
        "system_prompt": system_prompt, "system_prompt_tokens": len(tokenizer.encode(system_prompt, add_special_tokens=False)),
        "advanced_options": options, "epochs": epochs, "learning_rate": learning_rate,
        "initial_adapter": str(initial_adapter) if initial_adapter else None,
        "baseline": "initial_adapter" if initial_adapter else "base_model",
        "gradient_accumulation": 4, "max_sequence_length": 512, "seed": 42,
        "lora_r": 8, "lora_alpha": 16, "lora_targets": ["q_proj", "v_proj"],
        "trainable_parameters": trainable,
        "total_parameters": total,
        "data_counts": dict(zip(files, map(len, groups))),
        "data_hashes": {name: hashlib.sha256((target / name).read_bytes()).hexdigest() for name in files},
        "data_provenance": "User-selected local dataset; see saved data snapshots and source manifest.",
        "gpu": torch.cuda.get_device_name(0), "torch": str(torch.__version__),
        "method": method, "quantization": quantization,
        "precision": ("4-bit NF4 base, bfloat16 compute, float32 trainable adapter" if quantization else
                      "bfloat16 base, float32 trainable adapter"),
        "generation_max_tokens": options['max_new_tokens'] or DEFAULT_GENERATION_LIMIT}
    dump(target / "run_config.json", config)
    publication_inputs = {"run_config.json": file_sha256(target / "run_config.json")}
    public_config = {key: value for key, value in config.items() if key not in ('system_prompt', 'advanced_options')}
    print(json.dumps({"event": "loaded", "run": str(target), **public_config}, ensure_ascii=False), flush=True)
    metrics = []
    comparisons = []
    dump(target / "comparison.json", comparisons)
    with (nullcontext() if initial_adapter else model.disable_adapter()):
        baseline_val = validation_loss(model, val_batches, check_stop)
        for row in test_rows:
            check_stop()
            result = dict(row, before=answer(model, tokenizer, row["prompt"], options=options, structure=structure,
                                             check_stop=check_stop))
            comparisons.append(result)
            dump(target / "comparison.json", comparisons)
            print(json.dumps({"event": "baseline", "id": row["id"]}), flush=True)
    best_loss = float("inf")
    best_epoch = 0
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    model.config.use_cache = False
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=learning_rate)
    updates = 0
    training_start = time.monotonic()
    for epoch in range(1, epochs + 1):
        order = list(range(len(train_batches)))
        random.Random(42 + epoch).shuffle(order)
        model.train()
        total_loss = 0.0
        for offset in range(0, len(order), 4):
            check_stop()
            indices = order[offset:offset + 4]
            optimizer.zero_grad(set_to_none=True)
            for index in indices:
                batch = {key: value.to("cuda") for key, value in train_batches[index].items()}
                loss = model(**batch).loss
                if not torch.isfinite(loss):
                    raise RuntimeError("训练损失非有限值，停止保存。")
                total_loss += loss.item()
                (loss / len(indices)).backward()
            torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
            optimizer.step()
            updates += 1
            if updates % 4 == 0:
                print(json.dumps({"event": "train", "epoch": epoch, "update": updates,
                    "mean_loss": total_loss / (offset + len(indices)),
                    "allocated_gb": torch.cuda.memory_allocated() / 2**30}), flush=True)
        val = validation_loss(model, val_batches, check_stop)
        check_stop()
        metrics.append({"epoch": epoch, "updates": updates, "train_loss": total_loss / len(order),
                        "validation_loss": val if math.isfinite(val) else None})
        dump(target / "metrics.json", {"baseline_validation_loss": baseline_val if math.isfinite(baseline_val) else None,
                                       "epochs": metrics})
        if math.isfinite(val) and 0 <= val < best_loss:
            best_loss, best_epoch = val, epoch
            model.save_pretrained(target / "adapter")
            tokenizer.save_pretrained(target / "adapter")
        print(json.dumps({"event": "epoch_end", **metrics[-1], "validation_loss": val, "best_epoch": best_epoch}), flush=True)
    training_seconds = time.monotonic() - training_start
    model.gradient_checkpointing_disable()
    model.disable_input_require_grads()
    if best_epoch:
        # 只按验证损失选检查点；留出测试不用于选择或调参。
        publication_inputs.update({name: file_sha256(target / name, check_stop) for name in CHECKPOINT_FILES})
        model.load_adapter(target / "adapter", adapter_name="selected", is_trainable=False)
        model.set_adapter("selected")
        model.eval()
        for row in comparisons:
            check_stop()
            row["after"] = answer(model, tokenizer, row["prompt"], options=options, structure=structure,
                                  check_stop=check_stop)
            check_stop()
            dump(target / "comparison.json", comparisons)
            print(json.dumps({"event": "evaluation", "id": row["id"]}), flush=True)
    publication_inputs["comparison.json"] = file_sha256(target / "comparison.json", check_stop)
    acceptance = evaluate_comparison(comparisons, baseline_val_loss=baseline_val, best_val_loss=best_loss,
                                     expected_test_count=len(test_rows), checkpoint_available=best_epoch > 0)
    summary = {"run_dir": str(target), "baseline_validation_loss": acceptance["validation"]["baseline_loss"],
        "best_validation_loss": acceptance["validation"]["best_loss"], "best_epoch": best_epoch, "updates": updates,
        "method": method,
        "training_seconds": training_seconds, "total_seconds": time.monotonic() - start,
        "peak_allocated_gb": torch.cuda.max_memory_allocated() / 2**30,
        "peak_reserved_gb": torch.cuda.max_memory_reserved() / 2**30,
        "test_count": len(test_rows), "completed": True, "status": "completed",
        "acceptance_status": acceptance["status"], "acceptance_file": ACCEPTANCE_FILE,
        "publication_inputs": publication_inputs}
    check_stop()
    dump(target / ACCEPTANCE_FILE, acceptance)
    dump(target / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--initial-adapter", type=Path)
    parser.add_argument("--agent", action="store_true", help="输出独立的Agent适配器，保留普通聊天模型")
    parser.add_argument("--learning-rate", type=float, default=0.0001)
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--advanced-options", type=Path)
    parser.add_argument("--method", choices=TRAINING_METHODS, default='lora')
    parser.add_argument("--output-prefix", choices=["desktop-smoke"], help="隔离桌面集成测试产物，不替换日常模型")
    args = parser.parse_args()
    if not 1 <= args.epochs <= 10:
        parser.error("epochs 必须为 1–10")
    options = None
    if args.advanced_options is not None:
        try:
            with args.advanced_options.open('rb') as stream:
                data = stream.read(128 * 1024 + 1)
            if len(data) > 128 * 1024:
                raise ValueError('配置文件超过 128 KB。')
            options = normalize_training_options(json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_keys,
                                                               parse_constant=_reject_constant))
        except (OSError, ValueError, RecursionError) as error:
            parser.error(f'无法读取训练高级配置：{error}')
    # The worker, rather than its launcher UI, owns the lease. Keep the file
    # handle alive until this process exits (including error/forced stop), so
    # CUDA teardown cannot race a new client's model load. Tool installation
    # never enters this main block and does not reserve compute resources.
    _training_compute_lease = ComputeLease('training').acquire()
    run(args.epochs, args.data_dir, args.initial_adapter, args.output_prefix or ("qwen-agent-lora" if args.agent else "qwen-lora"),
        args.learning_rate, args.stop_file, advanced_options=options, method=args.method)
