# AIRadar AI 资讯学习与深度研究平台需求文档

| 文档项 | 内容 |
|---|---|
| 文档版本 | 1.2 |
| 产品代号 | AIRadar |
| 文档状态 | 云端内测方案已确认，可进入技术验证与初始版开发 |
| 更新日期 | 2026-12-06 |
| 基础底座 | sansan0/TrendRadar |
| 目标读者 | 产品、开发、测试，以及后续执行需求的 AI 编程助手 |
| 初始部署形态 | 4C8G 云服务器、自托管、10 个以内命名账号、HTTP 小规模内测 |

> 本文档是后续实现的需求基线。需求 ID 一经使用，不因版本迭代随意改义；新增能力使用新 ID，废弃能力保留记录并注明替代关系。

---

## 1. 背景与产品定位

### 1.1 背景

AI 模型、工具、Agent、论文和开源项目的信息分散在官方博客、GitHub、Hugging Face、arXiv、新闻网站、Hacker News、Reddit 及其他社区。现有聚合工具通常止于“采集、摘要、评分和展示”，缺少从一条资讯继续到“如何学习、在哪里实践、如何深入研究”的稳定链路。

AIRadar 不只生成摘要，而是将资讯转化为可学习、可实践、可继续研究的对象。

### 1.2 产品定位

一个开源自托管的 AI 资讯与学习研究平台：

1. 持续聚合多平台 AI 相关资讯。
2. 对资讯进行标准化、去重、筛选、评分和展示。
3. 用户点击“学习”后，生成有证据来源的学习目标、学习步骤和分类资源。
4. 用户点击“深度研学”后，异步执行问题拆解、搜索、全文取证、报告生成和引用校验。
5. 后续形成跨资讯的学习路径、掌握度、测评、笔记和复习闭环。

### 1.3 核心原则

- 一种能力只有一个主要所有者。
- 采集、学习、资源关联和深研解耦，不把全部逻辑塞入 TrendRadar 的筛选管线。
- 所有学习资源与报告引用必须可追溯，禁止模型编造 URL。
- 学习卡和深研按需执行，不为全部资讯预生成高成本结果。
- 优先复用成熟组件；实体、资源关系、学习编排和证据治理由 AIRadar 自己掌握。

---

## 2. 产品目标与成功标准

### 2.1 产品目标

| 目标 ID | 目标 |
|---|---|
| G-01 | 将多源 AI 信息统一为可筛选、可追踪的资讯流 |
| G-02 | 将资讯中的模型、工具、Agent、论文等识别为稳定实体 |
| G-03 | 为资讯自动关联官方文档、论文、源码、Demo、教程和社区资源 |
| G-04 | 生成与资讯内容一致、资源可点击、学习顺序明确的学习卡 |
| G-05 | 提供可恢复、可观测、带引用证据的异步深度研究 |
| G-06 | 在后续版本中沉淀学习路径、掌握度和复习记录 |

### 2.2 强制质量目标

| 质量 ID | 成功标准 |
|---|---|
| Q-01 | 学习卡和报告中的外部 URL 必须能追溯到实际搜索或抓取结果，覆盖率为 100% |
| Q-02 | 同一用户对相同资讯、相同问题和相同配置重复点击，不得产生重复任务或重复扣费 |
| Q-03 | 单一信源、搜索服务或模型失败不得阻塞其他信源采集 |
| Q-04 | 人工标记或纠正的资源关系不得被自动生成静默覆盖 |
| Q-05 | 初始版可通过 Docker Compose 在 Linux 云服务器启动，并具备清晰的健康检查 |
| Q-06 | V0.1 建立覆盖模型、工具、Agent、论文及负例的人工种子样本，V1.1 扩展为完整评测集，记录实体、资源和引用错误 |
| Q-07 | 普通用户的学习卡、任务、报告和证据必须在服务端隔离，越权访问测试全部通过 |
| Q-08 | 每日备份数据库、证据和报告到异地对象存储，初始版验收前至少完成一次真实恢复演练 |
| Q-09 | V1.0 种子样本中的关键事实引用必须能定位到证据摘录，并经人工复核支持对应结论；无可靠资源时编造资源数为 0 |

---

## 3. 用户与核心场景

### 3.1 用户角色

| 角色 | 初始版支持 | 主要行为 |
|---|---|---|
| 阅读者/学习者 | 是，10 个以内命名账号 | 浏览共享资讯、生成自己的学习卡、启动深研、阅读自己的报告 |
| 管理员 | 是，唯一 `admin` | 创建/停用账号、重置密码、调整配额，配置信源、模型、搜索和预算，查看失败原因 |
| 多用户/协作者 | 小规模多用户，协作功能否 | 学习记录按用户隔离；共享编辑、组织权限和协作进入 V2.0 |
| 第三方 Agent | 否，V2.0 | 后续通过独立授权的 API 读取资讯、学习卡和研究结果 |

### 3.2 核心场景

1. 用户看到“某模型发布新版本”的资讯。
2. 打开详情，查看事实摘要、原始来源、相关实体和评分。
3. 点击“学习”，系统识别模型及版本，找到官方发布说明、文档、源码、论文或 Demo。
4. 系统生成学习卡：学完能做什么、需要哪些先修知识、按什么顺序学习、完成什么实践。
5. 用户选择推荐问题或输入自己的问题，点击“深度研学”。
6. 系统创建异步任务，展示研究计划、搜索、取证、验证和写作进度。
7. 用户获得带引用的研究报告，可回到证据原文。
8. 后续版本可将报告转为学习路径、练习、笔记和复习任务。

---

## 4. 术语与统一概念

| 术语 | 定义 |
|---|---|
| Item | 一条标准化资讯，是用户看到的展示对象 |
| Entity | 资讯涉及的模型、工具、Agent、论文、数据集、概念或公司 |
| Resource | 可行动的学习或使用入口，如官方文档、论文、源码、Demo |
| Resource Link | Item/Entity 与 Resource 之间带类型、证据和置信度的关系 |
| Learning Card | 围绕一条资讯生成的轻量学习方案，不是长篇研究报告 |
| Research Job | 用户主动触发的一次异步深度研究任务 |
| Resource Evidence | 公共资源发现或抓取产生的正文、摘录、URL、抓取时间和内容哈希，不绑定用户 |
| Research Evidence | 某次深研任务使用的证据，可引用 Resource Evidence，通过任务继承用户归属 |
| Research Report | 基于 Research Evidence 生成并带引用的研究结果 |
| Learning Path | 后续版本中跨多个 Item/Entity 组织的持续学习结构 |
| Provider | 对搜索、抓取、模型、深研等外部能力的统一适配接口 |
| Canonical URL | 移除跟踪参数、统一斜杠和重定向后的资源规范地址 |
| Manual Override | 人工纠正标记，阻止自动管线覆盖该关系 |

### 4.1 资源类型枚举

`official_doc`、`paper`、`source_code`、`demo`、`tutorial`、`video`、`community`、`reference`。

初始版至少支持：`official_doc`、`paper`、`source_code`、`demo`。

### 4.2 实体类型枚举

`model`、`tool`、`agent`、`paper`、`dataset`、`concept`、`company`、`other`。

### 4.3 来源级别枚举

`official`、`verified`、`community`、`media`、`unknown`。

---

## 5. 范围边界

### 5.1 初始版必须形成的最小闭环

```text
多源采集 → 标准化/去重/评分 → 资讯列表与详情
→ 点击学习 → 实体识别 → 资源搜索/验证/关联 → 学习卡
→ 点击深研 → 异步研究 → 证据与引用 → 研究报告
```

### 5.2 初始版不做

- 开放注册、多人协作、组织权限、计费和 SaaS 运营。
- HTTPS 公网生产发布；V1.0 仅作 HTTP 小范围内测，扩大用户范围前必须启用 HTTPS。
- 复杂知识图谱、强化学习推荐和自动学习成效承诺。
- 多 Agent 自主讨论、模拟专家对话和自动播客/PPT。
- 全量资讯预生成学习卡或深研报告。
- 跨来源语义事件自动合并；V1.0 仅做精确去重和幂等更新，同一事件的不同报道默认保留。
- 为绕过登录、付费墙或反爬限制而设计采集能力。
- Kubernetes、Elasticsearch、向量数据库和复杂微服务。
- 原生移动端、语音学习和图像/视频生成。

### 5.3 架构边界

- TrendRadar 负责采集、原有筛选和调度，不承担学习资源关联。
- SearXNG 负责通用搜索，不负责实体消歧和学习排序。
- GPT Researcher 负责深度研究，不负责 AIRadar 的资源主数据。
- DeepTutor 仅作为学习模块和交互设计的参考，不在初始版部署整站。
- AIRadar 自己拥有 Entity、Resource Graph、Learning Card、Research Job 和 Evidence 数据。
- Nginx 负责 HTTP 统一入口、静态站点和反向代理，不承担用户认证与业务配额。
- 账号、会话、配额和用户数据归属由 AIRadar 自己管理，不依赖前端隐藏入口实现隔离。

---

## 6. 版本总体规划

| 版本 | 目标 | 主要交付 | 新增技术及简述 |
|---|---|---|---|
| V0.1 技术验证版 | 验证一条资讯的端到端可行性 | 单条资讯、学习卡、一次深研、证据落盘 | FastAPI：后端接口；SQLite：本地存储；SearXNG：搜索；GPT Researcher：深研 |
| V1.0 云端内测版 | 完成少量熟人可使用的核心闭环 | 多源资讯流、详情、基础账号与隔离、按需学习卡、异步深研、配额、缓存、健康检查、异地备份 | TrendRadar：采集筛选；React/Vite：交互界面；SQLAlchemy/Alembic：数据访问与迁移；Nginx：HTTP 入口；Restic：加密备份；Docker Compose：云端编排 |
| V1.1 质量与维护版 | 降低错链、死链、重复成本和错误关联 | 教程/社区资源、链接复检、语义漂移、人工纠正、评测与预算面板 | Lychee：URL 可达性检查；结构化评测脚本：质量回归；BM25：无额外服务的文本排序 |
| V1.2 采集与证据增强版 | 扩展非 RSS 来源和动态网页能力 | RSSHub sidecar、Crawl4AI、PDF 增强、证据快照、自定义 retriever/MCP | RSSHub：网站转 RSS；Crawl4AI：动态网页与 Markdown；ArchiveBox：网页快照；MCP：向深研暴露内部资源 |
| V1.3 学习闭环版 | 从一次性学习卡升级为持续学习 | 学习路径、掌握度、测评、笔记、复习、计划审核、安全可视化 | DeepTutor：学习与测评参考；STORM：多视角和大纲先行；ConceptTree：依赖图与类型化可视化参考 |
| V2.0 生产与生态版 | 支持开放多用户、生产部署和第三方扩展 | PostgreSQL、Redis 队列、组织权限、HTTPS、监控、插件、实体订阅 | PostgreSQL：生产数据库；Redis/Dramatiq：任务队列；Nginx + Certbot：HTTPS；OpenTelemetry：链路观测；Ollama：可选本地模型 |

### 6.1 版本进入/退出规则

- 不完成当前版本的强制验收，不将后续版本功能标记为已完成。
- 后续版本可提前做技术预研，但不得改变初始版数据契约而不提供迁移。
- 新增外部组件必须提供 Provider 适配、健康检查、失败降级和配置说明。
- 可因技术验证结果替换具体 Provider，但不得绕过统一接口直接侵入业务层。

---

## 7. 各版本详细需求

### 7.1 V0.1：技术验证版

**目标：** 用最少代码验证“资讯到学习再到深研”的链路，不追求完整产品。

**范围：**

1. 从 TrendRadar 或测试夹具读取一条模型/工具发布资讯。
2. 使用规则和一个 LLM 调用提取实体与版本候选。
3. 通过 GitHub/arXiv/Hugging Face 中至少一个专用 API 和 SearXNG 获取资源。
4. 保存资源、抓取正文和证据摘录。
5. 生成只引用已保存资源的学习卡。
6. 调用 GPT Researcher 完成一次研究并保存报告。
7. 提供一个最小 Web 页面或 API 文档触发流程。
8. 建立至少 8 条人工种子样本，除完整链路样本外，覆盖同名/版本歧义、无可靠 Demo、失效链接和非英文资讯等负例；仅记录人工标注与错误，不建设复杂评测平台。

**明确不做：** 完整资讯列表、复杂权限、动态抓取、学习路径、定时链接复检。

**退出验收：**

- 一条真实或固定样本可完整执行。
- 学习卡所有 URL 均来自资源表。
- 报告引用能映射到研究证据，引用摘录能在证据内容中定位。
- 种子样本完成人工复核，无可靠资源时返回空分类及原因，不用无关 URL 补齐。
- 搜索、模型和深研失败均有可见错误，不伪造成功。

### 7.2 V1.0：云端内测版

**目标：** 形成可在云服务器供少量熟人内测使用的基础产品，默认不超过 10 个命名账号。

**功能范围：**

- TrendRadar 多源采集与 AIRadar 标准化 Item 投影。
- Item 精确去重、幂等更新和多来源保留，不做跨来源语义事件自动合并。
- 保留原始标题/摘要与语言；中文展示摘要按需生成并全局缓存，失败回退原文。
- 资讯列表、筛选、搜索、详情和原始来源跳转。
- 唯一 `admin` 初始化、管理员建号/停用/重置密码、登录注销和服务端会话。
- 用户学习卡、研究任务、报告、证据和使用统计的服务端隔离。
- 普通用户每日 5 次学习卡、1 次深研，普通用户全局每日 5 次深研；`admin` 不受次数限制，管理员可调整配额。
- 实体识别、基础别名与版本字段。
- 官方文档、论文、源码、Demo 四类资源关联。
- 学习卡按需生成、缓存和重新生成。
- GPT Researcher 异步深研、状态查询、协作式取消和失败重试。
- Evidence、Research Report、Citation 持久化。
- 种子样本人工回归，检查实体、资源关联、摘要、引用支持及无资源行为。
- Nginx HTTP 统一入口、Docker Compose、健康检查、结构化日志和环境变量示例。
- Restic 每日加密备份到 S3-compatible 对象存储，以及恢复演练。

**技术：**

- FastAPI + Pydantic：提供类型明确的 API、认证授权和结构化数据校验。
- React + TypeScript + Vite + Tailwind：实现资讯、学习卡和研究任务界面。
- SQLite + FTS5：低并发共享存储与全文搜索，开启 WAL，单 Worker 写入。
- SQLAlchemy + Alembic：隔离数据库实现并管理迁移。
- HTTPX + Trafilatura：静态网页请求与正文提取。
- SearXNG：统一通用搜索。
- GPT Researcher：规划、检索和带引用报告生成。
- Nginx：提供 HTTP 入口、React 静态文件、API 反向代理和基础限流。
- Restic：提供加密、可保留策略和可恢复的异地备份。

**退出验收：**

- 按登记的首批信源清单，至少两类官方来源和两类社区/新闻来源进入统一 Item 流，最后成功同步时间可查询。
- 重复同步不产生重复 Item；相同来源内容更新可幂等反映到 Item，不同报道不会被仅因标题相似而自动合并。
- 信源失败互不影响，失败原因可查询。
- 两个普通用户不能访问彼此的学习卡、任务、报告和证据。
- 普通用户第 6 次学习卡、第 2 次深研和全局第 6 次深研被拒绝；`admin` 不受这些次数限制。
- 学习卡覆盖目标、先修、步骤、实践和资源五部分；缺少某类可靠资源时明确显示空分类及原因。
- 种子样本中的关键事实引用均可定位到证据摘录，并经人工复核支持对应结论；未发现无资源编造或跨版本错链。
- 相同输入重复点击复用已有结果或任务，不扣重复配额；配置或 Item 内容变化时按新键处理，旧结果保留。
- 深研页面可查看进度、错误和最终报告。
- 部署 Preflight 已检查 DNS/外部服务连通性、端口、Compose、磁盘、内存和时间同步，阻断项未通过不得开始云端验收。
- 全新云服务器可依据文档完成 HTTP 启动和核心流程，内部 Provider 不暴露公网。
- 从异地备份实际恢复数据库、证据和报告后，核心数据可查询。

### 7.3 V1.1：质量与维护版

**功能范围：**

- 增加教程、视频和社区讨论资源。
- 定时执行 Lychee URL 健康检查。
- 检查页面主题、实体和版本是否发生语义漂移。
- 支持资源关系人工确认、取消关联和锁定。
- 增加搜索备用 Provider、调用预算和成本统计。
- 将 V0.1 种子样本扩展至至少 50 条人工标注样本，覆盖实体、资源类型和引用质量。
- 优化 Resource Ranker 和排序理由展示。

**退出验收：**

- 坏链可被标记并触发重新发现，历史证据不丢失。
- 人工锁定关系在重新生成后保持不变。
- Provider 故障可切换到备用实现。
- 评测结果可比较两个版本，不依赖人工逐条临时判断。

### 7.4 V1.2：采集与证据增强版

**功能范围：**

- 接入 RSSHub 补充无原生 RSS 的网站。
- 使用 Crawl4AI 处理动态页面、结构化抽取和必要的站点级抓取。
- 增强论文 PDF 读取、代码仓库元数据和模型页面解析。
- 可选接入 ArchiveBox 保存网页快照。
- 通过 MCP 或 GPT Researcher 自定义 retriever 提供 AIRadar 内部资源。
- 深研前允许选择“仅使用已审核资源”或“允许扩展搜索”。

**退出验收：**

- 静态页面仍默认使用轻量抓取，不强制启动浏览器。
- 动态抓取具有页面数、字节数、深度、超时和域名限制。
- 内部资源可作为深研优先证据，且权限边界清晰。
- 敏感证据不会被默认同步到外部归档服务。

### 7.5 V1.3：学习闭环版

**功能范围：**

- 将学习卡和深研报告转为可编辑学习路径。
- 学习节点支持未学习、学习中、已学习、已掌握等状态。
- 生成练习、开放题、测验和复习任务。
- 保存笔记、问答和报告摘要。
- 深研计划可先审核、修改再执行。
- 使用类型化数据渲染学习图，不执行模型生成的原始 HTML/JavaScript。
- 借鉴 STORM 的多视角提问，借鉴 DeepTutor 的掌握度、测评和复习机制。

**退出验收：**

- 学习路径可编辑，进度可恢复。
- 练习结果能影响下一步学习建议。
- 所有学习节点仍可回到原始资源和证据。
- 不受支持的图形或内容类型安全降级，不执行不可信代码。

### 7.6 V2.0：生产与生态版

**功能范围：**

- PostgreSQL、Redis + Dramatiq、数据库备份与恢复演练。
- 开放注册、工作区、组织权限和更完整的多用户协作。
- Nginx + Certbot HTTPS、统一入口、限流和安全响应头。
- OpenTelemetry、指标、告警和成本看板。
- 实体/主题订阅、更新追踪和通知。
- 第三方资源 Provider、信源和报告导出插件。
- 可选 Ollama 本地模型和模型路由。

**退出验收：**

- 多用户数据隔离通过自动化测试。
- 服务重启后任务可恢复，备份可实际还原。
- 内部搜索、深研、数据库不对公网暴露。
- 第三方插件无授权不得访问内部网络或敏感数据。

---

## 8. 功能需求清单

### 8.1 采集与标准化

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| SRC-001 | V1.0 | 复用 TrendRadar 热榜、RSS 和定时搜索能力 | 按登记清单接入首版信源，至少两类官方源和两类社区/新闻源可运行 |
| SRC-002 | V1.0 | 统一 Item 字段、原始/展示标题与摘要、语言、URL、时间、来源、标签和分类评分 | 不同来源进入同一 Pydantic 数据契约，原始内容不被生成内容覆盖 |
| SRC-003 | V1.0 | 信源标记来源级别和 AI 相关配置 | 配置可修改，无需改业务代码 |
| SRC-004 | V1.0 | 单信源失败隔离和错误记录 | 不影响其他信源，错误及最后成功同步时间可追踪 |
| SRC-005 | V1.2 | RSSHub 作为可选采集 sidecar | 通过内部 URL 配置接入，不修改 TrendRadar 核心 |
| SRC-006 | V2.0 | 第三方信源插件 | 插件有独立契约和测试 |
| SRC-007 | V1.0 | TrendRadar 保留原有去重职责，AIRadar 按来源外部 ID 和 Canonical URL 做精确去重与幂等投影 | 重复同步不新增 Item；标题相似但标识不同的报道不自动合并 |
| SRC-008 | V1.0 | 保存 Item 内容哈希、多来源和首次/最近发现时间，处理上游内容更新 | 更新不覆盖历史学习结果；相关学习卡和研究结果显示“来源已更新”，显式操作后生成新版本 |
| SRC-009 | V1.0 | 登记首版信源并保存同步游标、最后成功时间和最后错误 | 重启后可增量同步，失败可有限重试和补拉；缺失发布时间保持为空，不用采集时间伪装 |

首版信源基线为 GitHub Releases（选定的 AI 仓库）、arXiv、Hacker News 和一个可访问的 AI 新闻媒体 RSS。V0.1 验证可用性后，在 `deploy/sources.example.yaml` 登记具体仓库、查询、URL、语言和来源级别；替换信源时须保持来源类别覆盖并记录原因，不要求为此修改 TrendRadar 核心。

### 8.2 资讯展示

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| FEED-001 | V1.0 | 列表支持分页、来源、时间、标签、评分和关键词筛选 | 默认使用上游热度分；启用 AI 相关分后单独筛选，结果稳定，空结果状态明确 |
| FEED-002 | V1.0 | 详情展示原始链接、原始/展示摘要、语言、实体、学习卡和研究入口 | 官方事实与社区观点可区分，页面不自动生成深研任务 |
| FEED-003 | V1.1 | 展示资源健康与人工确认状态 | 状态与后端数据一致 |
| FEED-004 | V2.0 | 实体/主题订阅和更新通知 | 同一事件更新可追踪 |
| FEED-005 | V1.0 | 中文展示标题/摘要按需生成并全局缓存，保留原文 | 未查看不生成，重复查看复用；不改变实体名、版本号、数字和日期，失败回退原文并显示翻译状态 |

`upstream_hot_score` 表示上游热度，`ai_relevance_score` 表示可配置的 AI 相关性；V1.0 不强制启用 LLM 评分，未启用时该字段为空，不以热度分冒充相关分。生成摘要只能压缩已有内容，不补充原文没有的事实。

### 8.3 实体识别

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| ENT-001 | V0.1 | 规则优先提取 GitHub、HF、arXiv、官网和版本标识 | 明确 ID 优先于模型猜测 |
| ENT-002 | V0.1 | 规则不足时使用 LLM 生成结构化实体候选 | 输出通过 Schema 校验，失败可降级 |
| ENT-003 | V1.0 | 保存稳定实体类型、规范键和别名；版本保存在资讯/资源关联上 | 同一实体跨版本复用，不同版本可独立匹配资源，一个资源可关联多个实体 |
| ENT-004 | V1.1 | 支持人工合并、纠正和锁定实体关系 | 自动任务不覆盖人工结果 |

### 8.4 资源发现与关联

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| RES-001 | V0.1 | 支持官方文档、论文、源码、Demo | 每个结果有类型和原始 URL |
| RES-002 | V1.0 | 接入 GitHub、arXiv/OpenAlex、HF 与 SearXNG Provider | 任一 Provider 失败可降级 |
| RES-003 | V1.0 | URL 规范化、去重、正文抓取和内容哈希 | 同一规范 URL 不重复入库，公共抓取内容保存为 Resource Evidence |
| RES-004 | V1.0 | 按权威性、实体/版本匹配、类型、可访问性排序 | 保存排序分数与基础理由码 |
| RES-005 | V1.0 | 持久化实体资源关系、Item 资源关系、对应证据、置信度和人工标记 | 链接可从学习卡独立维护，公共资源证据不包含用户私有上下文 |
| RES-006 | V1.1 | 增加教程、视频和社区讨论 | 与官方资源分组展示 |
| RES-007 | V1.1 | Lychee 定期健康检查 | 状态含 unknown/healthy/degraded/broken |
| RES-008 | V1.1 | 检查语义漂移和版本不匹配 | 可疑资源进入待复核状态 |
| RES-009 | V1.2 | Crawl4AI 动态抓取适配 | 只处理静态管线失败或明确需要渲染的页面 |

### 8.5 学习卡

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| LRN-001 | V0.1 | 用户点击后按需生成，不在采集时全量生成 | 未点击不产生对应调用 |
| LRN-002 | V1.0 | 输出目标、先修、步骤、实践、资源和推荐深研问题 | 内容围绕当前 Item，不是通用模板 |
| LRN-003 | V1.0 | 模型只能引用资源 ID，不直接生成外部 URL | 所有展示 URL 来自资源表 |
| LRN-004 | V1.0 | 按 Item 内容、用户配置和生成器版本缓存 | 重复点击复用，Item 更新后旧卡保留并标记来源已更新，显式重生成才新建版本 |
| LRN-005 | V1.3 | 根据用户背景和目标调整路径 | 修改背景后差异可解释 |
| LRN-006 | V1.3 | 学习卡转学习路径、笔记和练习 | 原始资源关系保持完整 |
| LRN-007 | V1.0 | 区分无可靠资源、实体未确认和 Provider 暂时失败 | 对应分类为空并显示原因，学习卡可部分完成，不使用无关资源补齐或伪造全部成功 |

### 8.6 深度研究

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| RSC-001 | V0.1 | 通过统一 ResearchProvider 调用 GPT Researcher | 业务代码不直接依赖其内部包结构 |
| RSC-002 | V1.0 | 点击后创建异步任务并立即返回任务 ID | 页面无需等待研究完成 |
| RSC-003 | V1.0 | 展示状态、阶段事件、错误和结果 | 刷新页面后可恢复状态 |
| RSC-004 | V1.0 | 支持协作式取消、失败重试和幂等 | 失败重试沿用原任务并增加 attempt，不另建有效任务；显式重新研究才新建版本；上游不可取消时明确标记 |
| RSC-005 | V1.0 | 配置页面数、搜索数、模型、Token、可选估算费用和时长预算 | 超预算按策略停止或降级，未配置价格时不伪报费用 |
| RSC-006 | V1.2 | 通过 MCP/自定义 retriever 使用内部资源 | 内部证据与外部结果可区分 |
| RSC-007 | V1.3 | 研究计划审核与编辑 | 审核前后版本可追踪 |
| RSC-008 | V1.0 | 报告至少导出 Markdown | 导出内容保留可点击引用 |

### 8.7 证据与报告

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| EVD-001 | V0.1 | 按用途保存公共资源证据或用户研究证据，记录 URL、标题、正文路径、摘录、哈希和抓取时间 | Resource Evidence 不绑定用户；Research Evidence 通过 job_id 继承用户归属，均可复查 |
| EVD-002 | V1.0 | 报告引用只能映射到 Research Evidence，并记录结论、证据摘录及双方位置 | 引用目标存在，摘录能在对应内容哈希的证据中定位；Research Evidence 可复用公共资源快照，报告不得绕过证据记录直接绑定 URL |
| EVD-003 | V1.0 | 对不确定、不一致或多来源冲突内容显式标记 | 不把模型推断写成已确认事实，不静默选择冲突来源之一 |
| EVD-004 | V1.2 | 可选 ArchiveBox 快照 | 快照与对应证据双向可定位 |
| EVD-005 | V1.0 | 标记搜索不足、Provider 失败或预算耗尽导致的不完整结果 | 页面和报告明确显示缺失范围，不将部分结果标为完整成功 |

### 8.8 学习与运营扩展

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| LNP-001 | V1.3 | 可编辑学习路径与节点依赖 | 支持保存和恢复 |
| LNP-002 | V1.3 | 掌握度、测评和复习 | 学习结果影响后续建议 |
| LNP-003 | V1.3 | 类型化安全可视化 | 不执行模型生成的脚本 |
| OPS-001 | V1.0 | 健康检查、结构化日志和关联 ID | 可定位单次任务链路 |
| OPS-002 | V1.0 | Docker Compose 和 .env.example | 新环境可按文档启动 |
| OPS-003 | V1.1 | 成本、失败率和资源质量看板 | 可比较版本变化 |
| OPS-004 | V2.0 | PostgreSQL、Redis、组织权限和 HTTPS | 满足生产部署检查表 |
| OPS-005 | V1.0 | Restic 每日备份到 S3-compatible 对象存储 | 保留 7 个日备份和 4 个周备份，恢复演练通过 |
| OPS-006 | V1.0 | Nginx HTTP 入口和内部网络隔离 | 仅 80 端口对公网开放，内部 Provider 无公网端口 |
| OPS-007 | V1.0 | 提供部署 Preflight 检查清单或脚本 | 检查 DNS/必要外部服务、端口、Compose、磁盘、内存和时间同步；阻断项失败时给出明确结果 |

### 8.9 账号、配额与用户隔离

| 需求 ID | 版本 | 需求 | 验收摘要 |
|---|---|---|---|
| ACC-001 | V1.0 | 初始化唯一 `admin`，不开放注册 | 初始密码通过一次性管理命令设置，不出现在日志和仓库 |
| ACC-002 | V1.0 | 管理员创建、停用账号和重置密码 | 停用后既有会话失效，普通用户不能执行管理操作 |
| ACC-003 | V1.0 | Argon2id 密码哈希和服务端会话 | Cookie 设置 HttpOnly、SameSite=Lax；HTTP 内测可关闭 Secure，HTTPS 后强制开启 |
| ACC-004 | V1.0 | 私有学习数据服务端隔离 | 列表、详情、导出和证据访问均校验所有者，ID 猜测不能越权 |
| ACC-005 | V1.0 | 普通用户每日 5 次学习卡、1 次深研 | 同一用户超限返回稳定错误码，管理员可调整 |
| ACC-006 | V1.0 | 普通用户全局每日 5 次深研 | 并发请求下配额判断原子执行，第 6 次被拒绝 |
| ACC-007 | V1.0 | 唯一 `admin` 不受每日次数限制 | 管理员仍受单任务技术安全预算和全局运行并发保护 |
| ACC-008 | V1.0 | 配额按 `Asia/Shanghai` 每日重置 | 缓存命中不扣配额；无效请求不扣；进入外部计费调用后失败仍计数；同一任务重试不重复占用每日次数，但外部用量累计受任务预算限制；显式重新研究重新计数 |
| ACC-009 | V1.0 | 登录限流和变更请求 CSRF 防护 | 暴力尝试受限，跨站请求不能操作用户数据 |

---

## 9. 目标技术架构

### 9.1 组件职责

```text
少量命名用户（HTTP 内测）
  ↓
Nginx
  ├─ React 静态站点
  ├─ /api/ 反向代理
  └─ 请求限制、安全响应头、访问日志
       ↓
AIRadar API / 单 Worker
  ├─ 登录、会话、用户隔离和配额
  ├─ Item 投影与实体识别
  ├─ Resource Graph 与 Learning Card
  ├─ Research Job 与 Evidence
  └─ Provider 适配、缓存、预算、健康检查
       ↑
TrendRadar
  └─ 采集、原有去重/筛选、定时任务（只读同步到 AIRadar）

内部/外部 Provider
  ├─ SearXNG：通用搜索
  ├─ GitHub/arXiv/OpenAlex/HF：专用资源 API
  ├─ HTTPX/Trafilatura：静态抓取
  ├─ GPT Researcher：深度研究
  ├─ 云端 OpenAI-compatible API：快模型与研究模型
  ├─ Crawl4AI：可选动态抓取
  └─ Lychee/ArchiveBox：可选链接检查与证据快照

持久化与备份
  ├─ SQLite：全局数据、用户数据和任务状态
  ├─ 文件目录：证据、缓存和报告
  └─ Restic → S3-compatible 对象存储：每日加密异地备份
```

### 9.2 推荐目录

```text
AIRadar/
├─ trendradar/                 # 上游底座，控制修改范围
├─ airadar/
│  ├─ api/                    # FastAPI 路由与请求响应
│  ├─ core/                   # 配置、日志、通用错误
│  ├─ learning/               # 学习卡，后续学习路径
│  ├─ resources/              # 实体、资源、排序和健康
│  ├─ research/               # 研究编排与状态机
│  ├─ providers/              # Search/Fetch/Research/LLM 适配器
│  ├─ storage/                # ORM、Repository、文件证据
│  └─ worker/                 # 异步任务与定时任务
├─ web/                       # React + TypeScript
├─ deploy/                    # Compose、Nginx、SearXNG、Restic 配置
├─ migrations/                # Alembic 迁移
├─ tests/                     # 单元、契约、集成和 E2E
└─ data/                      # 本地运行数据，不提交 Git
```

### 9.3 上游修改约束

- 优先通过同步任务、只读视图或 AIRadar Item 投影对接 TrendRadar。
- 不直接在上游核心表随意增加 AIRadar 字段。
- 必须修改上游时，集中记录修改文件和原因，便于合并上游更新。
- AIRadar 新表、新任务和新 API 与上游逻辑隔离。

---

## 10. Provider 契约

所有 Provider 使用 Pydantic 请求/响应模型；业务层不得直接读取某个厂商的原始响应。

### 10.1 SearchProvider

```python
class SearchProvider(Protocol):
    async def search(self, request: SearchRequest) -> list[SearchResult]: ...
```

`SearchRequest` 至少包含：查询、资源类型、实体、版本、时间范围、域名限制、数量上限。

`SearchResult` 至少包含：标题、URL、摘要、来源、搜索引擎、原始时间和 Provider 名称。

### 10.2 FetchProvider

```python
class FetchProvider(Protocol):
    async def fetch(self, request: FetchRequest) -> FetchedDocument: ...
```

必须支持：超时、最大字节数、重定向复检、规范 URL、正文、内容哈希和失败原因。

默认顺序：专用 API/静态 HTTP → Trafilatura → 可选 Crawl4AI。

### 10.3 ResearchProvider

```python
class ResearchProvider(Protocol):
    async def start(self, request: ResearchRequest) -> ResearchHandle: ...
    async def get_status(self, handle: ResearchHandle) -> ResearchStatus: ...
    async def cancel(self, handle: ResearchHandle) -> CancelResult: ...
```

若上游不支持真正取消，AIRadar 应停止后续本地处理并记录 `upstream_not_cancellable`，不得伪装为上游已停止。

### 10.4 LLMProvider

```python
class LLMProvider(Protocol):
    async def generate_structured(self, request: StructuredRequest) -> StructuredResult: ...
```

用于实体候选、学习卡、资源排序和语义校验。输出必须通过 Schema；失败采用有限重试或明确降级。

首版统一接入云端 OpenAI-compatible API，至少分离 `LLM_FAST_MODEL` 和 `LLM_RESEARCH_MODEL`。业务层只使用统一请求/响应模型，不读取厂商专用字段。网络错误、429 和 5xx 采用有限退避重试；结构化输出最多进行一次修复重试，仍失败则明确失败。

调用日志记录 Provider、模型、请求 ID、耗时、Token 和错误类型，不记录 API Key，默认不记录完整提示词。Token 和调用次数是硬预算；只有配置模型价格后才展示估算费用，未配置价格时不得伪报实际费用。

厂商确定前必须用真实 API 完成小预算能力验收：中文、结构化 JSON、长上下文、限流、Token 统计，以及研究模型与 GPT Researcher 的兼容性。首版不要求 Embedding，不引入向量数据库。

---

## 11. 数据设计要求

### 11.1 核心表

| 表 | 关键字段 | 说明 |
|---|---|---|
| users | id、username、password_hash、role、status、created_at | 命名账号；V1.0 仅允许唯一 `admin` 角色 |
| sessions | id、user_id、token_hash、expires_at、last_seen_at、revoked_at | 可注销、可过期的服务端会话，不保存明文 Token |
| quota_policies | id、subject_type、subject_id、metric、daily_limit、updated_by、updated_at | 用户或全局配额策略；subject_type 为 user/global，管理员可调整 |
| usage_counters | subject_type、subject_id、usage_date、metric、reserved_count、completed_count | 用户或全局的原子配额预占与统计，日期按 Asia/Shanghai 计算 |
| items | id、title、original_title、summary、original_summary、language、translation_status、url、canonical_url、source、published_at、upstream_hot_score、ai_relevance_score、tags、content_hash、upstream_version、first_seen_at、last_seen_at、updated_at | 全局共享的资讯投影；title/summary 为展示字段，原始字段不被覆盖 |
| item_sources | item_id、source、external_item_id、source_url、first_seen_at、last_seen_at | 同一 Item 的来源记录；items.source 为展示用主要来源 |
| source_sync_state | source_id、cursor、last_success_at、last_error、updated_at | 各信源独立的增量同步位置与健康状态 |
| entities | id、type、canonical_key、name、aliases_json、metadata_json | 全局共享的稳定实体，不因版本变化重复创建 |
| item_entities | item_id、entity_id、release_version、confidence、extraction_method、manual_override | 资讯与实体关系，版本属于本次资讯提及 |
| resources | id、kind、title、url、canonical_url、source_tier、health_status、last_checked_at | 全局可复用资源主数据，不限制只能属于一个实体 |
| entity_resources | resource_id、entity_id、release_version、relation、confidence、resource_evidence_id、manual_override | 多实体资源关系及版本匹配，不另建复杂 Release 体系 |
| resource_links | resource_id、item_id、relation、confidence、resource_evidence_id、manual_override | 资讯与资源的可维护关系 |
| learning_cards | id、user_id、item_id、item_content_hash、profile_hash、status、goals_json、prerequisites_json、steps_json、resource_ids_json、generator_version、resource_snapshot_version、idempotency_key、error、created_at、updated_at | 用户私有学习卡、生成状态及缓存版本；Item 更新后旧卡保留 |
| research_jobs | id、user_id、item_id、item_content_hash、card_id、question、mode、status、budget_json、resolved_config_hash、provider、provider_job_id、idempotency_key、lease_owner、lease_expires_at、heartbeat_at、attempt、error | 用户私有异步研究任务、解析后配置与恢复租约 |
| task_events | id、user_id、job_id、stage、status、input_version、output_path、error、created_at | 用户任务阶段事件与检查点 |
| resource_evidence | id、url、canonical_url、title、content_path、content_hash、quote、fetched_at | 公共资源发现/抓取证据，不绑定用户，不保存用户问题等私有上下文 |
| research_evidence | id、job_id、resource_evidence_id、url、canonical_url、title、content_path、content_hash、quote、source_type、fetched_at | 用户深研证据，通过 job_id 继承用户归属；可引用公共资源证据 |
| research_reports | id、user_id、job_id、content_markdown、outline_json、status、completeness_status、limitations_json、created_at | 用户私有报告主记录及缺失范围说明 |
| report_citations | report_id、research_evidence_id、claim_text、claim_position_json、evidence_position_json | 结论与研究证据摘录的位置映射，继承报告归属 |

### 11.2 后续学习表

`learning_paths`、`learning_nodes`、`learning_progress`、`assessment_attempts`、`notes`、`review_tasks`。

### 11.3 数据约束

- `canonical_key`、`canonical_url` 和 `idempotency_key` 按业务需要建立唯一约束；`item_sources` 以 `source + external_item_id` 唯一，私有任务的幂等唯一键必须包含 `user_id`。
- `learning_cards`、`research_jobs`、`research_reports`、`task_events` 必须带 `user_id` 并建立所有者索引；`research_evidence` 通过任务校验归属；Repository 默认强制所有者条件，管理查询必须显式标识。
- `resource_evidence` 仅保存公共资源及其抓取内容，不保存用户问题、学习配置或私有提示词；报告引用必须通过当前用户任务的 `research_evidence`，不得跨任务借用私有证据。
- Item 内容哈希变化时只更新共享资讯及来源状态，不覆盖历史学习卡、任务和报告；旧结果显示来源已更新，新生成使用新内容哈希。
- 配额策略以 `subject_type + subject_id + metric` 唯一；使用计数以 `subject_type + subject_id + usage_date + metric` 唯一。全局深研计数只统计普通用户，admin 不写入该全局计数。
- 配额预占、任务接受和计数更新必须在同一数据库事务中完成，避免并发请求绕过限制。
- JSON 字段必须有对应 Schema 和版本，不能作为无约束数据垃圾桶。
- 所有时间保存为带时区时间；展示层负责本地化，配额日默认按 Asia/Shanghai 划分。
- 删除资源或快照前检查报告引用，历史证据默认保留。
- 数据库迁移需同时验证全新安装和从上一版本升级。

---

## 12. API 初步契约

| 方法 | 路径 | 版本 | 用途 |
|---|---|---|---|
| POST | `/api/v1/auth/login` | V1.0 | 登录并建立服务端会话 |
| POST | `/api/v1/auth/logout` | V1.0 | 注销当前会话 |
| GET | `/api/v1/auth/me` | V1.0 | 获取当前账号与配额摘要 |
| GET | `/api/v1/admin/users` | V1.0 | 管理员查看账号 |
| POST | `/api/v1/admin/users` | V1.0 | 管理员创建命名账号 |
| PATCH | `/api/v1/admin/users/{user_id}` | V1.0 | 停用账号、重置密码或调整配额 |
| GET | `/api/v1/items` | V1.0 | 分页与筛选资讯，要求登录 |
| GET | `/api/v1/items/{item_id}` | V1.0 | 资讯详情、实体和资源摘要 |
| POST | `/api/v1/items/{item_id}/learning-card` | V0.1 | 创建或复用学习卡 |
| GET | `/api/v1/learning-cards/{card_id}` | V0.1 | 查询学习卡状态和内容 |
| POST | `/api/v1/items/{item_id}/research` | V0.1 | 创建或复用深研任务 |
| GET | `/api/v1/research-jobs/{job_id}` | V0.1 | 查询任务状态与阶段事件 |
| POST | `/api/v1/research-jobs/{job_id}/cancel` | V1.0 | 协作式取消 |
| POST | `/api/v1/research-jobs/{job_id}/retry` | V1.0 | 重试失败任务，沿用原任务并增加 attempt |
| GET | `/api/v1/research-jobs/{job_id}/report` | V1.0 | 获取研究报告与引用 |
| GET | `/api/v1/research-jobs/{job_id}/report/export` | V1.0 | 导出保留可点击引用的 Markdown |
| POST | `/api/v1/resources/{resource_id}/feedback` | V1.1 | 报错、取消关联或人工锁定 |
| GET | `/api/health` | V0.1 | 服务健康检查 |

除登录和健康检查外，V1.0 API 均要求有效会话；管理员接口还要求唯一 `admin`。私有对象的读取、导出、取消和重试均在服务端校验所有者。

学习卡和深研创建接口默认复用幂等结果，均支持可选 `force_new`；只有用户显式选择重新生成/重新研究时才传 `true` 并创建新版本。失败重试使用专用 retry 接口，不与显式重新研究混用。

### 12.1 创建深研任务输入

至少支持：

- `question`：用户问题；为空时使用学习卡推荐问题。
- `learning_card_id`：可选，关联已有学习卡。
- `mode`：`standard` 或 `deep`。
- `use_approved_resources_only`：V1.2。
- `budget`：可选覆盖默认页面、搜索、Token、估算费用和时长上限；估算费用仅在已配置模型价格时可用。
- `force_new`：默认 `false`；仅在用户显式重新研究时为 `true`。

`question` 为空时先解析为学习卡推荐问题，再进行规范化和幂等计算。`resolved_config_hash` 至少覆盖 Provider、模型、生成器版本、预算和资源使用模式，避免配置变化后错误复用旧结果。

### 12.2 通用错误

使用稳定错误码，例如：`AUTH_REQUIRED`、`FORBIDDEN`、`ACCOUNT_DISABLED`、`QUOTA_EXCEEDED`、`ITEM_NOT_FOUND`、`RESOURCE_NOT_FOUND`、`UPSTREAM_TIMEOUT`、`UPSTREAM_RATE_LIMITED`、`LLM_SCHEMA_FAILED`、`JOB_CANCELLED`、`BUDGET_EXCEEDED`、`EVIDENCE_MISSING`。私有对象越权时统一返回 `RESOURCE_NOT_FOUND`，避免泄露对象是否存在。

错误响应不得泄露 API Key、Cookie、内部路径或完整敏感上游响应。

---

## 13. 状态机、缓存与幂等

### 13.1 学习卡状态

```text
IDLE → RESOLVING → SEARCHING → FETCHING → RANKING → GENERATING → READY
                                                            └→ FAILED
```

前端展示阶段状态；不得让页面无反馈等待。

### 13.2 深研状态

```text
QUEUED → PLANNING → SEARCHING → EXTRACTING → VERIFYING → WRITING → SUCCEEDED
   │         │          │            │            │          └→ FAILED
   └─────────┴──────────┴────────────┴────────────┴──────────→ CANCELLED
```

- 每个阶段记录开始、结束、输入版本、输出位置和错误。
- Worker 重启后从最近有效检查点恢复，或将任务明确标记为可重试失败。
- 取消采用检查点协作式停止。

### 13.3 幂等键

学习卡建议基于：

`user_id + item_id + item_content_hash + profile_hash + generator_version + resource_snapshot_version`

深研任务建议基于：

`user_id + item_id + item_content_hash + normalized_resolved_question + mode + learning_card_id + resource_snapshot_version + resolved_config_hash`

用户显式选择“重新生成/重新研究”时通过 `force_new=true` 创建新版本，而不是覆盖旧结果。普通重复提交返回当前同键结果；同键任务已失败时返回原失败任务并引导重试，已取消时需显式重新研究。失败重试沿用原任务并增加 `attempt`，同一任务最多占用一次每日配额，各次外部调用的 Token、费用和时长累计受任务预算限制。

幂等复用不重复扣配额；配额在任务被接受时原子预占，未进入任何外部计费调用的任务返还预占，已进入外部计费调用后即使失败也计入当日使用量。

V1.0 每用户最多 1 个运行中的深研任务，全局默认 1 个，完成内存和成本验证后可调至 2；学习卡可少量并行。`admin` 不受每日次数限制，但仍受单任务技术安全预算和全局运行并发保护。

### 13.4 缓存

- 缓存搜索结果、抓取正文、中文展示摘要、学习卡和深研结果。
- 缓存记录创建时间、有效期、Provider、配置版本和命中次数；中文摘要键至少包含 `item_content_hash` 和生成器版本。
- 上游失败不得缓存为永久空结果；Item 更新后旧学习结果保留并标记来源已更新，不伪装为最新内容。
- 资讯、实体、公共资源、公共搜索结果和不包含用户上下文的中文摘要可全局共享；学习卡、深研结果及任何涉及用户私密数据的缓存必须按用户隔离。

---

## 14. 非功能、安全与合规要求

### 14.1 可靠性

- 所有外部请求具备超时、有限重试、退避和并发上限。
- 信源、Provider、模型和深研失败相互隔离。
- 禁止以空结果、假报告或默认文本伪装成功。
- 任务、事件、错误和重试次数可查询。

### 14.2 性能与成本

- 列表接口必须分页，资源与报告内容按需要加载。
- 学习和深研仅在用户触发后执行；中文展示摘要仅对实际查看的 Item 按需生成并全局缓存，不随采集全量翻译。
- 快模型用于分类、提取、展示摘要和学习卡；强模型用于研究与写作。
- 设置每任务搜索数、页面数、Token 和总时长硬预算；估算费用仅在配置模型价格后展示和限制。
- 普通用户执行每日个人与全局配额，`admin` 仅豁免每日次数，不豁免技术安全预算。
- 浏览器抓取不得成为静态页面的默认路径。

### 14.3 SSRF 与抓取安全

- 仅允许 `http/https`，默认阻断 loopback、私网、链路本地和云元数据地址。
- DNS 解析后和每次重定向后都重新校验目标地址。
- 内部 RSSHub 等地址使用显式主机白名单。
- 限制响应大小、下载时间、内容类型、页面数和抓取深度。
- 不绕过登录、付费墙、验证码或站点访问控制。

### 14.4 Web 与内容安全

- Markdown 渲染必须消毒，禁止不可信原始 HTML、脚本和事件属性。
- 学习可视化只接受类型化 JSON，由受控前端组件渲染。
- 深研网页内容视为不可信输入，防止其中的提示词诱导系统泄密或执行工具。
- API 启用请求大小限制、限流和服务端认证授权；Cookie 会话的变更请求必须具备 CSRF 防护。
- 密码使用 Argon2id 哈希，会话只保存 Token 哈希；停用账号后立即撤销既有会话。
- HTTP 内测不得存储敏感资料，用户不得复用其他网站密码；具备固定 IP 时在 Nginx 配置访问白名单。

### 14.5 密钥与部署安全

- 密钥通过环境变量或密钥管理提供，不提交 Git、不写入镜像、不进入日志。
- V1.0 仅公开 Nginx HTTP 80 端口，定位为受限内测；HTTP 无法防止密码、会话和内容被窃听或篡改，扩大用户范围前必须启用 HTTPS。
- HTTP 模式不启用 HSTS；会话 Cookie 的 Secure 可配置为 false，启用 HTTPS 后必须改为 true。
- SearXNG、GPT Researcher、Crawl4AI、数据库和 Redis 不直接暴露公网。
- 容器尽量使用非 root 用户，配置重启策略、日志轮转和数据目录权限。
- 每日使用 SQLite 一致性备份机制备份数据库，并备份证据与报告；禁止在 WAL 写入期间直接复制数据库文件作为可靠备份。
- 使用 Restic 加密上传到 S3-compatible 对象存储，默认保留 7 个日备份和 4 个周备份；备份失败必须可见，V1.0 验收完成一次恢复演练。
- 磁盘使用率达到 80% 时告警；缓存可清理，历史报告引用的证据不得自动删除。

### 14.6 内容与许可证

- 优先保存摘要、证据摘录和原始链接，全文使用遵守来源条款。
- 尊重 robots、访问频率、版权和来源署名要求。
- TrendRadar 为 GPL-3.0；RSSHub、SearXNG 为 AGPL-3.0，优先独立服务接入。
- GPT Researcher、DeepTutor、Crawl4AI 等按其许可证和 NOTICE/归属要求使用。
- 对外分发或商业化前进行完整依赖许可证审查。

---

## 15. 技术栈与名词简释

| 技术 | 一句话说明 | 使用阶段 |
|---|---|---|
| TrendRadar | 提供多平台热榜、RSS、搜索、筛选、存储和推送基础 | V0.1/V1.0 |
| RSSHub | 将大量网站转换为 RSS 的路由服务 | V1.2 |
| FastAPI | Python 异步 Web/API 框架 | V0.1 |
| Pydantic | 对 API、配置和模型结构化输出进行数据校验 | V0.1 |
| HTTPX | Python HTTP 客户端，用于 API 与静态网页请求 | V0.1 |
| Trafilatura | 从静态网页提取正文和元数据 | V0.1 |
| PyMuPDF | 读取 PDF 文本和页面信息 | V1.0/V1.2 |
| SQLAlchemy | Python ORM，隔离具体数据库实现 | V1.0 |
| Alembic | 管理数据库结构版本和迁移 | V1.0 |
| SQLite | 无独立数据库进程的本地关系数据库 | V0.1/V1.0 |
| SQLite FTS5 | SQLite 自带全文检索能力 | V1.0 |
| PostgreSQL | 面向多人和生产环境的关系数据库 | V2.0 |
| React | 构建交互式 Web 界面 | V1.0 |
| TypeScript | 为前端提供类型约束 | V1.0 |
| Vite | 前端开发服务器和构建工具 | V1.0 |
| Tailwind CSS | 快速构建一致的前端样式 | V1.0 |
| pnpm | Node.js 包管理工具 | V1.0 |
| SearXNG | 自托管元搜索服务，聚合多个搜索来源 | V0.1 |
| BM25 | 无需向量数据库的文本相关性排序方法 | V1.0/V1.1 |
| GPT Researcher | 执行问题拆解、检索、上下文整理和带引用深研报告 | V0.1 |
| MCP | 以标准工具协议向研究 Agent 暴露内部资源 | V1.2 |
| Lychee | 批量检查 URL 状态、重定向和超时 | V1.1 |
| Crawl4AI | 浏览器渲染、动态抓取、Markdown 和结构化抽取 | V1.2 |
| ArchiveBox | 保存网页 HTML、PDF、截图和 WARC 快照 | V1.2 可选 |
| DeepTutor | 提供学习路径、掌握度、测评和复习实现参考 | V1.3 |
| STORM | 提供多视角提问、大纲先行和引用文章流程参考 | V1.3 |
| ConceptTree | 提供依赖图、学习进度和类型化教学图参考 | V1.3 |
| Redis | 缓存和分布式任务队列基础设施 | V2.0 |
| Dramatiq | Python 后台任务队列框架 | V2.0 |
| Nginx | HTTP 统一入口、React 静态站点和 API 反向代理 | V1.0 |
| Certbot | 后续 HTTPS 证书申请和自动续期 | V2.0 |
| Argon2id | 密码单向哈希，降低口令泄露风险 | V1.0 |
| Restic | 加密备份数据库、证据和报告到 S3-compatible 对象存储 | V1.0 |
| OpenTelemetry | 统一追踪请求、任务和外部调用链路 | V2.0 |
| Ollama | 本地运行兼容模型的可选方案 | V2.0 可选 |
| Docker Compose | 在单机启动和管理多个容器服务 | V0.1 |
| Pytest | Python 单元、集成和契约测试 | V0.1 |
| Vitest | React/TypeScript 前端单元测试 | V1.0 |
| Playwright | 浏览器端端到端流程测试 | V1.0 |

---

## 16. 本地开发与云服务器环境

### 16.1 推荐环境

| 场景 | 环境 |
|---|---|
| Windows 开发 | Windows 11 + WSL2 + Ubuntu 24.04 + Docker Desktop WSL2 backend |
| Linux 开发/服务器 | Ubuntu 24.04 LTS + Docker Engine + Docker Compose v2 |
| Python 本地开发 | Python 3.12 + uv；也可完全容器化 |
| 前端本地开发 | Node.js 22 LTS + pnpm；也可完全容器化 |
| 模型 | 初始使用云端 OpenAI-compatible API；本地模型后续可选 Ollama |

### 16.2 硬件建议

- V1.0 推荐：4 核 CPU、8GB 内存、80GB SSD、5–10Mbps、Ubuntu 24.04，使用云端模型。
- 极限起步：2 核 CPU、4GB 内存、60GB SSD，仅适合单用户或极低并发，需进一步限制任务与缓存。
- 现有 2C2G CentOS 7 服务器仅适合极简 V0.1，不作为 V1.0 内测主机。
- V1.0 默认每用户 1 个运行中深研、全局 1 个运行中深研；验证内存和成本后全局可调至 2。
- Crawl4AI、ArchiveBox 和本地模型按实际负载追加资源，不在 V1.0 常驻。
- 使用云端模型时无 GPU 强制要求。

### 16.3 首版 Compose 服务

```text
nginx                  # 唯一公网入口，提供 React 静态文件和 /api/ 反向代理
trendradar
airadar-api
airadar-worker         # V1.0 单 Worker
gpt-researcher
searxng
restic-backup          # 定时一次性备份任务，不作为常驻高负载服务
```

React 在构建阶段生成静态产物，不在云服务器常驻开发服务器。后续可选：`crawl4ai`、`postgres`、`redis`、`archivebox`、`ollama`。

### 16.4 运行数据目录

```text
data/sqlite/
data/evidence/
data/cache/
data/reports/
data/backups/          # 仅作上传前暂存，不替代异地备份
```

`data/` 必须加入 `.gitignore`。数据库、证据和报告纳入 Restic 异地备份；缓存默认不备份，可按保留策略清理。

### 16.5 环境变量基线

```dotenv
APP_ENV=staging
PUBLIC_BASE_URL=http://your-server-ip-or-domain
TZ=Asia/Shanghai
DATABASE_URL=sqlite:////data/sqlite/airadar.db
EVIDENCE_DIR=/data/evidence
CACHE_DIR=/data/cache
REPORT_DIR=/data/reports
SESSION_COOKIE_SECURE=false
SESSION_TTL_HOURS=168
SEARXNG_BASE_URL=http://searxng:8080
GPT_RESEARCHER_BASE_URL=http://gpt-researcher:8000
LLM_BASE_URL=
LLM_API_KEY=
LLM_FAST_MODEL=
LLM_RESEARCH_MODEL=
USER_DAILY_LEARNING_CARD_LIMIT=5
USER_DAILY_RESEARCH_LIMIT=1
GLOBAL_DAILY_RESEARCH_LIMIT=5
USER_RESEARCH_CONCURRENCY=1
GLOBAL_RESEARCH_CONCURRENCY=1
RESTIC_REPOSITORY=s3:https://your-s3-endpoint/your-bucket/airadar
RESTIC_PASSWORD=
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
GITHUB_TOKEN=
```

唯一 `admin` 通过一次性管理命令初始化，不在环境变量中保存初始密码。SearXNG 必须显式启用 JSON 输出。具体字段随实现更新，但变更需同步 `.env.example` 和部署文档；真实 `.env` 不提交仓库。

### 16.6 端口与暴露建议

| 服务 | 开发地址 | V1.0 云端内测暴露 |
|---|---|---|
| Nginx / AIRadar Web | `localhost:3000` 或容器构建产物 | 仅 HTTP 80 对公网开放 |
| AIRadar API | `localhost:8000/docs` | 仅通过 Nginx `/api/` 访问 |
| GPT Researcher | 可映射 `127.0.0.1:18001` 供开发调试 | 不直接暴露 |
| SearXNG | 可映射 `127.0.0.1:18080` 供开发调试 | 不直接暴露 |
| Crawl4AI | `127.0.0.1:11235`，后续可选 | 不直接暴露 |

### 16.7 部署 Preflight

V0.1/V1.0 安装和云端验收前执行检查清单或脚本，并保存结果：

- 检查受支持操作系统、CPU、内存、Swap、磁盘可用空间、目录写权限、时区和时间同步。
- 检查 Docker/Compose 可执行，以及 Nginx 目标端口未被占用。
- 检查 DNS 和 HTTPS 连通性：GitHub、arXiv、Hacker News、已配置新闻源、模型 API、镜像仓库及备份对象存储；Hugging Face 在启用对应 Provider 时检查。
- Docker/Compose、必要端口、数据目录、模型 API 或镜像获取失败且没有可用替代方案时，阻断部署或对应验收。
- 单一可选信源或 Hugging Face 不可用时，可停用对应配置并继续其他链路，但页面须显示部分资源不可用，不能解释为“没有资源”。
- 备份对象存储未通过检查时不判定备份验收通过；不得仅因服务进程启动就标记 Preflight 成功。

---

## 17. 测试与质量评估

### 17.1 自动化测试层次

| 类型 | 必测内容 |
|---|---|
| 单元测试 | URL 规范化、Item 精确去重与内容哈希、实体/版本规则、资源排序、幂等键、状态机、预算、配额、引用摘录定位 |
| Schema 测试 | LLM 学习卡、实体候选、摘要/翻译状态、Provider 响应和 API 错误契约 |
| 契约测试 | OpenAI-compatible 模型、SearXNG、GPT Researcher、GitHub/arXiv/HF、Crawl4AI 适配器 |
| 集成测试 | 登录 → Item → Entity → Resource → Learning Card → Research → Evidence，全程校验用户归属及公共/研究证据边界 |
| 授权测试 | 两用户列表、详情、导出、取消、重试和证据访问隔离，管理员权限与账号停用 |
| 配额测试 | 普通用户第 6 次学习卡、第 2 次深研、全局第 6 次深研、admin 豁免及并发原子性 |
| 故障测试 | 超时、限流、空结果、无效 JSON、进程重启、取消、重复点击 |
| 前端测试 | 登录、列表筛选、学习卡、任务进度、配额错误、报告引用跳转 |
| 部署测试 | Preflight、Compose 配置、Nginx HTTP、全新安装、上一版本升级、健康检查、Restic 备份恢复 |

### 17.2 外部服务测试规则

- 常规 CI 不依赖真实外部网络，使用固定响应夹具和本地假服务。
- 真实 API 测试单独标记、单独授权、限制频率，不提交密钥。
- 不使用“mock 永远成功”替代故障测试。
- GPT Researcher 等上游升级后必须运行契约测试和端到端样本。
- 云模型厂商确定前，以真实小预算请求验收结构化 JSON、中文、长上下文、限流、Token 统计和 GPT Researcher 兼容性；不得仅凭厂商宣传认定通过。

### 17.3 质量评测集

采用轻量分阶段评测，不在 V0.1/V1.0 建设独立评测平台：

- V0.1：建立至少 8 条人工种子样本，保存输入、人工期望、实际结果和错误说明。
- V1.0：对种子样本全量人工回归，结果纳入验收；重点阻断无资源编造、跨版本错链、引用不支持结论和证据越权。
- V1.1：扩展至至少 50 条人工标注资讯，使用结构化脚本比较两个版本。

样本覆盖：

- 模型、工具、Agent、论文，以及版本发布。
- 论文与代码同时存在、同名实体、改名、fork 和版本歧义。
- 无可靠教程或无 Demo、实体未确认和 Provider 暂时不可用。
- 非英文资讯、失效链接、重定向和语义漂移。
- 社区观点与官方事实冲突、上游内容更新。

首版记录以下简单指标和人工问题，不要求一次建全自动化评分：

- 实体输出准确率、漏识别数、版本错误数。
- 资源关联准确率、资源类型准确率、官方来源比例、坏链率和无资源识别率。
- 摘要事实错误数，以及翻译后实体名、版本号、数字和日期错误数。
- URL 可追溯率：可映射到实际 Provider/证据的 URL 数 ÷ 全部外部 URL 数，必须为 100%。
- 关键事实引用覆盖率：有引用的关键事实数 ÷ 全部关键事实数；引用支持率由人工判断证据摘录是否支持对应结论。
- 不完整结果正确标记数、无可靠资源时的编造数；编造数必须为 0。

---

## 18. AI 后续执行规范

### 18.1 开发任务输入模板

```text
任务 ID：
目标版本：
关联需求 ID：
任务目标：
输入与前置条件：
允许修改的模块：
需要新增的接口/表/配置：
验收条件：
需要补充的测试：
不得修改的范围：
回滚与兼容要求：
```

### 18.2 AI 实现约束

1. 只实现任务指定版本和需求 ID，不自动扩大到后续版本。
2. 修改前阅读本 PRD、相关上游文档和当前代码，不凭项目宣传猜测接口。
3. 外部能力必须通过 Provider 适配器，禁止业务层散落厂商专用调用。
4. 不直接修改 TrendRadar 核心来承载 AIRadar 学习/深研业务。
5. 新增数据字段必须包含 Schema、迁移、API 和必要测试。
6. 所有外部 URL 必须来自实际 Provider 结果或证据记录。
7. 不伪造搜索结果、深研进度、报告、测试通过状态或部署成功状态。
8. 常规测试不得依赖真实 API Key 或公网服务。
9. 新增配置同步更新 `.env.example`，新增接口同步更新 OpenAPI/文档。
10. 发现需求冲突时停止扩大修改，列出冲突需求 ID、影响和建议决策。
11. 未完成测试、迁移或存在未解决错误时，不得将任务标记为完成。
12. 交付说明必须列出实际修改文件、需求 ID、测试结果和剩余限制。

### 18.3 推荐实现顺序

1. 固定 TrendRadar、GPT Researcher 版本，验证 Item 只读同步、云模型 API 和深研接入契约。
2. 建立 Provider/领域模型、数据库迁移、Nginx HTTP、健康检查和唯一 admin 登录骨架。
3. 完成 TrendRadar Item 同步、资讯列表、筛选和详情。
4. 完成实体识别、资源搜索/抓取/排序和资源表。
5. 完成学习卡、用户隔离、缓存和普通用户配额。
6. 完成深研 Provider、单 Worker 状态机、证据、报告和引用校验。
7. 补齐账号管理、授权/配额并发测试、Restic 备份恢复和云端 E2E。
8. 质量、动态抓取、学习和生产能力按版本推进。

### 18.4 单个任务 Definition of Done

- 关联需求 ID 的验收条件全部满足。
- 代码、迁移、配置和文档一致。
- 单元/集成/契约测试按影响范围通过。
- 错误、超时、空结果和重复操作有明确行为。
- 无新增密钥泄露、SSRF、不可信脚本执行或越权问题。
- 实际运行结果与说明一致，无占位实现被声称为完成。

---

## 19. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| 上游 TrendRadar/GPT Researcher 接口变化 | 集成失效 | 固定版本、Provider 隔离、契约测试、记录上游 commit |
| 搜索引擎限流或封禁 | 学习资源发现失败 | 多 Provider、专用 API 优先、缓存、退避和备用服务 |
| 模型结构化输出不稳定 | 实体/学习卡失败 | Pydantic 校验、有限修正重试、规则兜底、明确失败 |
| 资源 URL 可访问但内容错误 | 学习误导 | 实体/版本/语义校验、人工纠正、来源分级 |
| 深研费用和时长失控 | 用户体验和成本问题 | 按需执行、个人/全局配额、预算、并发限制、缓存和检查点停止 |
| 云模型厂商尚未确定或兼容性不足 | 结构化生成和深研失败 | 统一 LLMProvider、真实小预算能力验收、固定可用模型后再扩大流量 |
| HTTP 内测被窃听或会话劫持 | 账号与学习内容泄露 | 仅小范围非敏感内测、登录限流、可选 IP 白名单、禁止密码复用，扩大范围前启用 HTTPS |
| 本地磁盘或备份失效 | 资讯、报告和证据丢失 | SQLite 一致性备份、Restic 异地加密备份、保留策略和恢复演练 |
| 动态抓取和网页正文含恶意指令 | 提示注入或 SSRF | 不可信内容隔离、工具白名单、网络限制、输入消毒 |
| 初始版范围膨胀 | 长期无法交付 | 严格执行版本边界，后续能力仅做预研 |
| 许可证不兼容或署名遗漏 | 分发风险 | sidecar 解耦、保留 NOTICE、发布前许可证审查 |
| 全文保存侵犯来源权益 | 合规风险 | 摘要/摘录优先、保留原文链接、遵守来源条款 |

---

## 20. 初始版最终验收清单

### 20.1 核心链路

- [ ] 唯一 admin 可初始化，管理员可创建和停用普通账号，不开放注册。
- [ ] 多源资讯可按首版信源清单采集、精确去重、分类评分和展示，多来源与最后同步时间可追踪。
- [ ] 重复同步和上游更新具有幂等行为，旧学习结果不被覆盖，并显示来源已更新。
- [ ] 详情页可查看原始来源、原始/展示摘要、语言和实体。
- [ ] 两个普通用户的学习卡、任务、报告和证据完全隔离。
- [ ] 点击学习后生成与当前资讯一致的学习卡。
- [ ] 学习卡资源分为官方文档、论文、源码、Demo，并可点击验证；无可靠资源时显示空分类及原因，不用无关 URL 补齐。
- [ ] 学习卡不存在无法追溯的外部 URL。
- [ ] 点击深研后创建异步任务，可查看进度、错误和不完整结果说明。
- [ ] 报告引用可回到 Research Evidence，摘录可定位，种子样本经人工复核支持对应结论。
- [ ] 重复点击、刷新、取消、失败重试、显式重新研究和 Worker 重启行为明确，配置变化不错误复用旧结果。
- [ ] 普通用户每日 5 次学习卡、1 次深研及全局每日 5 次深研在并发下准确执行，admin 豁免次数限制。

### 20.2 工程与运维

- [ ] 部署 Preflight 已检查 DNS/必要外部服务、端口、Compose、磁盘、内存和时间同步，阻断项均已通过。
- [ ] Docker Compose 可在 Windows WSL2 开发环境和 4C8G Ubuntu 24.04 云服务器按文档启动。
- [ ] Nginx HTTP 80 是唯一公网入口，API 通过 `/api/` 访问，未启用 HSTS。
- [ ] SQLite、证据和报告目录可持久化。
- [ ] Restic 每日加密备份到 S3-compatible 对象存储，并完成一次真实恢复演练。
- [ ] API、Worker、搜索和深研有健康检查与结构化日志，容器配置日志轮转。
- [ ] 常规测试不依赖公网和真实密钥，云模型真实验收单独限预算执行。
- [ ] `.env.example`、OpenAPI、部署说明和实际实现一致。
- [ ] 内部 Provider 不暴露公网，密钥不进入 Git/镜像/日志。
- [ ] 上游修改点、版本和许可证有记录。

### 20.3 明确留待后续

- [ ] 链接定期复检和语义漂移进入 V1.1。
- [ ] RSSHub、Crawl4AI、ArchiveBox 进入 V1.2。
- [ ] 学习路径、测评、笔记和复习进入 V1.3。
- [ ] 开放注册、组织权限、多人协作、PostgreSQL、Redis、HTTPS 和生产观测进入 V2.0。

---

## 附录 A：推荐的最小演示样本

选择一条包含以下信息的模型或开源工具发布资讯：

- 官方发布页。
- GitHub 仓库或 Hugging Face 页面。
- 明确版本号。
- 至少一篇文档或教程。
- 至少一个 Demo、源码示例或可执行步骤。
- 若干社区讨论，用于验证“事实与观点分离”。

演示必须完成：

```text
资讯详情
→ 实体和版本
→ 官方文档/论文/源码/Demo
→ 学习目标和实践任务
→ 推荐深研问题
→ 异步研究报告
→ 引用回到证据
```

该样本同时作为后续版本的回归测试入口。

## 附录 B：默认决策

除非后续用户明确修改，默认采用：

- V1.0 使用 4C8G、80GB SSD、Ubuntu 24.04 云服务器，面向 10 个以内命名账号进行 HTTP 小范围内测。
- Windows 开发使用 WSL2；服务器统一使用 Linux 和 Docker Compose。
- Nginx 提供 HTTP 统一入口；Certbot/HTTPS 后置到扩大用户范围前，V2.0 必须完成。
- 不开放注册，唯一 admin 管理账号；普通用户每日 5 次学习卡、1 次深研，全局每日 5 次深研，admin 豁免每日次数。
- 云端 OpenAI-compatible 模型优先，快模型与研究模型分离，厂商通过真实小预算验收后确定，本地模型不是初始依赖。
- SQLite + WAL 起步，单 Worker 写入，文件系统保存证据，不预置向量数据库。
- SearXNG 提供通用搜索，专用 API 提供高置信度资源。
- GPT Researcher 是唯一深研引擎，固定版本并通过 Provider 接入。
- Restic 每日加密备份数据库、证据和报告到 S3-compatible 对象存储，保留 7 个日备份和 4 个周备份。
- DeepTutor/STORM/ConceptTree 在 V1.3 前仅作参考，不部署完整应用。
- 学习卡与深研按需执行，所有高成本任务均可预算控制和缓存复用。
- V1.0 Item 只做精确去重、幂等更新和多来源保留，不做语义事件自动合并。
- 实体跨版本复用，版本保存在资讯/资源关联上；Resource Evidence 与 Research Evidence 分开管理。
- 中文展示摘要按需生成并全局缓存；V0.1 建立至少 8 条人工种子样本，V1.1 再扩展到至少 50 条。
- 云端安装和验收前必须执行部署 Preflight，可选信源失败可降级，但不得伪装成无资源或完整成功。
