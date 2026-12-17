# E-Commerce AI Skills (`ecommerce-ai-skills`)

一套面向**电商运营、消费品商业情报与内容合规场景**的开源 Agent Skills 插件包，遵循通用 `SKILL.md` + 确定性 Python 脚本规范，可直接接入 **Antigravity、Claude Code、Cursor、Codex、OpenSkills（skills.sh）** 等主流 AI 编程与智能体工具。

> **核心设计理念**：**代码算事实，模型做表达（Deterministic Code + LLM Synthesis）**。所有统计计数、去重、情感规则、广告法正则与价格核对均由零外部依赖的确定性 Python 脚本执行，杜绝大模型在商业简报与合规审核中编造数字或误杀误放。

---

## 包含的两个 Skill

### 1. `ecommerce-opinion-brief` — 电商评论清洗与商机/风险简报
- **适用场景**：分析自家商品或竞品在天猫/拼多多/小红书/抖音的评论文本、CSV 或 Excel（`.xlsx`），快速产出带原话溯源的《舆情与商机风险简报》。
- **核心能力**：
  - **多格式清洗与防误切**：支持纯文本、`昵称|评分|内容`、`5分 内容`、CSV/TSV、Excel（表头别名容错映射，缺“评论内容”列直接报错不瞎猜）；行首序号清洗保留“5分 包装破损”的真实评分；
  - **幂等去重 & 诚实审计**：按 `(商品, 正文)` SHA-1 去重，并如实报告总行数、去重数、少于 4 字的跳过行数；
  - **确定性情感与痛点聚类**：最长词优先 + 否定翻转（防止“不好”被“好”抵消）+ 星级否决，并单独标出“打 5 星但正文吐槽”的星文矛盾隐藏客诉；
  - **原话溯源**：每条风险维度与改进机会均附带原始行号 `[#行号]` 与原话引用。

### 2. `ad-compliance-gate` — 广告法极限词与价格事实合规门禁
- **适用场景**：小红书笔记、抖音口播稿或短视频分镜 JSON 在渲染/发布前的硬安检，支持 `copy`（纯文案）和 `storyboard`（分镜 JSON）双模式。
- **核心能力**：
  - **防假阳性（不误杀）**：用正则负向断言放行 `最大承重 150kg`、`最高功率`、`第一代`、`第一感觉` 等合法参数和序数词，精准拦死《广告法》第九条极限词（`全网最便宜`、`销量第一`、`顶级` 等）；
  - **防假阴性（不漏查）**：命中 `限时 / 立减 / 半价 / 秒杀` 等促销词时强制核验活动日期，并显式排除 `2.1 公斤`、`1.7 秒` 等计量单位，防止小数被误判为 `2月1日` 活动期导致漏报；
  - **价格强一致核对**：文案中出现的任何价格必须与商品事实 `facts` 一致，否则触发 `block` 级拦截（退出码 `2`）；
  - **分镜专项风控**：单镜 `< 0.8s` / 总时长 `> 60s` 硬拦截、`> 35s` 完播预警、静音警告、价格卡缺失领券条件拦截。

---

## 目录结构

```text
ecommerce-ai-skills/
├── plugin.json                                     # Antigravity / 通用插件清单
├── mcp_server.py                                   # MCP Server（stdio / HTTP 服务化双模式）
├── mcp_config.example.json                         # MCP 客户端/连接器配置示例
├── requirements-mcp.txt                            # 可选依赖（mcp>=1.2.0, openpyxl）
├── Dockerfile                                      # MCP 服务化容器部署文件
├── .claude-plugin/
│   ├── plugin.json                                 # Claude Code 插件清单
│   └── marketplace.json                            # Claude Code 个人市场索引
├── assets/logo.svg                                 # 256×256 SVG 图标
├── examples/
│   └── mcp_client_demo.py                          # MCP Client 全链路演示（握手/发现/调用/容错）
├── skills/
│   ├── ecommerce-opinion-brief/
│   │   ├── SKILL.md                                # Skill 触发与执行规范
│   │   ├── scripts/analyze_opinions.py             # 零依赖评论清洗与分析 CLI
│   │   ├── references/brief-template.md            # 标准化商业简报模板
│   │   └── examples/                               # 示例文本与 CSV 数据
│   └── ad-compliance-gate/
│       ├── SKILL.md                                # Skill 触发与执行规范
│       ├── scripts/check_compliance.py             # 零依赖合规门禁 CLI
│       ├── references/rules-guide.md               # 规则说明与改写对照
│       └── examples/                               # 示例文案与分镜 JSON
└── tests/
    ├── test_skills.py                              # Skill CLI 回归测试
    └── test_mcp.py                                 # MCP 服务端/客户端全链路测试
```

---

## 快速体验（命令行直接运行）

需要 **Python 3.9+**（除 `.xlsx` 读取需可选安装 `openpyxl` 外，其余功能 **零第三方依赖**）。

### 运行舆情分析示例
```bash
python skills/ecommerce-opinion-brief/scripts/analyze_opinions.py \
  --input skills/ecommerce-opinion-brief/examples/sample_reviews.csv \
  --format md
```

### 运行广告法合规门禁示例（纯文案模式）
```bash
python skills/ad-compliance-gate/scripts/check_compliance.py \
  --mode copy \
  --input skills/ad-compliance-gate/examples/sample_copy.txt \
  --facts "售价 129 元，重量 2.1 公斤，静态承重 150 公斤" \
  --format md
```

### 运行分镜 JSON 合规门禁示例
```bash
python skills/ad-compliance-gate/scripts/check_compliance.py \
  --mode storyboard \
  --input skills/ad-compliance-gate/examples/sample_storyboard.json \
  --format md
```

### 运行自动化回归测试
```bash
python -m unittest discover -s tests -v
```

---

## MCP Server & Client 服务化使用（工具注册 / 发现 / 调度 / 容错）

除了作为 `SKILL.md` 插件使用，本项目还通过 [mcp_server.py](./mcp_server.py) 将上述能力封装为符合 **MCP（Model Context Protocol）** 规范的标准化服务端：
- 已安装官方 `mcp>=1.2.0` SDK 时自动启用 `FastMCP`（支持 `stdio`、`streamable-http`、`sse`）；
- 未安装额外包时自动启用内置零依赖 JSON-RPC 2.0 运行时，开箱即可本地联调与跑回归测试。

### 暴露的 MCP 工具与资源
- **Tools**: `analyze_customer_reviews`、`audit_ad_copy`、`audit_video_storyboard`
- **Resources**: `skill://ecommerce-opinion-brief/template`、`skill://ad-compliance-gate/rules-guide`

### 1. 运行 MCP 客户端全链路演示（握手 → 工具发现 → 调度 → 容错）
```bash
python examples/mcp_client_demo.py
```

### 2. 以本地 `stdio` 模式接入 WorkBuddy「连接器」/ Antigravity / Cursor / Claude
参考 [mcp_config.example.json](./mcp_config.example.json)，将 `mcp_server.py` 替换为本机绝对路径即可：
```json
{
  "mcpServers": {
    "ecommerce-ai-skills": {
      "command": "python",
      "args": ["-B", "D:/个人简历/ecommerce-ai-skills/mcp_server.py", "--transport", "stdio"]
    }
  }
}
```

### 3. 以 HTTP 服务化与 Docker 容器方式部署
```bash
# 本地启动 HTTP MCP 服务（内置 /healthz 健康检查与 /mcp JSON-RPC 端点）
python mcp_server.py --transport http --host 0.0.0.0 --port 8000

# 或使用 Docker 构建镜像运行
docker build -t ecommerce-mcp-server .
docker run -d -p 8000:8000 ecommerce-mcp-server
```

---

## 各大 AI 工具安装与发布指南

### 1. 推送到 GitHub / Gitee
```bash
git init
git add .
git commit -m "feat: add ecommerce-opinion-brief and ad-compliance-gate skills"
git branch -M main
git remote add origin https://github.com/<你的用户名>/ecommerce-ai-skills.git
git push -u origin main
```

### 2. 通过通用 Skills CLI 安装（支持 Claude Code / Cursor / Codex / Antigravity 等）
推送到 GitHub 公开仓库后，任何人都可以通过 [skills.sh](https://skills.sh) 生态一键安装：
```bash
npx skills add <你的用户名>/ecommerce-ai-skills
```

### 3. 本地安装到 Antigravity
将本仓库整个目录复制到全局插件目录即可被自动发现：
- **Windows**：`%USERPROFILE%\.gemini\config\plugins\ecommerce-ai-skills\`
- **macOS / Linux**：`~/.gemini/config/plugins/ecommerce-ai-skills/`

或者仅将 `skills/` 下的两个子文件夹复制到任意项目的 `.agents/skills/` 目录作为项目级 Skill 使用。

### 4. 在 Claude Code 中作为插件市场安装
推送到 GitHub 后，在 Claude Code 内执行：
```text
/plugin marketplace add <你的用户名>/ecommerce-ai-skills
/plugin install ecommerce-ai-skills@ecommerce-ai-skills-marketplace
```

---
