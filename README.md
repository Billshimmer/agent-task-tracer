# Agent Task Tracer

Local-first personal AI context loop for Code Agent conversations.

Agent Task Tracer 是一个本地 hook 追踪工具，用于记录 Codex 和 Claude Code 的 session 级任务轨迹。它从 `SessionStart` 和 `SessionEnd` hook 的标准输入读取事件数据，生成任务耗时、任务内容、复杂度评估和检索索引。

项目是单文件 Python 工具，不依赖第三方包，适合直接接入本机 Codex / Claude Code 配置。

## 快速开始

```bash
git clone git@github.com:Billshimmer/agent-task-tracer.git
cd agent-task-tracer
python3 -m py_compile tracer.py
```

选择需要接入的工具：

```bash
# Codex
python3 tracer.py --agent codex < examples/session-start.json

# Claude Code
python3 tracer.py --agent claude < examples/session-start.json
```

确认脚本可运行后，把 `tracer.py` 配置到 Codex 或 Claude Code 的 `SessionStart` / `SessionEnd` hooks 中。配置完成后，新 session 会自动写入 `~/tracing`。

## 功能概览

- 记录 Codex 与 Claude Code 的 session 开始时间、结束时间和总耗时。
- 在 `SessionEnd` 阶段从 `transcript_path` 回读用户任务内容。
- 按 agent 分别落盘到 `~/tracing/.codex` 和 `~/tracing/.claude`。
- 生成跨 agent 的顶层 session 索引和内容索引，方便后续 LLM 检索、回溯和分析。
- 使用本地启发式规则评估任务复杂度。
- 预留可选 LLM 复杂度评估入口，默认关闭。
- hook 执行失败时只写入错误日志，不阻断 Codex / Claude Code 正常使用。

## 目录结构

```text
agent-task-tracer/
├── README.md
├── tracer.py
└── examples/
    ├── session-start.json
    ├── session-end.json
    ├── user-prompt-submit.json
    └── stop.json
```

核心文件：

- `tracer.py`：hook 入口和全部记录逻辑。
- `examples/session-start.json`：模拟 `SessionStart` hook 输入。
- `examples/session-end.json`：模拟 `SessionEnd` hook 输入。
- `examples/user-prompt-submit.json`、`examples/stop.json`：历史/调试用示例，当前默认不接入这两个事件。

## 安装

### 前置条件

- macOS / Linux / WSL。
- Python 3.10+，仅使用标准库。
- 已安装 Codex 或 Claude Code。
- 如需从 GitHub 拉取代码，先配置 GitHub SSH key 或 HTTPS token。

### 拉取代码

推荐使用 SSH：

```bash
git clone git@github.com:Billshimmer/agent-task-tracer.git
cd agent-task-tracer
```

也可以使用 HTTPS：

```bash
git clone https://github.com/Billshimmer/agent-task-tracer.git
cd agent-task-tracer
```

### 本地检查

```bash
python3 -m py_compile tracer.py
chmod +x tracer.py
mkdir -p ~/tracing/.codex ~/tracing/.claude
```

### 安装位置

脚本可以放在任意目录。hook 配置里需要写绝对路径，例如：

```text
/Users/fangsong/agent-task-tracer/tracer.py
```

如果你把仓库 clone 到其他位置，下面配置示例中的路径也要对应替换。

## 使用

### 接入 Codex

编辑 `~/.codex/hooks.json`，添加或合并以下配置：

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/python3 /Users/fangsong/agent-task-tracer/tracer.py --agent codex",
            "timeout": 10
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/python3 /Users/fangsong/agent-task-tracer/tracer.py --agent codex",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

如果文件里已经有其他 hooks，不要覆盖整个文件，只把 `SessionStart` 和 `SessionEnd` 对应条目合并进去。

### 接入 Claude Code

编辑 `~/.claude/settings.json` 的 `hooks` 字段，添加或合并以下配置：

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/python3 /Users/fangsong/agent-task-tracer/tracer.py --agent claude",
            "timeout": 10
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/python3 /Users/fangsong/agent-task-tracer/tracer.py --agent claude",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

Claude Code 的 `settings.json` 通常还包含 `env`、`permissions`、`mcpServers` 等字段，接入时只改 `hooks` 部分。

### 验证记录

启动一次新的 Codex 或 Claude Code session，结束后查看：

```bash
find ~/tracing -maxdepth 3 -type f -print
tail -n 5 ~/tracing/sessions-index.jsonl
tail -n 5 ~/tracing/content-index.jsonl
```

查看某个 session 的完整记录：

```bash
cat ~/tracing/.codex/sessions/<session_id>.json
cat ~/tracing/.claude/sessions/<session_id>.json
```

### 查询任务内容

`content-index.jsonl` 每行是一条用户任务内容记录，可以用 `rg` 快速检索：

```bash
rg "部署|修复|README|hook" ~/tracing/content-index.jsonl
```

按 agent 查看 session 快照：

```bash
tail -n 20 ~/tracing/.codex/tasks.jsonl
tail -n 20 ~/tracing/.claude/tasks.jsonl
```

### 自定义输出目录

默认写入 `~/tracing`。如果希望写到其他目录，在 hook 命令前加环境变量：

```json
{
  "type": "command",
  "command": "AGENT_TASK_TRACING_ROOT=/path/to/tracing /usr/bin/python3 /Users/fangsong/agent-task-tracer/tracer.py --agent codex",
  "timeout": 10
}
```

### 卸载或暂停

从以下配置中移除对应 hook 条目即可：

- Codex：`~/.codex/hooks.json`
- Claude Code：`~/.claude/settings.json`

历史数据不会自动删除。如需清理：

```bash
rm -rf ~/tracing/.codex ~/tracing/.claude ~/tracing/sessions-index.jsonl ~/tracing/content-index.jsonl
```

## Hook 触发策略

当前只接入两个事件：

- `SessionStart`：创建或更新 session 记录，标记开始时间。
- `SessionEnd`：标记结束时间，从 transcript 回读用户任务内容，生成最终快照和索引。

不接入：

- `UserPromptSubmit`：避免每次用户输入都触发额外 hook。
- `Stop`：避免每次模型响应结束都写入 tracer 记录。现有 context-harness 的 `Stop` hook 可以继续保留。

## 输出目录

默认根目录为 `~/tracing`，可通过 `AGENT_TASK_TRACING_ROOT` 覆盖。

```text
~/tracing/
├── .codex/
│   ├── active/
│   ├── sessions/
│   ├── events.jsonl
│   ├── index.jsonl
│   ├── tasks.jsonl
│   └── errors.log
├── .claude/
│   ├── active/
│   ├── sessions/
│   ├── events.jsonl
│   ├── index.jsonl
│   ├── tasks.jsonl
│   └── errors.log
├── sessions-index.jsonl
└── content-index.jsonl
```

文件说明：

- `sessions/{session_id}.json`：单个 session 的完整记录。
- `active/{session_id}.json`：未结束 session 的工作副本，`SessionEnd` 后清理。
- `events.jsonl`：hook 事件流水。
- `tasks.jsonl`：当前 agent 的 session 快照流水。
- `index.jsonl`：当前 agent 的轻量检索索引。
- `sessions-index.jsonl`：跨 Codex / Claude Code 的 session 级索引。
- `content-index.jsonl`：跨 Codex / Claude Code 的用户任务内容索引，保留完整 prompt。
- `errors.log`：hook 异常日志。

## 数据模型

单个 session 文件示例字段：

```json
{
  "schema_version": 1,
  "agent": "codex",
  "session_id": "test-session",
  "status": "ended",
  "started_at": "2026-07-02T13:56:00+08:00",
  "ended_at": "2026-07-02T13:59:00+08:00",
  "duration_ms": 180000,
  "cwd": "/Users/fangsong/project",
  "transcript_path": "/path/to/transcript.jsonl",
  "prompts": [
    {
      "content": "用户任务内容",
      "content_hash": "sha256...",
      "summary": "用户任务内容",
      "source": "transcript"
    }
  ],
  "content": "用户任务内容",
  "content_hash": "sha256...",
  "complexity": {
    "level": "medium",
    "score": 42,
    "method": "local_heuristic_v1"
  },
  "llm_complexity": {
    "enabled": false,
    "status": "not_configured"
  }
}
```

## 复杂度评估

默认复杂度评估完全在本地完成，不联网、不调用 LLM。

启发式信号包括：

- 用户任务内容长度。
- 用户 prompt 数量。
- session 总耗时。
- 是否包含开发、调试、测试、方案、发布等关键词。
- 是否包含代码块、路径或常见代码文件名。

输出：

- `level`：`low`、`medium`、`high`
- `score`：数值分
- `signals`：命中的规则和特征
- `method`：当前为 `local_heuristic_v1`

## 可选 LLM 评估

默认不开启 LLM 评估。需要时设置：

```bash
export AGENT_TASK_TRACER_LLM_EVAL_CMD="/path/to/evaluator"
export AGENT_TASK_TRACER_LLM_TIMEOUT=20
```

`AGENT_TASK_TRACER_LLM_EVAL_CMD` 指向的命令需要：

- 从 stdin 读取完整 session JSON。
- 向 stdout 输出 JSON。
- 在超时时间内返回。

脚本会把结果写入 `llm_complexity`。命令失败不会阻断 hook。

## 手动验证

语法检查：

```bash
python3 -m py_compile /Users/fangsong/agent-task-tracer/tracer.py
```

使用临时输出目录模拟 hook：

```bash
AGENT_TASK_TRACING_ROOT=/tmp/agent-task-tracer-test \
  python3 /Users/fangsong/agent-task-tracer/tracer.py --agent codex \
  < /Users/fangsong/agent-task-tracer/examples/session-start.json

AGENT_TASK_TRACING_ROOT=/tmp/agent-task-tracer-test \
  python3 /Users/fangsong/agent-task-tracer/tracer.py --agent codex \
  < /Users/fangsong/agent-task-tracer/examples/session-end.json
```

查看结果：

```bash
find /tmp/agent-task-tracer-test -maxdepth 4 -type f -print
tail -n 5 /tmp/agent-task-tracer-test/sessions-index.jsonl
tail -n 5 /tmp/agent-task-tracer-test/content-index.jsonl
```

## 配置项

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AGENT_TASK_TRACING_ROOT` | `~/tracing` | 记录输出根目录 |
| `AGENT_TASK_TRACER_LLM_EVAL_CMD` | 空 | 可选 LLM 复杂度评估命令 |
| `AGENT_TASK_TRACER_LLM_TIMEOUT` | `20` | LLM 评估命令超时时间，单位秒 |

## 实现说明

主要流程：

1. 从 stdin 读取 hook JSON。
2. 解析 `session_id`，无法解析时基于 transcript 或 payload hash 生成 fallback ID。
3. 按 agent 选择输出目录：`codex -> .codex`，`claude -> .claude`。
4. `SessionStart` 创建 active session。
5. `SessionEnd` 从 transcript JSONL 提取用户消息，更新 session 内容和复杂度。
6. 写入 session 文件、事件流水、agent 索引、顶层 session 索引和内容索引。

Transcript 解析兼容几类常见结构：

- 顶层 `user_prompt` / `prompt` / `message` / `input` 字段。
- 顶层 `role: "user"` + `content`。
- `message.role: "user"` + `message.content`。
- `type` 或 `event` 为 `user` / `user_message` / `user_prompt`。

## 注意事项

- 该工具会保存完整用户任务内容，请按本地私有数据管理。
- `content-index.jsonl` 是为 LLM 检索设计的完整内容索引，不做脱敏。
- 如果宿主没有提供 `transcript_path`，session 仍会记录时间和元信息，但任务内容可能为空。
- hook 命令首次接入后，Codex / Claude Code 可能要求信任该命令。
- hook 失败会写入 `errors.log` 并返回 0，避免影响主工具运行。
