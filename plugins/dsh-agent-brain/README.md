# @dsh-voice/dsh-agent-brain

DSH 外部 Bundle，提供三层长期记忆、Markdown 知识库、混合检索和受保护自进化。

## 存储

```text
agent-brain/
  MEMORY.md
  UNFINISHED.md
  memory/
    YYYY-MM-DD.md
    dreams/
    evolution/
  knowledge/
    index.md
    log.md
    category/page.md
  skills/
    skill-name/SKILL.md
  backups/
  index.sqlite
  evolution-state.sqlite
```

- `MEMORY.md` 每次模型请求都会进入 system prompt。
- 天级记忆只由重要事件产生，不保存寒暄和临时错误。
- `UNFINISHED.md` 只保存下一步可执行的未完成事项。
- 知识页使用 Markdown 链接，`knowledge_graph` 输出节点和边。

## 混合检索

索引器把 Markdown 按行分块并保存：

- SHA-256 文件版本；
- FTS5 trigram 关键词索引；
- FastEmbed 中文向量。

检索使用 weighted reciprocal rank fusion。Embedding 暂时不可用时仍可用关键词
检索；文件哈希不会阻止恢复后的补向量，索引器会重新处理缺少向量的分块。

## 自进化

`session/event` 的 `turn/end` 用于累计真实对话轮次。达到轮次、空闲时间条件后：

1. 读取该 Session 尚未复盘的 durable events。
2. 把核心记忆、未完成事项、Presence 证据和对话交给模型复盘。
3. 模型只能返回受限 JSON。
4. 先备份 `MEMORY.md`、`UNFINISHED.md`、`memory/`、`skills/`、`knowledge/`。
5. 应用变更、重建索引并记录 `backup_id`。
6. 任何写入错误都会恢复备份。

`self_evolution_undo` 会先删除本轮目标目录，再完整恢复备份，因此本轮新建的知识页
和技能也会被删除，而不是留在磁盘上。

Deep Dream 支持按 `YYYY-MM-DD` 补跑，并复用同一备份机制。

## 工具

- `agent_brain_status`
- `memory_search`
- `memory_get`
- `memory_remember`
- `knowledge_search`
- `knowledge_get`
- `knowledge_write`
- `knowledge_graph`
- `self_evolution_run`
- `self_evolution_undo`
- `memory_deep_dream`

## 配置

Profile patch 从环境变量读取：

```dotenv
DSH_AGENT_BRAIN_DIR=data/agent-brain
DSH_AGENT_EVOLUTION_ENABLED=true
DSH_AGENT_EVOLUTION_IDLE_MINUTES=10
DSH_AGENT_EVOLUTION_MIN_TURNS=6
DSH_AGENT_EVOLUTION_POLL_SECONDS=30
DSH_AGENT_DEEP_DREAM_HOUR=23
DSH_AGENT_DEEP_DREAM_MINUTE=55
DSH_AGENT_EMBEDDING_SERVICE_URL=http://127.0.0.1:8765
DSH_AGENT_EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
DSH_AGENT_REQUEST_TIMEOUT_SECONDS=60
DSH_AGENT_MAX_REVIEW_CHARS=16000
DSH_PRESENCE_DB=data/presence/presence.sqlite
```

Presence 数据只作为个人生活上下文。插件提示明确禁止把它解释为考勤、工时、
绩效或工作证明。
