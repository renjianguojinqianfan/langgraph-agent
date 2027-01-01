---
name: "LangGraph 自主任务 Agent（qianfan）"
description: "一条 loop、计划/执行两模式、停下续说的本地自用 agent；记录优先的安静监控台"
colors:
  page-ink: "#0A0A0B"
  column-ink: "#131316"
  sheet-ink: "#17171B"
  well-ink: "#121215"
  hover-ink: "#202027"
  text-primary: "#E8E8EA"
  text-secondary: "#A6ABB2"
  text-tertiary: "#8B9097"
  rule: "rgba(255, 255, 255, 0.07)"
  rule-strong: "rgba(255, 255, 255, 0.12)"
  signal-now: "#4C8DFF"
  text-on-signal: "#0A0A0B"
  state-ok: "#3FB97F"
  state-warn: "#D9A441"
  state-danger: "#E5534B"
typography:
  title:
    fontFamily: "Inter Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "15.5px"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Inter Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.85
  label:
    fontFamily: "Inter Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.6
  machine:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "11px"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tabular-nums"
  code:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.7
  invite:
    fontFamily: "Inter Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "21px"
    fontWeight: 500
    lineHeight: 1.35
rounded:
  control: "6px"
  well: "8px"
  sheet: "11px"
  composer: "12px"
  dialog: "14px"
components:
  button-primary:
    backgroundColor: "{colors.signal-now}"
    textColor: "{colors.text-on-signal}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "32px"
  button-quiet:
    textColor: "{colors.text-secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "32px"
  button-outline:
    textColor: "{colors.text-primary}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "32px"
  button-danger:
    textColor: "{colors.state-danger}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "32px"
  composer-input:
    backgroundColor: "{colors.well-ink}"
    textColor: "{colors.text-primary}"
    typography: "{typography.body}"
    rounded: "{rounded.composer}"
    padding: "10px 12px"
  model-select:
    backgroundColor: "{colors.well-ink}"
    textColor: "{colors.text-secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "4px 8px"
    height: "26px"
  tab-active:
    textColor: "{colors.text-primary}"
    typography: "{typography.label}"
    padding: "0 10px"
    height: "36px"
  task-row-selected:
    backgroundColor: "{colors.well-ink}"
    textColor: "{colors.text-primary}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "4px 8px"
  dialog:
    backgroundColor: "{colors.column-ink}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.dialog}"
    padding: "0"
    width: "min(760px, calc(100vw - 2rem))"
  well:
    backgroundColor: "{colors.well-ink}"
    textColor: "{colors.text-secondary}"
    typography: "{typography.code}"
    rounded: "{rounded.well}"
    padding: "12px"
---
# Design System: LangGraph 自主任务 Agent（qianfan）

## North Star

**安静的监控台**：一本能说话的飞行记录仪；左边是任务，中间是正在发生的对话，右边是工作区。它只记录事实，不表演「AI 很忙」。

## Named Rules

**The One Signal**
信号蓝只标「此刻 / 可操作」，仅运行点、发送键、焦点环、链接与行内代码、当前文件五处；选中不用信号蓝。

**No-Chrome**
无渐变、辉光、网格、装饰边框或外阴影；发丝线只做分隔。

**State-Color**
状态色只做状态点与状态词，不做大块底色；成功色不用于任务状态。

**Flat-by-Default**
表面默认扁平；仅允许分段控件 / 选中态的内嵌脊线与按压缩放反馈。

**Three-Shapes**
记录是行、子智能体是条、回答是平铺正文。

**Mono-Is-Meaning**
等宽字体只写机器拥有的事实；人话、标题与状态词用 Inter。

**Tabular-Numbers**
用于比较的数字一律 `tabular-nums`，不截断。

**One-H1**
页面唯一 `h1` 是任务标题；回答与计划从 `h2` 起。

token 值见本文件 frontmatter；交互与组件判据见 [`docs/frontend-design.md`](docs/frontend-design.md)。
