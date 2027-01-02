---
status: accepted
amends: ["0010"]
amended_by: []
---

# 模型配置双协议：Provider 层 + Anthropic 原生适配器

> 2026-11-07 拍板并交付（修订 [ADR 0010](0010-launch-dir-workspace-and-model-profiles.md) 的 OpenAI-only 协议限制）。数据结构现役以 `backend/services/model_store.py` 与 `docs/architecture.md` §3.3 为准。

## 决策

1. **数据结构**：`data/models.json` v2 为 Provider + 模型条目目录，`default` 指向模型条目 id；Key 独立存仓库外 `~/.qianfan/credentials.json`（按 Provider id 取），接口只回 `key_set` / `key_source`。v1 拒绝加载且原文件不变（[ADR 0013](0013-kernel-simplification.md)）。
2. **两种一等协议**：`openai-compatible` 与 `anthropic` 均可创建、编辑并被任务使用（词汇见 `backend/core/llm/protocols.py`）。协议分派只在**单一工厂** `backend/core/llm/factory.py`（Settings 种子与任务路径共用）；OpenAI 兼容与 Anthropic 原生是两个真实适配器，不在 store 或 TaskManager 各自 if/else。
3. **Anthropic 原生适配器**：httpx 非流式 `complete()`（预留的 `stream()` 接口已随 #330 删除，客户端无该方法）；OpenAI 风格 messages/system/tools/`role: tool` 与 Anthropic content block 双向映射，不支持的输入形态抛可读 `ValueError` 不静默错映射；Key 走 `x-api-key` 与 `anthropic-version` 头，错误文本不插值 Key；`base_url` 同时接受裸 host 与 `.../v1`。
4. **Anthropic thinking / reasoning_effort 暂不支持**：extended thinking 工具循环要求把上一轮 assistant thinking block **连同 signature** 原样回传，而本仓历史由 OpenAI 风格 messages 重建、无处保存 signature。因此写面在 `protocol=anthropic` 且合并后的有效 `thinking` 开启 / `reasoning_effort` 非空时直接拒绝（400 可读），运行期构造客户端**再守一层**（共享同一策略判断，不静默忽略也不硬翻译）；显式 `null` 清空参数可支持「先清空再切 anthropic」。OpenAI 兼容路径按 `extra_body` 透传已校验参数。
5. **采样参数**：`temperature` / `max_tokens` / `thinking` / `reasoning_effort` 挂模型条目、Provider 可给默认，entry 覆盖；更新支持显式 `null` 清空回退 Provider 默认（省略 = 不改）。缺省常量在各归属模块单源定义（`temperature` 默认 `protocols.py` 的 `DEFAULT_TEMPERATURE`、Anthropic `max_tokens` 缺省 `anthropic_native.py` 的 `ANTHROPIC_DEFAULT_MAX_TOKENS`，OpenAI 不设默认 `max_tokens`）；`model_store.py` 统一做继承合并与范围/协议组合校验（OpenAI `temperature` 0–2 / Anthropic 0–1）。
6. **模型发现接口**：`/api/providers/{id}/models/discover` 只支持 OpenAI 兼容 `GET <base_url>/models`；Anthropic 返回 400「协议暂不支持发现」，不猜 `/v1/models`、不落库。

## 被否决的选项

| 题 | 选定 | 被否及理由 |
|---|---|---|
| Anthropic 实现 | 非流式 httpx `complete()`，零新依赖 | 引官方 SDK 或上流式：graph 只用 `complete()`，新增依赖有门槛，流式留后续 |
| thinking 处理 | 写面与运行期显式拒绝 | 半对硬翻译会在多轮工具循环里 400；静默忽略更是欺骗用户 |
| 协议分派 | 单一工厂 | store 与 TaskManager 各自分支必然漂移 |
| 模型发现 | 只 OpenAI 兼容 | Anthropic 无标准模型目录端点，猜路径给出误导清单 |

## 重开条件

- 需要 Anthropic thinking / reasoning_effort：先解决 thinking block + signature 持久化保留，另开票并同步消息存储格式。
- 需要流式输出：graph 消费流式响应后另开票扩展适配器。
- 需要第三种协议：改 `protocols.py` 词汇与工厂分支、加适配器并修订本 ADR。
