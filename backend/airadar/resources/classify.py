"""资讯分类：判断每条 AI 资讯属于什么类别。

纯规则实现，不依赖 LLM——分类需要在每次同步时对上百条内容稳定执行，
用 LLM 会显著拖慢同步并引入不确定性。规则命中关键词即可覆盖
绝大多数情况，命中不了时归入 `other`。

分类结果写入 `items.tags`，前端直接展示。
"""

from __future__ import annotations

# 分类键 → (中文名, 匹配关键词)
# 关键词全部小写，匹配时对标题转小写后判断
CATEGORY_RULES: dict[str, tuple[str, tuple[str, ...]]] = {
    "model": (
        "模型",
        (
            "llm",
            "gpt",
            "chatgpt",
            "claude",
            "gemini",
            "llama",
            "qwen",
            "deepseek",
            "mistral",
            "mixtral",
            "grok",
            "kimi",
            "moonshot",
            "doubao",
            "ernie",
            "hunyuan",
            "foundation model",
            "language model",
            "vision model",
            "multimodal model",
            "diffusion model",
            "model release",
            "model training",
            "model weights",
            "大模型",
            "模型发布",
            "模型训练",
            "开源模型",
            "预训练",
            "参数",
            "token",
        ),
    ),
    "framework": (
        "框架",
        (
            "pytorch",
            "tensorflow",
            "jax",
            "keras",
            "langchain",
            "llamaindex",
            "llama-index",
            "haystack",
            "transformers",
            "diffusers",
            "accelerate",
            "peft",
            "trl",
            "vllm",
            "sglang",
            "ray",
            "mlflow",
            "kubeflow",
            "dspy",
            "vercel ai sdk",
            "framework",
            "library",
            "sdk",
            "框架",
            "开发框架",
        ),
    ),
    "tool": (
        "工具",
        (
            "cli",
            "terminal",
            "editor",
            "ide",
            "plugin",
            "extension",
            "browser",
            "agent",
            "assistant",
            "copilot",
            "automation",
            "workflow",
            "tool",
            "toolkit",
            "app",
            "application",
            "客户端",
            "插件",
            "工具",
            "助手",
            "智能体",
        ),
    ),
    "infra": (
        "基础设施",
        (
            "gpu",
            "tpu",
            "cuda",
            "rocm",
            "nvidia",
            "amd",
            "inference",
            "serving",
            "deploy",
            "deployment",
            "kubernetes",
            "k8s",
            "datacenter",
            "data center",
            "chip",
            "semiconductor",
            "compute",
            "bandwidth",
            "quantization",
            "quantized",
            "distillation",
            "throughput",
            "latency",
            "算力",
            "芯片",
            "显卡",
            "推理",
            "部署",
            "集群",
            "英伟达",
        ),
    ),
    "research": (
        "研究",
        (
            "paper",
            "arxiv",
            "preprint",
            "benchmark",
            "evaluation",
            "study",
            "survey",
            "experiment",
            "results",
            "sota",
            "state of the art",
            "ablation",
            "dataset",
            "论文",
            "研究",
            "评测",
            "基准",
            "实验",
            "数据集",
        ),
    ),
    "product": (
        "产品",
        (
            "launch",
            "launches",
            "release",
            "releases",
            "released",
            "announce",
            "announced",
            "unveil",
            "introducing",
            "introduces",
            "now available",
            "general availability",
            "ga ",
            "pricing",
            "subscription",
            "beta",
            "open source",
            "开源",
            "发布",
            "上线",
            "推出",
            "公测",
            "正式版",
            "内测",
        ),
    ),
    "industry": (
        "产业",
        (
            "funding",
            "raised",
            "valuation",
            "ipo",
            "acquisition",
            "acquires",
            "merger",
            "investment",
            "invests",
            "partnership",
            "partners",
            "deal",
            "lawsuit",
            "regulation",
            "policy",
            "antitrust",
            "revenue",
            "earnings",
            "ipo",
            "融资",
            "估值",
            "收购",
            "并购",
            "合作",
            "投资",
            "监管",
            "政策",
            "财报",
        ),
    ),
}

# 中文分类名 → 展示用标签
CATEGORY_LABELS: dict[str, str] = {
    key: label for key, (label, _) in CATEGORY_RULES.items()
}

# 兜底分类
DEFAULT_CATEGORY = "other"
DEFAULT_LABEL = "其他"


def classify_item(title: str, summary: str | None = None) -> list[str]:
    """判断一条资讯的类别。

    返回类别键列表（如 `["model", "product"]`），最多两个。
    只看标题——摘要含大量噪声，会导致分类过于宽泛。
    """
    if not title:
        return []

    lowered = title.lower()
    # 去掉标点，避免 "AI, LLMs" 这类切词问题
    normalized = lowered.replace(",", " ").replace("，", " ").replace("、", " ")

    hits: list[tuple[str, int]] = []
    for key, (_, keywords) in CATEGORY_RULES.items():
        count = sum(1 for kw in keywords if kw in normalized)
        if count:
            hits.append((key, count))

    if not hits:
        return [DEFAULT_CATEGORY]

    # 命中数多的优先；同数量时按规则表顺序（模型 > 框架 > 工具 ...）
    hits.sort(key=lambda item: -item[1])
    return [key for key, _ in hits[:2]]


def category_labels(categories: list[str]) -> list[str]:
    """把类别键转成中文展示标签。"""
    return [CATEGORY_LABELS.get(c, DEFAULT_LABEL) for c in categories]


def format_tags(categories: list[str], source_id: str | None = None) -> list[str]:
    """生成 items.tags 的内容：中文分类标签 + 来源标识。"""
    tags = category_labels(categories)
    if source_id:
        tags.append(source_id)
    return tags
