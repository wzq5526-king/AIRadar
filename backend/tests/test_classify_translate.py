"""分类与翻译模块的单元测试。

这两个模块不依赖外部服务，可直接测试规则逻辑。
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from airadar.providers.translate import (
    build_translate_url,
    random_contact_email,
)
from airadar.resources.classify import (
    CATEGORY_LABELS,
    category_labels,
    classify_item,
)


class TestClassifyItem:
    """分类规则测试。"""

    def test_model_title(self):
        assert "model" in classify_item("OpenAI releases GPT-5.5 model")

    def test_framework_title(self):
        assert "framework" in classify_item("PyTorch 2.15 released with new features")

    def test_tool_title(self):
        assert "tool" in classify_item("New CLI tool for managing prompts")

    def test_infra_title(self):
        assert "infra" in classify_item("NVIDIA announces new GPU for inference workloads")

    def test_research_title(self):
        assert "research" in classify_item("New paper proposes efficient attention mechanism")

    def test_product_title(self):
        assert "product" in classify_item("OpenAI launches new API for developers")

    def test_industry_title(self):
        assert "industry" in classify_item("Anthropic raises funding at new valuation")

    def test_chinese_model(self):
        assert "model" in classify_item("DeepSeek 发布了新的开源大模型")

    def test_chinese_framework(self):
        assert "framework" in classify_item("百度开源了深度学习框架 PaddlePaddle 新版")

    def test_empty_title_returns_empty(self):
        assert classify_item("") == []

    def test_unrelated_returns_other(self):
        assert classify_item("今天天气不错适合出门散步") == ["other"]

    def test_at_most_two_categories(self):
        # 同时命中模型与产品
        result = classify_item("OpenAI releases new LLM model, announcement today")
        assert len(result) <= 2

    def test_result_keys_are_known(self):
        valid = set(CATEGORY_LABELS) | {"other"}
        for title in [
            "GPT-5 released",
            "PyTorch framework update",
            "GPU inference optimization",
            "arXiv paper on agents",
            "funding round announcement",
        ]:
            assert set(classify_item(title)) <= valid


class TestCategoryLabels:
    """标签映射测试。"""

    def test_known_category(self):
        assert category_labels(["model"]) == ["模型"]

    def test_unknown_category_falls_back(self):
        assert category_labels(["nonexistent"]) == ["其他"]

    def test_empty_list(self):
        assert category_labels([]) == []

    def test_preserves_order(self):
        assert category_labels(["product", "model"]) == ["产品", "模型"]


class TestTranslateUrl:
    """翻译地址构造测试。"""

    def test_contains_required_params(self):
        url = build_translate_url("hello", "en", "zh-CN")
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        assert params["q"] == ["hello"]
        assert params["langpair"] == ["en|zh-CN"]

    def test_email_param_included(self):
        url = build_translate_url("hi", "en", "zh-CN", "someone@163.com")
        params = parse_qs(urlparse(url).query)
        assert params["de"] == ["someone@163.com"]

    def test_no_email_param_when_absent(self):
        url = build_translate_url("hi", "en", "zh-CN")
        params = parse_qs(urlparse(url).query)
        assert "de" not in params

    def test_special_chars_encoded(self):
        url = build_translate_url("a&b=c d", "en", "zh-CN")
        params = parse_qs(urlparse(url).query)
        assert params["q"] == ["a&b=c d"]

    def test_chinese_text_encoded(self):
        url = build_translate_url("你好", "zh-CN", "en")
        params = parse_qs(urlparse(url).query)
        assert params["q"] == ["你好"]


class TestRandomContactEmail:
    """随机联系邮箱测试。"""

    def test_format(self):
        email = random_contact_email()
        assert email.endswith("@163.com")

    def test_local_part_length(self):
        for _ in range(20):
            local = random_contact_email().split("@")[0]
            assert 8 <= len(local) <= 14

    def test_randomness(self):
        emails = {random_contact_email() for _ in range(50)}
        # 50 次生成应至少有多个不同结果
        assert len(emails) > 1

    @pytest.mark.parametrize("_", range(10))
    def test_always_valid_shape(self, _):
        email = random_contact_email()
        local, _, domain = email.partition("@")
        assert local.isalnum()
        assert domain == "163.com"
