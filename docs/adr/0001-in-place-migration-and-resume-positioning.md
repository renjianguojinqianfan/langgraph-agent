---
status: accepted
amends: []
amended_by: []
---

# 项目定位与原地迁移 langgraph 1.x 决策

> 2026-09-12 grilling 定居。本文只留项目定位与迁移选型；现役运行形态以 `README.md` 和 `docs/architecture.md` 为准。

## 定位决策

- **定位与读者**：个人简历/学习项目，面向 AI/Agent 工程师读者，只做仓库展示，不做托管部署或视频。
- **分工**：本仓承担 agent 运行时深度（断点续跑、危险规则拦截、工具链、可观测）；姊妹项目 `interview-agent-py` 辅证工程落地（PG/pgvector/Redis/MinIO、部署），两份 README 互链。
- **学习留痕**：保留学习记录与复盘，前提是索引可读。
- **迁移路线**：原地迁移 `langgraph` 到 1.2.x，编排层按 1.x idioms 重写（不从头重写整个项目）；迁移 commit 分阶段留痕，但不重写既有 git 历史。
- **迁移技术落点（现役）**：`SqliteSaver` checkpoint + `durability="sync"`、checkpoint 格式 v2（旧格式拒绝且不改原文件，见 [ADR 0013](0013-kernel-simplification.md)）；具体依赖版本只认 `requirements.txt`。`ruff`、`mypy` 与离线 `pytest` 进 CI。
- **首曝闸门**：仓库链接写进简历前须离线回归全绿、网页手测与讲解自检通过。

## 被否决选项

- **全量重写**：commit 图过薄、丢失迁移演进叙事，且迁移中重新推导既有边界容易丢护栏；原地迁移本身就能体现 0.2→1.x 范式升级。
- **继续冻结旧栈**：技术信号随时间衰减，与展示目标冲突。
- **另开第三学习仓库**：与现有仓库同质化，除非有明确差异化主题，否则不开。

## 重开条件

需要放弃原地迁移定位或改做部署分发产品时，另起 ADR。
