# Repo Inspector · 本地工程仓库架构与代码质量体检工作台

> 一个零依赖、零构建、可完全离线运行的本地代码体检与依赖关系可视化工作台。
> 后端仅用 Python 标准库扫描仓库；前端为纯静态 HTML/CSS/JS，图表全部由本地手写 SVG / Canvas 绘制，不依赖任何 CDN 或 npm 包。
>
> A zero-dependency, build-free, fully offline workbench for repository inspection and dependency visualization.
> The backend scans repositories using only the Python standard library; the frontend is plain static HTML/CSS/JS whose charts are hand-drawn with SVG and Canvas — no CDN, no npm, no pip.

---

## 中文

### 功能定位

面向本地开发者的「仓库体检 + 架构透视」工具：指定一个目录，几秒内得到文件构成、代码行统计、函数复杂度、模块依赖图、大文件与 TODO/FIXME 债务清单，并给出五维健康度评分与可导出的 Markdown 体检报告。适合在重构前摸底、代码评审前建立上下文、或日常巡检多个本地项目。

### 功能亮点

- **零依赖**：后端仅 Python 标准库；前端不引用任何 CDN / 第三方脚本，断网可用。
- **多语言扫描**：Python（`tokenize` + `ast` 精确统计）、JS/TS（字符串 / 注释 / 正则 / 模板字符串感知的轻量词法分析）、C/C++（代码统计与引号 `#include` 依赖），以及 30+ 扩展名的通用行数统计。
- **模块依赖图**：解析仓库内部 `import` / `require` / `#include` 关系，生成可缩放、可拖拽的力导向图，支持入度 / 出度 Top 10 高亮与文件名关键字筛选。
- **健康度评分**：复杂度控制、债务密度、文件体量、嵌套结构、可解析性五个维度加权评分（A–E 等级）与改进建议。
- **债务追踪**：从注释中提取 TODO / FIXME / XXX / HACK，自动推断优先级与负责人，支持文件 / 优先级 / 标签 / 关键字筛选与分页。
- **体检快照**：同一仓库的历次体检结果保存在浏览器 localStorage，下次扫描自动展示健康分与核心指标的 Δ 变化。
- **报告导出**：一键下载《工程代码健康度体检报告.md》，包含评分、指标、榜单、依赖枢纽与债务清单。
- **稳健容错**：空目录、非 UTF-8 编码（GBK / latin-1 回退）、二进制文件、超大文件、语法错误、深层嵌套目录、文件被并发删除等场景均不会中断扫描。

### 架构

```text
┌─────────────────────── 浏览器（纯静态页面，无 CDN） ────────────────────────┐
│  index.html + styles.css（手写微工具类样式）                                 │
│  app.js      —— 交互、筛选、快照、Markdown 导出、XSS 转义                     │
│  charts.js   —— 手写 SVG / Canvas 图表（雷达 / 树图 / 旭日 / 环形 / 条形 / 力导向图）│
└───────────────────────────────┬─────────────────────────────────────────────┘
                                │ fetch JSON（同源）
┌───────────────────────────────▼─────────────────────────────────────────────┐
│ ThreadingHTTPServer（默认 127.0.0.1:8092）                                   │
│  路由：/api/health · /api/demo · /api/projects · /api/scan                    │
│  路径守卫：resolve_scan_target（realpath + commonpath 白名单校验）             │
│  扫描管线：os.walk → analyze_file → aggregate → report                        │
│  解析器：Python(AST/tokenize) · JS/TS(词法) · C/C++(#include)                 │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 快速开始

环境要求：Python 3.8+（已在 Windows 10/11 + MSYS2 UCRT64 Python 3.14.6 上验证），无需 `pip install`。

```bat
cd /d D:\Projects\repo-inspector
C:\msys64\ucrt64\bin\python.exe server.py
:: 浏览器打开 http://127.0.0.1:8092/
```

可选参数：

```bat
:: 换端口
C:\msys64\ucrt64\bin\python.exe server.py --port 8093
:: 调整扫描白名单根目录（默认 D:\Projects，也可用环境变量 REPO_INSPECTOR_SCAN_ROOT）
C:\msys64\ucrt64\bin\python.exe server.py --scan-root E:\work
```

- 仅监听 `127.0.0.1`（可用 `--host` 修改），停止服务按 `Ctrl + C`。
- 页面打开后自动加载内置示例报告；也可从顶部下拉框选择白名单根目录下的仓库，或手动输入路径后点击「开始体检」。

### 自动化测试

```bat
C:\msys64\ucrt64\bin\python.exe -m unittest discover -s tests -v
```

41 个用例覆盖：模拟仓库扫描统计（Python / JS / C++ / 二进制 / GBK / 2MB+ 大文件 / 12 层嵌套）、三类语言的依赖解析、空目录与编码异常容错、路径安全边界（越界 / 根目录 / NUL / 非目录）、以及临时端口上的 HTTP API 全链路（健康检查、示例报告、项目列表、GET/POST 扫描、参数错误、静态资源、404）。

### API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查：扫描白名单根目录、Python 版本、各项上限 |
| GET | `/api/demo` | 内置示例报告（无需路径，数据明确标注为示例） |
| GET | `/api/projects` | 白名单根目录的直接子目录列表（跳过隐藏目录与符号链接） |
| GET | `/api/scan?path=<目录>` | 扫描指定目录并返回完整报告 |
| POST | `/api/scan` | 请求体 `{"path": "<目录>"}`，效果同上 |

成功返回 `{"ok": true, "data": {...}}`；失败返回 `{"ok": false, "error": "原因"}`（HTTP 400 / 404 / 413 / 500）。

### 安全与边界

- **路径白名单**：仅允许扫描白名单根目录（默认 `D:\Projects`）下已存在的子目录；根目录本身、`..` 穿越、指向外部的符号链接、文件与不存在路径一律拒绝。校验使用 `os.path.realpath` + `os.path.commonpath`，大小写与盘符均规范化。
- **资源上限**：单仓库最多分析 20000 个文件；超过 2 MB 的文件只登记不读取；债务清单最多 5000 条；依赖图最多 400 节点 / 2000 边。达到上限时报告与页面会明确提示「已截断」。
- **忽略目录**：`.git`、`node_modules`、`__pycache__`、`.venv`、`dist`、`build`、`vendor` 等及所有以 `.` 开头的隐藏目录不进入扫描，避免卡死。
- **XSS 防护**：前端所有来自服务端 / 文件名的字符串在插入 DOM 前统一转义；图表提示框内容同样经转义构造。
- **静态资源白名单**：HTTP 层只暴露 `index.html`、`app.js`、`charts.js`、`styles.css` 四个文件，不存在任意文件读取。
- **仅限本机**：无鉴权设计，默认只监听回环地址，请勿直接暴露到公网。

### 指标口径与已知边界

- **代码行数**：总行数 − 空行 − 注释行；Python 用 `tokenize` 精确判定且 docstring 计入注释，其余语言按注释符号做字符串感知的状态机统计；JSON / Markdown 等非代码文件不计入代码行。
- **圈复杂度（Python）**：AST 精确统计，决策点各 +1（`if/for/while/except/assert`、三元表达式、布尔运算、推导式条件、`match` 分支）；嵌套函数与类不计入外层。
- **圈复杂度（JS/TS）**：轻量词法近似（`if/for/while/case/catch`、三元、`&&/||/??`），可识别函数声明、箭头函数与类方法。由于不做完整语法分析，个别极端写法（如对象字面量中的同名键）可能产生偏差。
- **C/C++**：提供行数统计与引号形式 `#include "..."` 的内部依赖解析；不做函数级复杂度分析，尖括号系统头文件不参与解析。
- **依赖图**：只统计仓库内部引用。Python 相对导入按目录回溯、绝对导入按包路径匹配（仅唯一匹配时建边）；JS/TS 仅解析 `./`、`../` 说明符并尝试扩展名 / `index.*` 候选；无法解析的外部包只计数不建边。
- **健康度评分**：五维启发式加权（复杂度 30% / 债务 25% / 文件体量 15% / 嵌套 15% / 可解析性 15%），用于横向对比与趋势观察，不等价于正式代码审计结论。
- **快照**：仅存储于浏览器 localStorage（按仓库根路径区分），不会上传服务器，也没有服务端历史库。

### 项目结构

```text
repo-inspector/
├── server.py              # 扫描引擎 + HTTP 服务（仅标准库）
├── index.html             # 看板结构（零 CDN）
├── styles.css             # 手写样式（Tailwind 风格微工具类子集 + 图表样式）
├── charts.js              # 手写 SVG / Canvas 图表库
├── app.js                 # 看板交互、筛选、快照、Markdown 导出
├── tests/
│   └── test_inspector.py  # unittest 全链路测试（41 用例）
└── README.md
```

---

## English

### What it is

Repo Inspector is a local-first "repository health check + architecture lens" workbench. Point it at a directory and, within seconds, get file composition, line statistics, per-function complexity, an interactive module dependency graph, oversized-file warnings, a TODO/FIXME debt ledger, a weighted 5-dimension health score, and an exportable Markdown report. It is useful before refactors, code reviews, or while triaging a pile of local projects.

### Highlights

- **Zero dependencies**: Python standard library only on the backend; no CDN or third-party scripts on the frontend — works fully offline.
- **Multi-language scanning**: precise Python metrics (`tokenize` + `ast`), lexer-based JS/TS analysis (string/comment/regex/template-literal aware), C/C++ line stats plus quoted `#include` dependencies, and generic line counting for 30+ extensions.
- **Dependency graph**: resolves internal `import` / `require` / `#include` edges into a zoomable, draggable force-directed canvas, with in/out-degree Top-10 highlighting and a filename keyword filter.
- **Health score**: weighted 5-dimension score (complexity, debt density, file size, nesting, parsability) with an A–E grade and actionable warnings.
- **Debt ledger**: extracts TODO / FIXME / XXX / HACK from comments, infers priority and owner, and supports filtering by file / priority / tag / keyword with pagination.
- **Snapshots**: saves each real scan to browser localStorage and shows Δ deltas for the score and key metrics the next time you inspect the same repo.
- **Markdown export**: one click downloads a full `工程代码健康度体检报告.md` with scores, tables, hubs and debt items.
- **Robust by design**: empty directories, non-UTF-8 files (GBK / latin-1 fallback), binary and oversized files, syntax errors, deeply nested trees and concurrently deleted files never abort a scan.

### Architecture

```text
Browser (static, offline)
  index.html + styles.css            — hand-written utility-style CSS, no CDN
  app.js                             — interaction, filters, snapshots, Markdown export, XSS escaping
  charts.js                          — hand-drawn SVG/Canvas charts (radar / treemap / sunburst /
                                       donut / bars / force-directed graph)
        │ same-origin fetch, JSON
        ▼
ThreadingHTTPServer          — default 127.0.0.1:8092
  routes: /api/health · /api/demo · /api/projects · /api/scan
  path guard: resolve_scan_target (realpath + commonpath allowlist)
  pipeline: os.walk → analyze_file → aggregate → report
  parsers: Python (AST/tokenize) · JS/TS (lexer) · C/C++ (#include)
```

### Quick start

Requires Python 3.8+ (verified on Windows 10/11 with MSYS2 UCRT64 Python 3.14.6). No `pip install` needed.

```bat
cd /d D:\Projects\repo-inspector
C:\msys64\ucrt64\bin\python.exe server.py
:: then open http://127.0.0.1:8092/
```

Optional flags:

```bat
:: custom port
C:\msys64\ucrt64\bin\python.exe server.py --port 8093
:: custom scan allowlist root (default D:\Projects; env var REPO_INSPECTOR_SCAN_ROOT also works)
C:\msys64\ucrt64\bin\python.exe server.py --scan-root E:\work
```

The dashboard auto-loads a built-in demo report on startup; you can also pick a project from the dropdown or type a path and click **开始体检**.

### Tests

```bat
C:\msys64\ucrt64\bin\python.exe -m unittest discover -s tests -v
```

41 test cases cover: fixture-repo scanning statistics (Python / JS / C++ / binary / GBK-encoded / >2 MB / 12-level nesting), dependency extraction for all three languages, empty-directory and encoding tolerance, path-safety boundaries (traversal / root / NUL / non-directory), and the full HTTP API on an ephemeral port (health, demo, projects, GET/POST scan, bad payloads, static assets, 404).

### API

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/health` | Health check: scan root, Python version, limits |
| GET | `/api/demo` | Built-in demo report (clearly labelled as sample data) |
| GET | `/api/projects` | Direct subdirectories of the allowlisted root (hidden dirs and symlinks skipped) |
| GET | `/api/scan?path=<dir>` | Scan a directory and return the full report |
| POST | `/api/scan` | JSON body `{"path": "<dir>"}`, same as above |

Success: `{"ok": true, "data": {...}}`. Failure: `{"ok": false, "error": "reason"}` with HTTP 400 / 404 / 413 / 500.

### Safety & known limits

- **Path allowlist**: only existing subdirectories under the configured root (default `D:\Projects`) are scannable; the root itself, `..` traversal, escaping symlinks, files and missing paths are rejected via `realpath` + `commonpath`.
- **Resource caps**: up to 20,000 files per scan; files over 2 MB are registered but not read; debt list capped at 5,000 items; dependency graph capped at 400 nodes / 2,000 edges. Truncation is surfaced in the API payload and the UI.
- **Ignored directories**: `.git`, `node_modules`, `__pycache__`, `.venv`, `dist`, `build`, `vendor`, and all dot-directories — so huge trees never stall a scan.
- **XSS hardening**: every server/file-derived string is escaped before DOM insertion, including chart tooltips.
- **Static allowlist**: the HTTP layer only serves `index.html`, `app.js`, `charts.js`, `styles.css` — no arbitrary file reads.
- **Local use only**: there is no authentication; the server binds to loopback by default. Do not expose it to the internet.
- **Metrics are heuristics**: Python complexity is AST-exact; JS/TS complexity is a lexical approximation (no full parser), and C/C++ contributes line stats plus quoted includes only. Health scores are for trend comparison, not formal audits.
- **Snapshots stay local**: stored in browser localStorage keyed by repo root; nothing is uploaded and there is no server-side history.

### Project layout

```text
repo-inspector/
├── server.py              # scanner engine + HTTP server (stdlib only)
├── index.html             # dashboard markup (no CDN)
├── styles.css             # hand-written styles (Tailwind-like utility subset + chart styles)
├── charts.js              # hand-drawn SVG / Canvas chart library
├── app.js                 # dashboard logic: filters, snapshots, Markdown export
├── tests/
│   └── test_inspector.py  # end-to-end unittest suite (41 cases)
└── README.md
```
