#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地工程仓库架构与代码质量体检工作台 —— 扫描服务（仅依赖 Python 标准库）

启动：
    python server.py
    浏览器打开 http://127.0.0.1:8092/

可选项：
    --port 8093                换端口
    --scan-root <目录>          调整扫描白名单根目录（默认取本项目所在目录的上一级）
    环境变量 REPO_INSPECTOR_SCAN_ROOT 等价于 --scan-root

接口：
    GET  /api/health                      健康检查
    GET  /api/demo                        内置示例报告（无需路径）
    GET  /api/projects                    SCAN_ROOT 下的直接子目录列表
    GET  /api/scan?path=<本地目录>         扫描 SCAN_ROOT 下的子目录
    POST /api/scan   {"path": "<目录>"}    同上
    POST /api/report.md {"report": {...}}  把已生成的体检报告渲染为 Markdown

安全限制：仅接受解析后位于 SCAN_ROOT 内部的子目录，
拒绝根目录本身、越界路径、符号链接逃逸与非目录目标。

依赖关系覆盖：Python（import / from-import）、JS/TS（import / export-from /
require / 动态 import）、C/C++（引号形式 #include）。
"""

from __future__ import annotations

import argparse
import ast
import bisect
import io
import json
import math
import os
import posixpath
import re
import sys
import time
import tokenize
import urllib.parse
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SCAN_ROOT = os.path.dirname(BASE_DIR) or os.path.expanduser("~")
SCAN_ROOT = os.path.abspath(os.environ.get("REPO_INSPECTOR_SCAN_ROOT", DEFAULT_SCAN_ROOT))
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8092

# ---- 扫描规模上限（防止超大仓库拖垮服务） ----
MAX_FILES = 20000            # 最多分析的文件数
MAX_FILE_BYTES = 2 * 1024 * 1024   # 超过该大小的文件不读取内容
MAX_DEBT_ITEMS = 5000        # 债务清单最多保留条数
MAX_FUNCTION_ITEMS = 400     # 函数排行榜最多保留条数
MAX_LARGE_ITEMS = 300        # 大文件清单最多保留条数
MAX_PARSE_ERRORS = 100
MAX_DEP_NODES = 400           # 依赖关系图最多保留的节点数
MAX_DEP_EDGES = 2000          # 依赖关系图最多保留的边数
MAX_HUB_ITEMS = 10            # 依赖枢纽榜单长度
MAX_HOTSPOT_ITEMS = 40        # 复杂度热点榜单最多保留条数
MAX_CYCLE_ITEMS = 20          # 循环依赖清单最多保留组数
MAX_GOD_ITEMS = 20            # 上帝文件清单最多保留条数
MAX_REPORT_BODY = 16 * 1024 * 1024   # /api/report.md 允许的最大请求体

LARGE_FILE_LINES = 500       # 大文件预警阈值
COMPLEXITY_WARN = 10         # 圈复杂度预警阈值
DEPTH_WARN = 4               # 嵌套深度预警阈值
LONG_FUNCTION_LINES = 80     # 超长函数预警阈值
FILE_COMPLEXITY_WARN = 30    # 单文件估算圈复杂度预警阈值
MANY_FUNCTIONS_WARN = 40     # 单文件函数数量预警阈值
GOD_FAN_IN = 8               # 上帝文件：被依赖数阈值
GOD_FAN_OUT = 8              # 上帝文件：依赖数阈值
HOTSPOT_LEVELS = ((70, "高危"), (50, "警戒"), (30, "关注"), (0, "健康"))

IGNORE_DIRS = {
    ".git", ".hg", ".svn", ".idea", ".vscode", ".vs",
    "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".tox", ".nox", ".venv", "venv", "env",
    "dist", "build", "out", "target", "vendor", "coverage",
    ".next", ".nuxt", ".cache", ".gradle", ".terraform", "site-packages",
}

# 扩展名 -> (语言, 注释族, 是否计入代码行)
EXT_TABLE = {
    ".py": ("Python", "py", True),
    ".pyw": ("Python", "py", True),
    ".pyi": ("Python", "py", True),
    ".js": ("JavaScript", "c", True),
    ".mjs": ("JavaScript", "c", True),
    ".cjs": ("JavaScript", "c", True),
    ".jsx": ("JavaScript", "c", True),
    ".ts": ("TypeScript", "c", True),
    ".tsx": ("TypeScript", "c", True),
    ".mts": ("TypeScript", "c", True),
    ".cts": ("TypeScript", "c", True),
    ".java": ("Java", "c", True),
    ".c": ("C", "c", True),
    ".h": ("C/C++ 头文件", "c", True),
    ".cpp": ("C++", "c", True),
    ".cc": ("C++", "c", True),
    ".cxx": ("C++", "c", True),
    ".hpp": ("C++", "c", True),
    ".hh": ("C++", "c", True),
    ".hxx": ("C++", "c", True),
    ".inl": ("C++", "c", True),
    ".cs": ("C#", "c", True),
    ".go": ("Go", "c", True),
    ".rs": ("Rust", "c", True),
    ".rb": ("Ruby", "hash", True),
    ".php": ("PHP", "c", True),
    ".swift": ("Swift", "c", True),
    ".kt": ("Kotlin", "c", True),
    ".kts": ("Kotlin", "c", True),
    ".scala": ("Scala", "c", True),
    ".m": ("Objective-C", "c", True),
    ".mm": ("Objective-C++", "c", True),
    ".sh": ("Shell", "hash", True),
    ".bash": ("Shell", "hash", True),
    ".zsh": ("Shell", "hash", True),
    ".ps1": ("PowerShell", "hash", True),
    ".bat": ("批处理", "none", True),
    ".cmd": ("批处理", "none", True),
    ".sql": ("SQL", "sql", True),
    ".lua": ("Lua", "lua", True),
    ".r": ("R", "hash", True),
    ".jl": ("Julia", "hash", True),
    ".pl": ("Perl", "hash", True),
    ".dart": ("Dart", "c", True),
    ".ex": ("Elixir", "hash", True),
    ".exs": ("Elixir", "hash", True),
    ".hs": ("Haskell", "c", True),
    ".erl": ("Erlang", "c", True),
    ".clj": ("Clojure", "c", True),
    ".vue": ("Vue", "html", True),
    ".svelte": ("Svelte", "html", True),
    ".html": ("HTML", "html", True),
    ".htm": ("HTML", "html", True),
    ".css": ("CSS", "c", True),
    ".scss": ("SCSS", "c", True),
    ".less": ("Less", "c", True),
    ".json": ("JSON", "none", False),
    ".yaml": ("YAML", "hash", False),
    ".yml": ("YAML", "hash", False),
    ".toml": ("TOML", "hash", False),
    ".ini": ("INI", "hash", False),
    ".cfg": ("INI", "hash", False),
    ".xml": ("XML", "html", False),
    ".properties": ("Properties", "hash", False),
    ".md": ("Markdown", "none", False),
    ".rst": ("reStructuredText", "none", False),
    ".txt": ("纯文本", "none", False),
    ".ipynb": ("Jupyter", "none", False),
    ".gradle": ("Gradle", "hash", False),
    ".cmake": ("CMake", "hash", False),
    ".mk": ("Makefile", "hash", False),
    ".dockerfile": ("Dockerfile", "hash", False),
    ".env": ("环境配置", "hash", False),
    ".lock": ("锁文件", "none", False),
    ".gitignore": ("Git 配置", "hash", False),
}

FAMILY_RULES = {
    "py": {"line": ["#"], "block": [], "quotes": "\"'"},
    "hash": {"line": ["#"], "block": [], "quotes": "\"'"},
    "c": {"line": ["//"], "block": [("/*", "*/")], "quotes": "\"'`"},
    "html": {"line": [], "block": [("<!--", "-->")], "quotes": "\"'"},
    "sql": {"line": ["--"], "block": [("/*", "*/")], "quotes": "'\""},
    "lua": {"line": ["--"], "block": [("--[[", "]]")], "quotes": "\"'"},
    "none": {"line": [], "block": [], "quotes": ""},
}

# 债务标签：必须位于注释开头/结尾，或后跟分隔符，避免把 “TODO / FIXME” 这类枚举误判
TAG_RE = re.compile(r"(?<![A-Za-z0-9_])(TODO|FIXME|XXX|HACK)(?![A-Za-z0-9_])", re.IGNORECASE)
TAG_SEPARATORS = ":：-–—([（【"
TAG_ENUM_CHARS = "/|、"
TAG_DECORATIONS = "-=*#<>~_ \t()（）【】[].,，"
PRIORITY_MARK_RE = re.compile(r"\bP([0-3])\b", re.IGNORECASE)
OWNER_RE = re.compile(r"@([A-Za-z0-9_\-一-鿿]{1,24})")

PRIORITY_LABELS = {0: "高", 1: "中", 2: "低"}
HIGH_TAGS = {"FIXME", "XXX", "HACK"}
HIGH_KEYWORDS = (
    "urgent", "critical", "security", "crash", "blocker", "asap", "leak", "deadlock",
    "严重", "紧急", "安全", "崩溃", "阻塞", "必须", "线上", "泄漏", "死锁", "漏洞",
)
LOW_KEYWORDS = (
    "later", "maybe", "optional", "cleanup", "nit", "someday",
    "稍后", "以后", "可选", "清理", "优化", "暂时", "临时", "待定", "低优先",
)

FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
SKIP_SUBTREE = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_TRY_NODES = tuple(n for n in (getattr(ast, "Try", None), getattr(ast, "TryStar", None)) if n)
_MATCH_NODE = getattr(ast, "Match", None)
NESTING_NODES = tuple(
    [ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith]
    + list(_TRY_NODES)
    + ([_MATCH_NODE] if _MATCH_NODE else [])
)
DECISION_NODES = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.Assert, ast.IfExp,
)

PY_EXTENSIONS = (".py", ".pyw", ".pyi")
JS_EXTENSIONS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")
JS_RESOLVE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
CPP_EXTENSIONS = (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".inl")
INCLUDE_RE = re.compile(r'^\s*#\s*include\s*(?:"([^"]+)"|<([^>]+)>)')

JS_KEYWORDS = {
    "break", "case", "catch", "class", "const", "continue", "debugger", "default",
    "delete", "do", "else", "export", "extends", "finally", "for", "function", "if",
    "import", "in", "instanceof", "let", "new", "return", "super", "switch", "this",
    "throw", "try", "typeof", "var", "void", "while", "with", "yield", "await",
    "async", "static", "get", "set", "of", "from", "as", "implements", "interface",
    "package", "private", "protected", "public", "readonly", "abstract", "override",
    "declare", "enum", "namespace", "type", "satisfies", "keyof", "infer", "null",
    "true", "false",
}
JS_MODIFIERS = {
    "static", "async", "get", "set", "public", "private", "protected",
    "readonly", "abstract", "override", "declare",
}
JS_DECISION_KEYWORDS = {"if", "for", "while", "case", "catch"}
JS_NESTING_KEYWORDS = {"if", "for", "while", "switch", "try", "catch", "do"}
JS_REGEX_KEYWORDS = {
    "return", "typeof", "instanceof", "in", "of", "new", "delete", "void",
    "case", "do", "else", "yield", "await", "throw",
}


class ScanError(Exception):
    """扫描请求非法（路径越界、目标不存在等）。"""


# --------------------------------------------------------------------------
# 路径校验
# --------------------------------------------------------------------------
def resolve_scan_target(raw_path):
    if not raw_path or not str(raw_path).strip():
        raise ScanError("缺少 path 参数，请提供要体检的本地目录路径。")
    cleaned = str(raw_path).strip().strip('"').strip("'")
    if "\x00" in cleaned:
        raise ScanError("路径包含非法字符。")

    candidate = os.path.abspath(os.path.expanduser(cleaned))
    real = os.path.realpath(candidate)
    root = os.path.realpath(SCAN_ROOT)
    norm_real = os.path.normcase(real)
    norm_root = os.path.normcase(root)

    if norm_real == norm_root:
        raise ScanError("安全限制：只能扫描 %s 下的子目录，不能扫描根目录本身。" % SCAN_ROOT)
    try:
        common = os.path.commonpath([norm_real, norm_root])
    except ValueError:
        raise ScanError("安全限制：仅允许扫描 %s 下的子目录。" % SCAN_ROOT)
    if common != norm_root:
        raise ScanError("安全限制：仅允许扫描 %s 下的子目录，当前路径越界。" % SCAN_ROOT)
    if not os.path.isdir(real):
        raise ScanError("目标不是已存在的文件夹：%s" % real)
    return real


# --------------------------------------------------------------------------
# 行数与注释分类
# --------------------------------------------------------------------------
def classify_generic_lines(text, family):
    """按行统计 (总行, 代码行, 注释行, 空行) 并返回注释文本列表。"""
    rules = FAMILY_RULES.get(family, FAMILY_RULES["none"])
    line_tokens = rules["line"]
    block_pairs = rules["block"]
    quotes = rules["quotes"]

    comments = []
    total = code = comment = blank = 0
    pending_block_end = None

    for idx, raw in enumerate(text.splitlines(), start=1):
        total += 1
        has_code = False
        has_comment = False
        buf = []
        i = 0
        n = len(raw)
        in_str = None

        while i < n:
            if pending_block_end:
                has_comment = True
                pos = raw.find(pending_block_end, i)
                if pos == -1:
                    buf.append(raw[i:])
                    i = n
                else:
                    buf.append(raw[i:pos])
                    i = pos + len(pending_block_end)
                    pending_block_end = None
                continue

            ch = raw[i]
            if in_str:
                has_code = True
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                i += 1
                continue
            if ch in quotes:
                has_code = True
                in_str = ch
                i += 1
                continue

            matched = False
            for start, end in block_pairs:
                if raw.startswith(start, i):
                    has_comment = True
                    matched = True
                    pos = raw.find(end, i + len(start))
                    if pos == -1:
                        buf.append(raw[i + len(start):])
                        pending_block_end = end
                        i = n
                    else:
                        buf.append(raw[i + len(start):pos])
                        i = pos + len(end)
                    break
            if matched:
                continue

            for token in line_tokens:
                if raw.startswith(token, i):
                    has_comment = True
                    buf.append(raw[i + len(token):])
                    i = n
                    matched = True
                    break
            if matched:
                continue

            if not ch.isspace():
                has_code = True
            i += 1

        if buf:
            comments.append((idx, " ".join("".join(buf).split())))
        if has_code:
            code += 1
        elif has_comment:
            comment += 1
        elif not raw.strip():
            blank += 1
        else:
            code += 1

    return total, code, comment, blank, comments


def classify_python_lines(text, docstring_ranges):
    """基于 tokenize 的精确分类：docstring 计入注释行。"""
    lines = text.splitlines()
    flags = {}
    comments = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                for ln in range(tok.start[0], tok.end[0] + 1):
                    flags.setdefault(ln, set()).add("c")
                comments.append((tok.start[0], tok.string))
            elif tok.type in (
                tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                tokenize.DEDENT, tokenize.ENDMARKER,
            ):
                continue
            else:
                for ln in range(tok.start[0], tok.end[0] + 1):
                    flags.setdefault(ln, set()).add("k")
    except (tokenize.TokenError, IndentationError, SyntaxError, UnicodeError):
        return classify_generic_lines(text, "py")

    for start, end in docstring_ranges:
        for ln in range(start, end + 1):
            slot = flags.setdefault(ln, set())
            slot.discard("k")
            slot.add("c")

    total = len(lines)
    code = comment = blank = 0
    for idx, raw in enumerate(lines, start=1):
        slot = flags.get(idx)
        if slot and "k" in slot:
            code += 1
        elif slot and "c" in slot:
            comment += 1
        elif not raw.strip():
            blank += 1
        else:
            code += 1
    return total, code, comment, blank, comments


# --------------------------------------------------------------------------
# Python AST 指标
# --------------------------------------------------------------------------
def iter_functions(tree):
    """遍历模块，返回 (限定名, 函数节点)。"""
    results = []

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCTION_NODES):
                name = prefix + child.name
                results.append((name, child))
                walk(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(tree, "")
    return results


def function_metrics(func_node):
    """返回 (圈复杂度, 最大嵌套深度)。嵌套函数与类不计入外层函数。"""
    complexity = 1
    max_depth = 0

    def visit(node, depth):
        nonlocal complexity, max_depth
        for child in ast.iter_child_nodes(node):
            if isinstance(child, SKIP_SUBTREE):
                continue
            if isinstance(child, DECISION_NODES):
                complexity += 1
            elif isinstance(child, ast.BoolOp):
                complexity += max(0, len(child.values) - 1)
            elif isinstance(child, ast.comprehension):
                complexity += 1 + len(child.ifs)
            elif _MATCH_NODE and isinstance(child, ast.match_case):
                complexity += 1

            child_depth = depth
            if isinstance(child, NESTING_NODES):
                child_depth = depth + 1
                is_elif = (
                    isinstance(node, ast.If)
                    and isinstance(child, ast.If)
                    and len(node.orelse) == 1
                    and node.orelse[0] is child
                )
                if is_elif:
                    child_depth = depth
            if child_depth > max_depth:
                max_depth = child_depth
            visit(child, child_depth)

    visit(func_node, 0)
    return complexity, max_depth


def collect_docstring_ranges(tree):
    ranges = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef) + FUNCTION_NODES):
            body = getattr(node, "body", None)
            if not body:
                continue
            first = body[0]
            value = getattr(first, "value", None)
            if (
                isinstance(first, ast.Expr)
                and isinstance(value, ast.Constant)
                and isinstance(value.value, str)
            ):
                ranges.append((first.lineno, getattr(first, "end_lineno", first.lineno)))
    return ranges


def extract_python_imports(tree):
    """返回 import / from ... import 的原始模块说明符列表。"""
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append({
                    "kind": "import",
                    "module": alias.name,
                    "level": 0,
                    "names": [],
                    "line": getattr(node, "lineno", 0),
                })
        elif isinstance(node, ast.ImportFrom):
            imports.append({
                "kind": "from",
                "module": node.module or "",
                "level": node.level or 0,
                "names": [alias.name for alias in node.names],
                "line": getattr(node, "lineno", 0),
            })
    return imports


def analyze_python(text):
    """返回 (函数指标列表, 解析错误信息或 None, docstring 行区间, 依赖说明符列表, 分支点数或 None)。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except SyntaxError as exc:
        return [], "SyntaxError: %s (第 %s 行)" % (exc.msg, exc.lineno), [], [], None
    except (ValueError, RecursionError) as exc:
        return [], "%s: %s" % (type(exc).__name__, exc), [], [], None

    docstrings = collect_docstring_ranges(tree)
    imports = extract_python_imports(tree)
    functions = []
    for qualname, node in iter_functions(tree):
        complexity, depth = function_metrics(node)
        args = node.args
        params = (
            len(getattr(args, "posonlyargs", []))
            + len(args.args)
            + len(args.kwonlyargs)
            + (1 if args.vararg else 0)
            + (1 if args.kwarg else 0)
        )
        end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
        functions.append({
            "name": qualname,
            "line": node.lineno,
            "end_line": end_line,
            "lines": end_line - node.lineno + 1,
            "complexity": complexity,
            "depth": depth,
            "params": params,
            "async": isinstance(node, ast.AsyncFunctionDef),
            "docstring": bool(ast.get_docstring(node)),
        })
    return functions, None, docstrings, imports, count_python_decisions(tree)


# --------------------------------------------------------------------------
# JS / TS 轻量词法分析（字符串 / 注释 / 正则 / 模板字符串感知）
# --------------------------------------------------------------------------
_JS_TOKEN_RE = re.compile(
    r"""
      (?P<ws>[ \t\r\f\v]+)
    | (?P<nl>\n)
    | (?P<number>0[xX][0-9a-fA-F_]+n?|0[bB][01_]+n?|0[oO][0-7_]+n?
        |\d[\d_]*(?:\.[\d_]*)?(?:[eE][+-]?\d+)?n?)
    | (?P<ident>[A-Za-z_$][A-Za-z0-9_$]*)
    | (?P<op>===|!==|==|!=|<=|>=|=>|&&|\|\||\?\?|\?\.|::|\.\.\.|>>>|>>|<<
        |\+\+|--|\+=|-=|\*=|/=|%=|&&=|\|\|=|\?\?=
        |[+\-*/%&|^~!<>=?:;,.()\[\]{}@#])
    | (?P<other>.)
    """,
    re.VERBOSE,
)


def _scan_quoted(text, pos):
    """pos 指向起始引号，返回 (结束下标, 跨越的换行数)。"""
    quote = text[pos]
    length = len(text)
    i = pos + 1
    newlines = 0
    while i < length:
        ch = text[i]
        if ch == "\\":
            if i + 1 < length and text[i + 1] == "\n":
                newlines += 1
            i += 2
            continue
        if ch == "\n":
            newlines += 1
            i += 1
            continue
        if ch == quote:
            return i + 1, newlines
        i += 1
    return length, newlines


def _scan_braced(text, pos):
    """pos 指向 '{'，跳过到配对的 '}'（内部字符串 / 注释 / 模板都会被正确跳过）。"""
    length = len(text)
    i = pos
    depth = 0
    newlines = 0
    while i < length:
        ch = text[i]
        if ch == "\n":
            newlines += 1
            i += 1
            continue
        if ch in "'\"`":
            end, nl = _scan_template(text, i) if ch == "`" else _scan_quoted(text, i)
            newlines += nl
            i = end
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "/":
            end = text.find("\n", i)
            i = length if end == -1 else end
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            end = length if end == -1 else end + 2
            newlines += text.count("\n", i, end)
            i = end
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1, newlines
        i += 1
    return length, newlines


def _scan_template(text, pos):
    """pos 指向反引号，处理 ${} 内嵌表达式。"""
    length = len(text)
    i = pos + 1
    newlines = 0
    while i < length:
        ch = text[i]
        if ch == "\\":
            if i + 1 < length and text[i + 1] == "\n":
                newlines += 1
            i += 2
            continue
        if ch == "\n":
            newlines += 1
            i += 1
            continue
        if ch == "`":
            return i + 1, newlines
        if ch == "$" and i + 1 < length and text[i + 1] == "{":
            end, nl = _scan_braced(text, i + 1)
            newlines += nl
            i = end
            continue
        i += 1
    return length, newlines


def _scan_regex(text, pos):
    """pos 指向 '/'，尝试按正则字面量扫描；未闭合则返回 pos + 1 交回普通运算符处理。"""
    length = len(text)
    i = pos + 1
    in_class = False
    while i < length:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "\n":
            return pos + 1, 0
        if in_class:
            if ch == "]":
                in_class = False
            i += 1
            continue
        if ch == "[":
            in_class = True
            i += 1
            continue
        if ch == "/":
            i += 1
            while i < length and text[i].isalpha():
                i += 1
            return i, 0
        i += 1
    return pos + 1, 0


def _regex_allowed(prev):
    if prev is None:
        return True
    kind, value = prev
    if kind in ("num", "str", "doc"):
        return False
    if kind == "id":
        return value in JS_REGEX_KEYWORDS
    if kind == "punct":
        return value not in (")", "]", "++", "--")
    return True


def tokenize_js(text):
    """把 JS/TS 源码切成 (类型, 值, 行号) 序列；注释被丢弃，字符串整体成一个记号。"""
    tokens = []
    pos = 0
    line = 1
    length = len(text)
    prev = None

    while pos < length:
        ch = text[pos]

        if ch == "\n":
            line += 1
            pos += 1
            continue
        if ch in " \t\r\f\v":
            pos += 1
            continue

        if ch == "/" and pos + 1 < length:
            nxt = text[pos + 1]
            if nxt == "/":
                end = text.find("\n", pos)
                pos = length if end == -1 else end
                continue
            if nxt == "*":
                is_doc = text.startswith("/**", pos) and not text.startswith("/**/", pos)
                end = text.find("*/", pos + 2)
                end = length if end == -1 else end + 2
                if is_doc:
                    tokens.append(("doc", text[pos:end], line))
                    prev = ("doc", "")
                line += text.count("\n", pos, end)
                pos = end
                continue

        if ch in "'\"":
            end, newlines = _scan_quoted(text, pos)
            tokens.append(("str", text[pos:end], line))
            prev = ("str", "")
            line += newlines
            pos = end
            continue

        if ch == "`":
            end, newlines = _scan_template(text, pos)
            tokens.append(("str", text[pos:end], line))
            prev = ("str", "")
            line += newlines
            pos = end
            continue

        if ch == "/" and _regex_allowed(prev):
            end, newlines = _scan_regex(text, pos)
            if end > pos + 1:
                tokens.append(("str", text[pos:end], line))
                prev = ("str", "")
                line += newlines
                pos = end
                continue

        match = _JS_TOKEN_RE.match(text, pos)
        if match is None:
            pos += 1
            continue
        kind = match.lastgroup
        value = match.group()
        if kind == "ident":
            tokens.append(("id", value, line))
            prev = ("id", value)
        elif kind == "number":
            tokens.append(("num", value, line))
            prev = ("num", value)
        elif kind == "op":
            tokens.append(("punct", value, line))
            prev = ("punct", value)
        elif kind == "nl":
            line += 1
        pos = match.end()

    return tokens


def _unquote(raw):
    if len(raw) >= 2 and raw[0] in "'\"`" and raw[-1] == raw[0]:
        raw = raw[1:-1]
    return raw.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")


def extract_js_imports(tokens):
    """从记号流中提取 import / export ... from / require / 动态 import 的模块说明符。"""
    imports = []
    length = len(tokens)
    i = 0
    while i < length:
        kind, value, line = tokens[i]
        if kind != "id":
            i += 1
            continue

        if value in ("import", "require"):
            nxt = tokens[i + 1] if i + 1 < length else None
            if nxt is not None and nxt[0] == "punct" and nxt[1] == "(":
                spec = tokens[i + 2] if i + 2 < length else None
                if spec is not None and spec[0] == "str":
                    imports.append({
                        "kind": "require" if value == "require" else "dynamic-import",
                        "module": _unquote(spec[1]),
                        "level": 0,
                        "names": [],
                        "line": line,
                    })
                    i += 3
                    continue
                i += 1
                continue

        if value in ("import", "export"):
            depth = 0
            limit = min(length, i + 200)
            j = i + 1
            while j < limit:
                k2, v2, l2 = tokens[j]
                if k2 == "punct":
                    if v2 in ("(", "[", "{"):
                        depth += 1
                    elif v2 in (")", "]", "}"):
                        depth -= 1
                    elif v2 == ";" and depth <= 0:
                        break
                elif k2 == "id" and v2 == "from" and depth <= 0:
                    spec = tokens[j + 1] if j + 1 < length else None
                    if spec is not None and spec[0] == "str":
                        imports.append({
                            "kind": value,
                            "module": _unquote(spec[1]),
                            "level": 0,
                            "names": [],
                            "line": l2,
                        })
                    break
                elif k2 == "str" and value == "import" and j == i + 1:
                    imports.append({
                        "kind": "import",
                        "module": _unquote(v2),
                        "level": 0,
                        "names": [],
                        "line": l2,
                    })
                    break
                j += 1
            i += 1
            continue

        i += 1
    return imports


def _match_forward(tokens, idx, open_ch, close_ch):
    depth = 0
    for j in range(idx, len(tokens)):
        kind, value, _ = tokens[j]
        if kind == "punct":
            if value == open_ch:
                depth += 1
            elif value == close_ch:
                depth -= 1
                if depth == 0:
                    return j
    return len(tokens) - 1


def _match_backward(tokens, idx, open_ch, close_ch):
    depth = 0
    for j in range(idx, -1, -1):
        kind, value, _ = tokens[j]
        if kind == "punct":
            if value == close_ch:
                depth += 1
            elif value == open_ch:
                depth -= 1
                if depth == 0:
                    return j
    return None


def _skip_angle(tokens, idx):
    """跳过 TS 泛型参数 <...>，失败时返回原下标。"""
    depth = 0
    for j in range(idx, len(tokens)):
        kind, value, _ = tokens[j]
        if kind != "punct":
            continue
        if value == "<":
            depth += 1
        elif value in (">", ">="):
            depth -= 1
        elif value == ">>":
            depth -= 2
        elif value == ">>>":
            depth -= 3
        elif value in (";", "{", "(") and depth <= 0:
            return idx
        if depth <= 0:
            return j + 1
    return idx


def _count_params(tokens, open_idx, close_idx):
    if close_idx <= open_idx + 1:
        return 0
    depth = 0
    count = 1
    has_content = False
    for j in range(open_idx + 1, close_idx):
        kind, value, _ = tokens[j]
        if kind == "punct" and value in ("(", "[", "{"):
            depth += 1
        elif kind == "punct" and value in (")", "]", "}"):
            depth -= 1
        elif kind == "punct" and value == "," and depth == 0:
            count += 1
        elif depth == 0 and kind != "doc":
            has_content = True
    return count if has_content else 0


def _infer_assigned_name(tokens, idx):
    j = idx - 1
    if j >= 0 and tokens[j][0] == "id" and tokens[j][1] == "async":
        j -= 1
    if j >= 1 and tokens[j][0] == "punct" and tokens[j][1] in ("=", ":"):
        prev = tokens[j - 1]
        if prev[0] == "id" and prev[1] not in JS_KEYWORDS:
            return prev[1]
    return None


def _has_doc(tokens, idx):
    return idx > 0 and tokens[idx - 1][0] == "doc"


def _extract_js_functions(tokens):
    """识别函数声明 / 箭头函数 / 类方法，返回带函数体记号区间的记录。"""
    length = len(tokens)
    found = []
    class_ranges = []

    def add(name, header_idx, body_start, body_end, params, is_async, kind):
        start_line = tokens[header_idx][2]
        end_line = tokens[body_end][2] if body_end >= header_idx else start_line
        found.append({
            "name": name,
            "line": start_line,
            "end_line": end_line,
            "lines": max(1, end_line - start_line + 1),
            "params": params,
            "async": is_async,
            "docstring": _has_doc(tokens, header_idx),
            "kind": kind,
            "body_start": body_start,
            "body_end": body_end,
        })

    i = 0
    while i < length:
        kind, value, line = tokens[i]

        if kind == "id" and value == "class":
            j = i + 1
            name = ""
            if j < length and tokens[j][0] == "id" and tokens[j][1] not in JS_KEYWORDS:
                name = tokens[j][1]
                j += 1
            k = j
            while k < length and not (tokens[k][0] == "punct" and tokens[k][1] in ("{", ";")):
                k += 1
            if k < length and tokens[k][1] == "{":
                class_ranges.append((k, _match_forward(tokens, k, "{", "}"), name or "(匿名类)"))
            i += 1
            continue

        if kind == "id" and value == "function":
            j = i + 1
            is_async = i > 0 and tokens[i - 1][0] == "id" and tokens[i - 1][1] == "async"
            if j < length and tokens[j][0] == "punct" and tokens[j][1] == "*":
                j += 1
            name = None
            if j < length and tokens[j][0] == "id" and tokens[j][1] not in JS_KEYWORDS:
                name = tokens[j][1]
                j += 1
            if j < length and tokens[j][0] == "punct" and tokens[j][1] == "<":
                j = _skip_angle(tokens, j)
            if j >= length or tokens[j][0] != "punct" or tokens[j][1] != "(":
                i += 1
                continue
            close = _match_forward(tokens, j, "(", ")")
            params = _count_params(tokens, j, close)
            m = close + 1
            while m < length and not (tokens[m][0] == "punct" and tokens[m][1] in ("{", ";", "=", ")")):
                m += 1
            if m >= length or tokens[m][1] != "{":
                i += 1
                continue
            body_end = _match_forward(tokens, m, "{", "}")
            if name is None:
                name = _infer_assigned_name(tokens, i) or "(匿名函数)"
            add(name, i, m, body_end, params, is_async, "function")
            i += 1
            continue

        if kind == "punct" and value == "=>":
            j = i - 1
            if j < 0:
                i += 1
                continue
            if tokens[j][0] == "punct" and tokens[j][1] == ")":
                open_idx = _match_backward(tokens, j, "(", ")")
                if open_idx is None:
                    i += 1
                    continue
                header_idx = open_idx
                params = _count_params(tokens, open_idx, j)
            elif tokens[j][0] == "id" and tokens[j][1] not in JS_KEYWORDS:
                header_idx = j
                params = 1
            else:
                i += 1
                continue

            k = header_idx - 1
            is_async = False
            if k >= 0 and tokens[k][0] == "id" and tokens[k][1] == "async":
                is_async = True
                k -= 1
            name = None
            if k >= 1 and tokens[k][0] == "punct" and tokens[k][1] in ("=", ":"):
                prev = tokens[k - 1]
                if prev[0] == "id" and prev[1] not in JS_KEYWORDS:
                    name = prev[1]
            elif k >= 1 and tokens[k][0] == "punct" and tokens[k][1] == "(":
                prev = tokens[k - 1]
                if prev[0] == "id" and prev[1] not in JS_KEYWORDS:
                    name = prev[1] + " 回调"
            if name is None:
                name = "(匿名箭头函数)"

            m = i + 1
            if m < length and tokens[m][0] == "punct" and tokens[m][1] == "{":
                body_start = m
                body_end = _match_forward(tokens, m, "{", "}")
            else:
                depth = 0
                j2 = m
                while j2 < length:
                    k2, v2, _ = tokens[j2]
                    if k2 == "punct":
                        if v2 in ("(", "[", "{"):
                            depth += 1
                        elif v2 in (")", "]", "}"):
                            if depth == 0:
                                break
                            depth -= 1
                        elif v2 in (";", ",") and depth == 0:
                            break
                    j2 += 1
                body_start = m
                body_end = max(m, j2 - 1)

            add(name, header_idx, body_start, body_end, params, is_async, "arrow")
            i += 1
            continue

        i += 1

    for body_open, body_close, class_name in class_ranges:
        depth = 0
        i = body_open + 1
        while i < body_close:
            kind, value, line = tokens[i]
            if kind == "punct":
                if value in ("{", "(", "["):
                    depth += 1
                elif value in ("}", ")", "]"):
                    depth -= 1
                i += 1
                continue
            if depth != 0 or kind != "id":
                i += 1
                continue

            j = i
            while j < body_close and tokens[j][0] == "id" and tokens[j][1] in JS_MODIFIERS:
                j += 1
            while j < body_close and tokens[j][0] == "punct" and tokens[j][1] in ("*", "#", "@"):
                j += 1
            if j >= body_close or tokens[j][0] != "id" or tokens[j][1] in JS_KEYWORDS:
                i += 1
                continue
            method_name = tokens[j][1]
            k = j + 1
            if k < body_close and tokens[k][0] == "punct" and tokens[k][1] == "<":
                k = _skip_angle(tokens, k)
            if k >= body_close or tokens[k][0] != "punct" or tokens[k][1] != "(":
                i += 1
                continue
            close = _match_forward(tokens, k, "(", ")")
            params = _count_params(tokens, k, close)
            m = close + 1
            if m < body_close and tokens[m][0] == "punct" and tokens[m][1] == ":":
                m += 1
                limit = min(body_close, m + 60)
                while m < limit and not (tokens[m][0] == "punct" and tokens[m][1] in ("{", ";", "=")):
                    if (tokens[m][0] == "id" and m + 1 < body_close
                            and tokens[m + 1][0] == "punct" and tokens[m + 1][1] == "("):
                        break
                    m += 1
            if m >= body_close or tokens[m][0] != "punct" or tokens[m][1] != "{":
                i = j + 1
                continue
            body_end = _match_forward(tokens, m, "{", "}")
            is_async = j > 0 and tokens[j - 1][0] == "id" and tokens[j - 1][1] == "async"
            add(class_name + "." + method_name, j, m, body_end, params, is_async, "method")
            i = j + 1

    return found


def _js_function_metrics(tokens, owner, fid, start, end):
    """在函数体区间内统计近似圈复杂度与最大嵌套深度（跳过嵌套函数体）。"""
    complexity = 1
    control_stack = []
    max_depth = 0
    brace = 0
    pending = False

    for idx in range(start, min(end + 1, len(tokens))):
        if owner[idx] != fid:
            continue
        kind, value, _ = tokens[idx]
        if kind == "id":
            if value in JS_DECISION_KEYWORDS:
                complexity += 1
            if value in JS_NESTING_KEYWORDS:
                pending = True
            continue
        if kind != "punct":
            continue

        if value in ("&&", "||", "??"):
            complexity += 1
        elif value == "?":
            nxt = tokens[idx + 1] if idx + 1 < len(tokens) else None
            if not (nxt is not None and nxt[0] == "punct" and nxt[1] in (":", ".", "?.")):
                complexity += 1
        elif value == "{":
            brace += 1
            if pending:
                control_stack.append(brace)
                pending = False
                if len(control_stack) > max_depth:
                    max_depth = len(control_stack)
        elif value == "}":
            brace -= 1
            while control_stack and control_stack[-1] > brace:
                control_stack.pop()
            if brace < 0:
                brace = 0
        elif value == ";":
            pending = False

    return complexity, max_depth


def analyze_js(text):
    """返回 (函数指标列表, 依赖说明符列表)。解析失败不会抛异常。"""
    try:
        tokens = tokenize_js(text)
    except Exception:  # noqa: BLE001
        return [], []

    imports = extract_js_imports(tokens)
    raw_functions = _extract_js_functions(tokens)
    if not raw_functions:
        return [], imports

    owner = [-1] * len(tokens)
    order = sorted(range(len(raw_functions)), key=lambda k: -(
        raw_functions[k]["body_end"] - raw_functions[k]["body_start"]))
    for fid in order:
        func = raw_functions[fid]
        for idx in range(func["body_start"], min(func["body_end"] + 1, len(tokens))):
            owner[idx] = fid

    functions = []
    for fid, func in enumerate(raw_functions):
        complexity, depth = _js_function_metrics(
            tokens, owner, fid, func["body_start"], func["body_end"])
        functions.append({
            "name": func["name"],
            "line": func["line"],
            "end_line": func["end_line"],
            "lines": func["lines"],
            "complexity": complexity,
            "depth": depth,
            "params": func["params"],
            "async": func["async"],
            "docstring": func["docstring"],
        })
    return functions, imports


# --------------------------------------------------------------------------
# C / C++ #include 提取
# --------------------------------------------------------------------------
def extract_c_includes(text):
    """提取 #include 指令：引号形式视为仓库内部候选，尖括号形式只登记不解析。"""
    imports = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        match = INCLUDE_RE.match(raw)
        if not match:
            continue
        quoted, system = match.group(1), match.group(2)
        module = quoted if quoted is not None else system
        imports.append({
            "kind": "include",
            "module": module.strip(),
            "level": 1 if quoted is not None else 0,
            "names": [],
            "line": line_no,
        })
    return imports


# --------------------------------------------------------------------------
# 文件级复杂度估算（Python 走 AST，其余语言走「去注释/字符串 + 正则 + 大括号」）
# --------------------------------------------------------------------------
C_LIKE_BRANCH_RE = re.compile(
    r"\b(?:if|elif|else\s+if|for|while|switch|case|catch|except|foreach)\b|&&|\|\||\?\?"
)
C_LIKE_FUNCTION_RE = re.compile(
    r"(?m)^[^\S\n]*[A-Za-z_][\w\s:<>,*&\[\]]*?\b([A-Za-z_]\w*)\s*\(([^(){};]*)\)\s*(?:const\s*)?\{"
)
C_CONTROL_KEYWORDS = {
    "if", "else", "for", "while", "switch", "catch", "return", "do", "try",
    "case", "sizeof", "foreach", "using", "lock", "synchronized",
}
_STRIP_PATTERN_CACHE = {}


def _blank(segment):
    """用空格替换片段内容，但保留换行，保证后续按行定位仍然准确。"""
    if "\n" not in segment:
        return " " * len(segment)
    return "".join("\n" if ch == "\n" else " " for ch in segment)


def _strip_pattern(family):
    pattern = _STRIP_PATTERN_CACHE.get(family)
    if pattern is not None or family in _STRIP_PATTERN_CACHE:
        return pattern
    rules = FAMILY_RULES.get(family, FAMILY_RULES["none"])
    parts = [re.escape(start) for start, _ in rules["block"]]
    parts += [re.escape(token) for token in rules["line"]]
    if rules["quotes"]:
        parts.append("[" + re.escape("".join(sorted(set(rules["quotes"])))) + "]")
    pattern = re.compile("|".join(parts)) if parts else None
    _STRIP_PATTERN_CACHE[family] = pattern
    return pattern


def strip_code_text(text, family):
    """去掉注释与字符串字面量，只保留可用于分支/大括号统计的代码骨架。"""
    pattern = _strip_pattern(family)
    if pattern is None:
        return text
    rules = FAMILY_RULES.get(family, FAMILY_RULES["none"])
    block_map = {start: end for start, end in rules["block"]}
    line_tokens = set(rules["line"])
    quotes = set(rules["quotes"])

    out = []
    pos = 0
    length = len(text)
    while pos < length:
        match = pattern.search(text, pos)
        if match is None:
            out.append(text[pos:])
            break
        start = match.start()
        token = match.group(0)
        out.append(text[pos:start])
        if token in block_map:
            end_token = block_map[token]
            end = text.find(end_token, match.end())
            end = length if end == -1 else end + len(end_token)
            out.append(_blank(text[start:end]))
            pos = end
        elif token in line_tokens:
            end = text.find("\n", match.end())
            end = length if end == -1 else end
            out.append(_blank(text[start:end]))
            pos = end
        elif token in quotes:
            cursor = match.end()
            while cursor < length:
                ch = text[cursor]
                if ch == "\\":
                    cursor += 2
                    continue
                if ch == token:
                    cursor += 1
                    break
                if ch == "\n":
                    break
                cursor += 1
            cursor = min(cursor, length)
            out.append(_blank(text[start:cursor]))
            pos = cursor
        else:
            out.append(token)
            pos = match.end()
    return "".join(out)


def estimate_branch_points(code_text):
    """统计分支点：if / for / while / switch / case / catch / except / && / || / ??。"""
    return len(C_LIKE_BRANCH_RE.findall(code_text))


def count_python_decisions(tree):
    """用 AST 精确统计整个模块的分支点数量。"""
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, DECISION_NODES):
            count += 1
        elif isinstance(node, ast.BoolOp):
            count += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            count += 1 + len(node.ifs)
        elif _MATCH_NODE and isinstance(node, ast.match_case):
            count += 1
    return count


def scan_c_like_functions(code_text):
    """用「函数头正则 + 大括号配对」估算 C/C++ 等语言的函数区间。"""
    functions = []
    if not code_text:
        return functions
    line_starts = [0]
    for idx, ch in enumerate(code_text):
        if ch == "\n":
            line_starts.append(idx + 1)

    def line_of(offset):
        return bisect.bisect_right(line_starts, offset)

    for match in C_LIKE_FUNCTION_RE.finditer(code_text):
        name = match.group(1)
        if name in C_CONTROL_KEYWORDS:
            continue
        brace = match.end() - 1
        depth = 0
        cursor = brace
        length = len(code_text)
        while cursor < length:
            ch = code_text[cursor]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            cursor += 1
        end = min(cursor, length - 1)
        start_line = line_of(match.start())
        end_line = line_of(end)
        functions.append({
            "name": name,
            "line": start_line,
            "end_line": end_line,
            "lines": max(1, end_line - start_line + 1),
        })
    return functions


def build_file_complexity(text, ext, family, functions, decisions=None):
    """返回 (估算圈复杂度, 函数数量, 最长函数行数)。"""
    if ext in PY_EXTENSIONS:
        if decisions is None:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    tree = ast.parse(text)
                decisions = count_python_decisions(tree)
            except (SyntaxError, ValueError, RecursionError):
                decisions = estimate_branch_points(strip_code_text(text, "py"))
        return 1 + decisions, len(functions), max((f["lines"] for f in functions), default=0)

    code_text = strip_code_text(text, family)
    if not functions and family == "c":
        functions = scan_c_like_functions(code_text)
    return 1 + estimate_branch_points(code_text), len(functions), max(
        (f["lines"] for f in functions), default=0)


# --------------------------------------------------------------------------
# 债务（TODO / FIXME）识别
# --------------------------------------------------------------------------
def infer_priority(tag, text):
    mark = PRIORITY_MARK_RE.search(text)
    if mark:
        level = int(mark.group(1))
        return (0 if level <= 1 else 1 if level == 2 else 2), "显式标记 P%d" % level
    if tag in HIGH_TAGS:
        return 0, "%s 标记" % tag
    lowered = text.lower()
    for kw in HIGH_KEYWORDS:
        if kw in lowered:
            return 0, "关键词「%s」" % kw
    for kw in LOW_KEYWORDS:
        if kw in lowered:
            return 2, "关键词「%s」" % kw
    return 1, "TODO 默认优先级"


def make_debt_item(rel, line, tag, text, assignee=""):
    tag = tag.upper()
    clean = re.sub(r"\s+", " ", (text or "").strip())
    clean = clean.strip(" \t*/->#|").strip()
    if len(clean) > 240:
        clean = clean[:240] + "…"
    priority, reason = infer_priority(tag, clean)
    owner = OWNER_RE.search(clean)
    return {
        "file": rel,
        "line": line,
        "tag": tag,
        "text": clean,
        "priority": priority,
        "priority_label": PRIORITY_LABELS[priority],
        "priority_reason": reason,
        "owner": owner.group(1) if owner else assignee,
    }


def extract_debt(rel, comments):
    items = []
    for line_no, comment_text in comments:
        for match in TAG_RE.finditer(comment_text):
            before = comment_text[:match.start()].strip()
            after = comment_text[match.end():].lstrip()
            if after and after[0] in TAG_ENUM_CHARS:
                continue

            assignee = ""
            if after.startswith("("):
                close = after.find(")")
                if 0 < close <= 25:
                    candidate = after[1:close].strip()
                    if candidate and " " not in candidate:
                        assignee = candidate
                        after = after[close + 1:].lstrip()

            at_start = not before or all(ch in TAG_DECORATIONS for ch in before)
            at_end = not after
            has_separator = bool(after) and after[0] in TAG_SEPARATORS
            if not (at_start or at_end or has_separator):
                continue
            text = after.lstrip(TAG_SEPARATORS).strip() if has_separator else after
            items.append(make_debt_item(rel, line_no, match.group(1), text, assignee))
    return items


# --------------------------------------------------------------------------
# 单文件分析
# --------------------------------------------------------------------------
def decode_bytes(raw):
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def analyze_file(abs_path, rel_path, file_name):
    ext = os.path.splitext(file_name)[1].lower()
    if not ext and file_name.lower() in ("dockerfile", "makefile"):
        ext = "." + file_name.lower()
    language, family, is_code = EXT_TABLE.get(ext, ("其他", "none", False))

    record = {
        "rel": rel_path,
        "name": file_name,
        "ext": ext or "(无扩展名)",
        "language": language,
        "is_code": is_code,
        "bytes": 0,
        "lines_total": 0,
        "lines_code": 0,
        "lines_comment": 0,
        "lines_blank": 0,
        "functions": [],
        "debt": [],
        "imports": [],
        "complexity": 0,
        "function_count": 0,
        "max_function_lines": 0,
        "parse_error": None,
        "skipped": None,
    }

    try:
        size = os.path.getsize(abs_path)
    except OSError:
        record["skipped"] = "无法读取文件属性"
        return record
    record["bytes"] = size

    if size > MAX_FILE_BYTES:
        record["skipped"] = "超过 %d MB，未读取内容" % (MAX_FILE_BYTES // (1024 * 1024))
        return record

    try:
        with open(abs_path, "rb") as handle:
            raw = handle.read()
    except OSError:
        record["skipped"] = "读取失败"
        return record

    if b"\x00" in raw[:8192]:
        record["skipped"] = "二进制文件"
        return record

    text = decode_bytes(raw)
    functions = []
    docstrings = []
    decisions = None
    try:
        if ext in PY_EXTENSIONS:
            functions, parse_error, docstrings, imports, decisions = analyze_python(text)
            record["functions"] = functions
            record["parse_error"] = parse_error
            record["imports"] = imports
            total, code, comment, blank, comments = classify_python_lines(text, docstrings)
        else:
            if ext in JS_EXTENSIONS:
                functions, imports = analyze_js(text)
                record["functions"] = functions
                record["imports"] = imports
            elif ext in CPP_EXTENSIONS:
                record["imports"] = extract_c_includes(text)
            total, code, comment, blank, comments = classify_generic_lines(text, family)
    except Exception as exc:  # noqa: BLE001 - 单文件异常不应中断整仓扫描
        record["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
        try:
            total, code, comment, blank, comments = classify_generic_lines(text, "none")
        except Exception:  # noqa: BLE001
            total, code, comment, blank, comments = 0, 0, 0, 0, []

    record["lines_total"] = total
    record["lines_code"] = code
    record["lines_comment"] = comment
    record["lines_blank"] = blank
    record["debt"] = extract_debt(rel_path, comments)

    if is_code:
        try:
            complexity, func_count, max_fn_lines = build_file_complexity(
                text, ext, family, record["functions"], decisions)
        except Exception:  # noqa: BLE001 - 复杂度估算失败不影响其它指标
            complexity, func_count, max_fn_lines = 0, len(record["functions"]), 0
        record["complexity"] = complexity
        record["function_count"] = func_count
        record["max_function_lines"] = max_fn_lines
    return record


# --------------------------------------------------------------------------
# 目录树（Treemap）
# --------------------------------------------------------------------------
def build_tree(root_name, records, max_depth=4, top_n=16):
    def new_node(name, path, is_file=False):
        return {
            "name": name,
            "path": path,
            "value": 0,
            "files": 0,
            "code_lines": 0,
            "is_file": is_file,
            "children": {},
        }

    def add(node, value, code_lines):
        node["value"] += value
        node["files"] += 1
        node["code_lines"] += code_lines

    root = new_node(root_name, "")
    for rec in records:
        if rec["skipped"] and rec["lines_total"] == 0:
            continue
        value = rec["lines_code"] if rec["is_code"] else rec["lines_total"]
        if value <= 0:
            continue
        parts = rec["rel"].split("/")
        node = root
        add(node, value, rec["lines_code"])
        for depth, part in enumerate(parts[:-1]):
            if depth >= max_depth:
                break
            child = node["children"].get(part)
            if child is None:
                child = new_node(part, "/".join(parts[: depth + 1]))
                node["children"][part] = child
            node = child
            add(node, value, rec["lines_code"])
        leaf_name = parts[-1]
        leaf = node["children"].get(leaf_name)
        if leaf is None:
            leaf = new_node(leaf_name, rec["rel"], is_file=True)
            node["children"][leaf_name] = leaf
        add(leaf, value, rec["lines_code"])

    def to_dict(node, depth):
        item = {
            "name": node["name"],
            "path": node["path"],
            "value": node["value"],
            "files": node["files"],
            "code_lines": node["code_lines"],
            "is_file": node["is_file"],
        }
        if depth >= max_depth or not node["children"]:
            return item
        children = sorted(node["children"].values(), key=lambda c: -c["value"])
        keep = children[:top_n]
        rest = children[top_n:]
        item["children"] = [to_dict(child, depth + 1) for child in keep]
        if rest:
            item["children"].append({
                "name": "其他 (%d 项)" % len(rest),
                "path": node["path"],
                "value": sum(c["value"] for c in rest),
                "files": sum(c["files"] for c in rest),
                "code_lines": sum(c["code_lines"] for c in rest),
                "is_file": False,
                "is_other": True,
            })
        return item

    return to_dict(root, 0)


# --------------------------------------------------------------------------
# 健康度评分
# --------------------------------------------------------------------------
def clamp(value, low=0.0, high=100.0):
    return max(low, min(high, value))


def compute_health(stats):
    func_count = stats["function_count"]
    avg_complexity = stats["avg_complexity"]
    over_ratio = stats["over_threshold"] / func_count if func_count else 0.0
    large_ratio = stats["large_files"] / stats["text_files"] if stats["text_files"] else 0.0
    debt_per_kloc = stats["debt_total"] / max(1.0, stats["code_lines"] / 1000.0)
    parse_ratio = stats["parse_errors"] / stats["python_files"] if stats["python_files"] else 0.0
    max_depth = stats["max_depth"]

    dimensions = [
        {
            "name": "复杂度控制",
            "score": round(clamp(100 - clamp((avg_complexity - 4) * 6, 0, 50)
                                 - clamp(over_ratio * 100 * 1.5, 0, 50)), 1),
            "weight": 0.30,
            "detail": "平均圈复杂度 %.1f，%d 个函数超过 %d" % (
                avg_complexity, stats["over_threshold"], COMPLEXITY_WARN),
        },
        {
            "name": "债务密度",
            "score": round(clamp(100 - clamp(debt_per_kloc * 8, 0, 100)), 1),
            "weight": 0.25,
            "detail": "每千行代码 %.1f 条 TODO/FIXME" % debt_per_kloc,
        },
        {
            "name": "文件体量",
            "score": round(clamp(100 - clamp(large_ratio * 100 * 2.5, 0, 100)), 1),
            "weight": 0.15,
            "detail": "%d 个文件超过 %d 行" % (stats["large_files"], LARGE_FILE_LINES),
        },
        {
            "name": "嵌套结构",
            "score": round(clamp(100 - clamp((max_depth - 3) * 15, 0, 100)), 1),
            "weight": 0.15,
            "detail": "最大嵌套深度 %d" % max_depth,
        },
        {
            "name": "可解析性",
            "score": round(clamp(100 - clamp(parse_ratio * 100 * 3, 0, 100)), 1),
            "weight": 0.15,
            "detail": "%d 个 Python 文件解析失败" % stats["parse_errors"],
        },
    ]

    score = sum(d["score"] * d["weight"] for d in dimensions)
    score = round(clamp(score), 1)
    if score >= 90:
        grade, label = "A", "优秀"
    elif score >= 80:
        grade, label = "B", "良好"
    elif score >= 70:
        grade, label = "C", "一般"
    elif score >= 60:
        grade, label = "D", "偏弱"
    else:
        grade, label = "E", "高风险"

    warnings = []
    if stats["over_threshold"]:
        warnings.append("有 %d 个函数圈复杂度超过 %d，建议拆分职责并补充单元测试。" % (
            stats["over_threshold"], COMPLEXITY_WARN))
    if stats["max_depth"] > DEPTH_WARN:
        warnings.append("最大嵌套深度达 %d 层，建议用卫语句或提前返回降低嵌套。" % stats["max_depth"])
    if stats["large_files"]:
        warnings.append("存在 %d 个超过 %d 行的大文件，建议按职责拆分为多个模块。" % (
            stats["large_files"], LARGE_FILE_LINES))
    if stats["debt_high"]:
        warnings.append("高优先级债务 %d 条，建议优先排期清理。" % stats["debt_high"])
    if stats["parse_errors"]:
        warnings.append("%d 个 Python 文件无法解析，指标可能不完整。" % stats["parse_errors"])
    if not warnings:
        warnings.append("各项指标均在阈值内，保持当前节奏即可。")

    return {
        "score": score,
        "grade": grade,
        "grade_label": label,
        "dimensions": dimensions,
        "warnings": warnings,
    }


# --------------------------------------------------------------------------
# 模块依赖关系图
# --------------------------------------------------------------------------
def find_strongly_connected(adjacency):
    """迭代版 Tarjan，返回所有节点数 >= 2 的强连通分量（每个分量即一组循环依赖）。"""
    index = {}
    low = {}
    on_stack = {}
    stack = []
    components = []
    counter = 0

    for start in sorted(adjacency):
        if start in index:
            continue
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack[start] = True
        work = [(start, iter(sorted(adjacency.get(start, ()))))]

        while work:
            node, iterator = work[-1]
            pushed = False
            for nxt in iterator:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack[nxt] = True
                    work.append((nxt, iter(sorted(adjacency.get(nxt, ())))))
                    pushed = True
                    break
                if on_stack.get(nxt):
                    low[node] = min(low[node], index[nxt])
            if pushed:
                continue

            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack[member] = False
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    components.append(sorted(component))
    return components


def find_cycle_path(adjacency, component):
    """在强连通分量内找一条经过分量起点的最短闭环，用于给出可读的依赖链路。"""
    members = set(component)
    start = component[0]
    previous = {start: None}
    queue = [start]
    while queue:
        node = queue.pop(0)
        for nxt in sorted(adjacency.get(node, ())):
            if nxt in members and nxt not in previous:
                previous[nxt] = node
                queue.append(nxt)
    for node in sorted(previous):
        if node != start and start in adjacency.get(node, ()):
            path = [node]
            while previous[path[-1]] is not None:
                path.append(previous[path[-1]])
            path.reverse()
            return path + [start]
    return [start]


def detect_cycles(adjacency):
    """返回循环依赖清单：每项包含成员文件与一条代表性闭环路径。"""
    cycles = []
    for component in find_strongly_connected(adjacency):
        cycles.append({
            "files": component,
            "size": len(component),
            "path": find_cycle_path(adjacency, component),
        })
    cycles.sort(key=lambda item: (-item["size"], item["files"][0]))
    return cycles


def god_file_advice(in_degree, out_degree):
    reasons = []
    advice = []
    if out_degree >= GOD_FAN_OUT:
        reasons.append("高扇出：直接依赖 %d 个模块" % out_degree)
        advice.append("引入门面或服务层收敛依赖，按领域拆分为多个职责单一的模块")
    if in_degree >= GOD_FAN_IN:
        reasons.append("高扇入：被 %d 个模块依赖" % in_degree)
        advice.append("拆出稳定的接口层与实现层，避免改动波及全仓")
    return reasons, advice


def build_coupling(edges, in_degree, out_degree):
    """返回耦合度分析：循环依赖、双向依赖与上帝文件。"""
    adjacency = {}
    for source, target in edges:
        adjacency.setdefault(source, set()).add(target)

    cycles = detect_cycles(adjacency)
    truncated = len(cycles) > MAX_CYCLE_ITEMS
    cycles = cycles[:MAX_CYCLE_ITEMS]

    cycle_of = {}
    for idx, cycle in enumerate(cycles):
        for rel in cycle["files"]:
            cycle_of.setdefault(rel, idx)

    bidirectional = sorted({
        tuple(sorted((source, target)))
        for (source, target) in edges
        if source != target and (target, source) in edges
    })

    god_files = []
    for rel in sorted(set(in_degree) | set(out_degree)):
        reasons, advice = god_file_advice(in_degree.get(rel, 0), out_degree.get(rel, 0))
        if not reasons:
            continue
        god_files.append({
            "id": rel,
            "name": rel.split("/")[-1],
            "in_degree": in_degree.get(rel, 0),
            "out_degree": out_degree.get(rel, 0),
            "reasons": reasons,
            "advice": "；".join(advice) + "。",
            "in_cycle": rel in cycle_of,
        })
    god_files.sort(key=lambda item: (-(item["in_degree"] + item["out_degree"]), item["id"]))
    god_files = god_files[:MAX_GOD_ITEMS]

    for cycle in cycles:
        chain = " → ".join(cycle["path"])
        cycle["advice"] = (
            "把公共逻辑下沉到独立模块，或用事件 / 回调反转依赖方向，打破闭环：%s。" % chain
        )

    return {
        "cycles": cycles,
        "bidirectional": [{"a": a, "b": b} for a, b in bidirectional],
        "god_files": god_files,
        "cycle_of": cycle_of,
        "stats": {
            "cycle_count": len(cycles),
            "cycle_files": len(cycle_of),
            "bidirectional_count": len(bidirectional),
            "god_count": len(god_files),
            "truncated": truncated,
        },
        "thresholds": {"fan_in": GOD_FAN_IN, "fan_out": GOD_FAN_OUT},
    }


def build_dependency_graph(records):
    """把 Python / JS / TS 的相对模块引用解析成仓库内部的依赖边。"""
    rel_set = {rec["rel"] for rec in records}

    py_modules = {}
    py_suffixes = {}
    for rec in records:
        ext = rec["ext"]
        if ext not in PY_EXTENSIONS:
            continue
        rel = rec["rel"]
        base = rel[: -len(ext)] if ext and rel.endswith(ext) else rel
        parts = base.split("/")
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            continue
        py_modules.setdefault(".".join(parts), rel)
        for start in range(len(parts)):
            py_suffixes.setdefault(".".join(parts[start:]), set()).add(rel)

    def lookup_path(parts):
        base = "/".join(parts)
        if not base:
            return None
        for candidate in (base + ".py", base + "/__init__.py", base + ".pyw", base + ".pyi"):
            if candidate in rel_set:
                return candidate
        return None

    def resolve_python(spec, importer_rel):
        module = spec.get("module") or ""
        level = spec.get("level") or 0
        names = spec.get("names") or []
        if level > 0:
            base_parts = importer_rel.split("/")[:-1]
            up = level - 1
            if up > len(base_parts):
                return None
            if up:
                base_parts = base_parts[: len(base_parts) - up]
            parts = base_parts + (module.split(".") if module else [])
            target = lookup_path(parts)
            if target:
                return target
            for name in names:
                target = lookup_path(parts + [name])
                if target:
                    return target
            return None
        if not module:
            return None
        if module in py_modules:
            return py_modules[module]
        matches = py_suffixes.get(module)
        if matches and len(matches) == 1:
            return next(iter(matches))
        return None

    def resolve_js(spec, importer_rel):
        module = spec.get("module") or ""
        if not module.startswith("."):
            return None
        target = posixpath.normpath(posixpath.join(posixpath.dirname(importer_rel), module))
        if target.startswith("..") or target.startswith("/") or target == ".":
            return None
        candidates = [target]
        for ext in JS_RESOLVE_EXTENSIONS:
            candidates.append(target + ext)
        stem, ext = posixpath.splitext(target)
        if ext in (".js", ".jsx", ".mjs", ".cjs"):
            for alt in (".ts", ".tsx", ".mts", ".cts"):
                candidates.append(stem + alt)
        for ext in JS_RESOLVE_EXTENSIONS:
            candidates.append(target + "/index" + ext)
        for candidate in candidates:
            if candidate in rel_set:
                return candidate
        return None

    def resolve_c(spec, importer_rel):
        """解析引号形式 #include：先相对当前文件，再试 include/ src/ 等常见头文件根。"""
        if (spec.get("level") or 0) == 0:
            return None
        module = (spec.get("module") or "").strip().replace("\\", "/")
        if not module or ":" in module or module.startswith("/"):
            return None
        candidates = []
        relative = posixpath.normpath(
            posixpath.join(posixpath.dirname(importer_rel), module))
        if not relative.startswith(".."):
            candidates.append(relative)
        for root in ("", "include/", "inc/", "src/", "headers/"):
            candidates.append(posixpath.normpath(root + module))
        for candidate in candidates:
            if candidate in rel_set:
                return candidate
        return None

    edges = {}
    unresolved = 0
    for rec in records:
        specs = rec.get("imports") or []
        if not specs:
            continue
        is_py = rec["ext"] in PY_EXTENSIONS
        is_js = rec["ext"] in JS_EXTENSIONS
        is_cpp = rec["ext"] in CPP_EXTENSIONS
        if not (is_py or is_js or is_cpp):
            continue
        resolver = resolve_python if is_py else (resolve_js if is_js else resolve_c)
        for spec in specs:
            if is_cpp and (spec.get("level") or 0) == 0:
                continue  # <系统头文件> 不计入仓库内部依赖
            target = resolver(spec, rec["rel"])
            if not target or target == rec["rel"]:
                unresolved += 1
                continue
            edges.setdefault((rec["rel"], target), spec.get("kind", "import"))

    in_degree = {}
    out_degree = {}
    for source, target in edges:
        out_degree[source] = out_degree.get(source, 0) + 1
        in_degree[target] = in_degree.get(target, 0) + 1

    coupling = build_coupling(edges, in_degree, out_degree)
    cycle_of = coupling.pop("cycle_of")
    god_ids = {item["id"] for item in coupling["god_files"]}

    by_rel = {rec["rel"]: rec for rec in records}
    nodes = []
    for rel in set(in_degree) | set(out_degree):
        rec = by_rel.get(rel, {})
        nodes.append({
            "id": rel,
            "name": rec.get("name") or rel.split("/")[-1],
            "dir": posixpath.dirname(rel),
            "language": rec.get("language") or "其他",
            "lines": rec.get("lines_total", 0),
            "in_degree": in_degree.get(rel, 0),
            "out_degree": out_degree.get(rel, 0),
            "degree": in_degree.get(rel, 0) + out_degree.get(rel, 0),
            "in_cycle": rel in cycle_of,
            "is_god": rel in god_ids,
        })
    nodes.sort(key=lambda node: (-node["degree"], node["id"]))

    truncated = len(nodes) > MAX_DEP_NODES
    nodes = nodes[:MAX_DEP_NODES]
    kept = {node["id"] for node in nodes}

    links = [
        {
            "source": source,
            "target": target,
            "kind": kind,
            "cycle": cycle_of.get(source) is not None and cycle_of.get(source) == cycle_of.get(target),
        }
        for (source, target), kind in edges.items()
        if source in kept and target in kept
    ]
    if len(links) > MAX_DEP_EDGES:
        links = links[:MAX_DEP_EDGES]
        truncated = True

    hubs_in = [n for n in sorted(nodes, key=lambda n: (-n["in_degree"], -n["degree"], n["id"]))
               if n["in_degree"] > 0][:MAX_HUB_ITEMS]
    hubs_out = [n for n in sorted(nodes, key=lambda n: (-n["out_degree"], -n["degree"], n["id"]))
                if n["out_degree"] > 0][:MAX_HUB_ITEMS]

    def hub_item(node):
        return {
            "id": node["id"],
            "name": node["name"],
            "language": node["language"],
            "in_degree": node["in_degree"],
            "out_degree": node["out_degree"],
        }

    return {
        "nodes": nodes,
        "links": links,
        "stats": {
            "files": len(nodes),
            "edges": len(links),
            "unresolved": unresolved,
            "truncated": truncated,
        },
        "hubs": {
            "in": [hub_item(node) for node in hubs_in],
            "out": [hub_item(node) for node in hubs_out],
        },
        "coupling": coupling,
        "_degrees": {"in": in_degree, "out": out_degree},
    }


# --------------------------------------------------------------------------
# 复杂度与异味热点
# --------------------------------------------------------------------------
def hotspot_level(risk):
    for threshold, label in HOTSPOT_LEVELS:
        if risk >= threshold:
            return label
    return "健康"


def hotspot_risk(lines_code, complexity, fan_in, fan_out):
    """综合体积、圈复杂度与扇入扇出的热点风险分（0–100，对数归一化）。"""
    size_norm = min(1.0, math.log10(1 + max(0, lines_code)) / math.log10(1 + 1200))
    cx_norm = min(1.0, math.log10(1 + max(0, complexity)) / math.log10(1 + 120))
    fan_norm = min(1.0, math.log10(1 + max(0, fan_in + fan_out)) / math.log10(1 + 24))
    return round(100 * (0.40 * cx_norm + 0.30 * size_norm + 0.30 * fan_norm), 1)


def build_hotspots(records, degrees, coupling):
    """按热点风险分从高到低返回文件榜单（含代码异味与重构建议）。"""
    in_degree = degrees.get("in") or {}
    out_degree = degrees.get("out") or {}
    cycle_files = {rel for cycle in coupling.get("cycles", []) for rel in cycle["files"]}

    items = []
    for rec in records:
        if not rec.get("is_code"):
            continue
        if rec.get("skipped") and rec["lines_total"] == 0:
            continue

        rel = rec["rel"]
        complexity = rec.get("complexity", 0)
        fan_in = in_degree.get(rel, 0)
        fan_out = out_degree.get(rel, 0)
        if complexity <= 1 and not rec.get("function_count") and not fan_in and not fan_out:
            continue  # 纯数据 / 样式文件没有分支也没有依赖，不构成热点
        risk = hotspot_risk(rec["lines_code"], complexity, fan_in, fan_out)

        smells = []
        advice = []
        if complexity >= FILE_COMPLEXITY_WARN:
            smells.append("估算圈复杂度 %d（阈值 %d）" % (complexity, FILE_COMPLEXITY_WARN))
            advice.append("把分支密集的函数拆成小函数，或用表驱动 / 策略对象替代长 if 链")
        if rec.get("max_function_lines", 0) >= LONG_FUNCTION_LINES:
            smells.append("最长函数 %d 行（阈值 %d）" % (rec["max_function_lines"], LONG_FUNCTION_LINES))
            advice.append("按步骤拆分子函数，并为拆分后的分支补齐单元测试")
        if rec["lines_total"] > LARGE_FILE_LINES:
            smells.append("文件 %d 行，超过 %d 行阈值" % (rec["lines_total"], LARGE_FILE_LINES))
            advice.append("按领域把文件拆成多个职责单一的模块")
        if rec.get("function_count", 0) >= MANY_FUNCTIONS_WARN:
            smells.append("函数数量 %d（阈值 %d）" % (rec["function_count"], MANY_FUNCTIONS_WARN))
            advice.append("按职责把函数分组到多个文件")
        if fan_out >= GOD_FAN_OUT:
            smells.append("高扇出：依赖 %d 个模块" % fan_out)
            advice.append("引入门面 / 服务层收敛依赖，必要时用依赖注入解耦")
        if fan_in >= GOD_FAN_IN:
            smells.append("高扇入：被 %d 个模块依赖" % fan_in)
            advice.append("拆出稳定的接口层与实现层，降低改动波及面")
        if rel in cycle_files:
            smells.append("处于循环依赖环中")
            advice.append("把公共逻辑下沉到独立模块，或反转依赖方向打破闭环")

        items.append({
            "file": rel,
            "name": rec["name"],
            "language": rec["language"],
            "lines_total": rec["lines_total"],
            "lines_code": rec["lines_code"],
            "function_count": rec.get("function_count", 0),
            "max_function_lines": rec.get("max_function_lines", 0),
            "complexity": complexity,
            "fan_in": fan_in,
            "fan_out": fan_out,
            "risk": risk,
            "level": hotspot_level(risk),
            "smells": smells,
            "advice": "；".join(advice) + "。" if advice else "指标健康，保持当前节奏。",
        })

    items.sort(key=lambda item: (-item["risk"], -item["complexity"], item["file"]))
    truncated = len(items) > MAX_HOTSPOT_ITEMS
    return {
        "items": items[:MAX_HOTSPOT_ITEMS],
        "total": len(items),
        "truncated": truncated,
        "thresholds": {
            "file_complexity": FILE_COMPLEXITY_WARN,
            "long_function_lines": LONG_FUNCTION_LINES,
            "large_file_lines": LARGE_FILE_LINES,
            "many_functions": MANY_FUNCTIONS_WARN,
            "fan_in": GOD_FAN_IN,
            "fan_out": GOD_FAN_OUT,
        },
    }


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------
def aggregate(records, meta):
    by_language = {}
    by_ext = {}
    functions = []
    large_files = []
    debt = []
    parse_errors = []
    module_lang = {}
    skipped = []

    totals = {
        "files": len(records),
        "text_files": 0,
        "code_files": 0,
        "python_files": 0,
        "bytes": 0,
        "lines_total": 0,
        "lines_code": 0,
        "lines_comment": 0,
        "lines_blank": 0,
    }

    for rec in records:
        totals["bytes"] += rec["bytes"]
        if rec["skipped"]:
            skipped.append({"file": rec["rel"], "reason": rec["skipped"]})

        lang = by_language.setdefault(rec["language"], {
            "name": rec["language"], "files": 0, "code_lines": 0, "total_lines": 0, "is_code": rec["is_code"],
        })
        lang["files"] += 1
        lang["code_lines"] += rec["lines_code"]
        lang["total_lines"] += rec["lines_total"]

        ext_stat = by_ext.setdefault(rec["ext"], {
            "ext": rec["ext"], "language": rec["language"], "files": 0, "total_lines": 0,
        })
        ext_stat["files"] += 1
        ext_stat["total_lines"] += rec["lines_total"]

        if rec["skipped"] and rec["lines_total"] == 0:
            continue

        totals["text_files"] += 1
        totals["lines_total"] += rec["lines_total"]
        totals["lines_code"] += rec["lines_code"]
        totals["lines_comment"] += rec["lines_comment"]
        totals["lines_blank"] += rec["lines_blank"]
        if rec["is_code"]:
            totals["code_files"] += 1
        if rec["ext"] in (".py", ".pyw", ".pyi"):
            totals["python_files"] += 1

        module = rec["rel"].split("/")[0] if "/" in rec["rel"] else "(根目录)"
        value = rec["lines_code"] if rec["is_code"] else rec["lines_total"]
        if value > 0:
            bucket = module_lang.setdefault(module, {})
            bucket[rec["language"]] = bucket.get(rec["language"], 0) + value

        for func in rec["functions"]:
            item = dict(func)
            item["file"] = rec["rel"]
            item["language"] = rec["language"]
            item["ext"] = rec["ext"]
            functions.append(item)

        if rec["lines_total"] > LARGE_FILE_LINES:
            large_files.append({
                "file": rec["rel"],
                "language": rec["language"],
                "is_code": rec["is_code"],
                "lines_total": rec["lines_total"],
                "lines_code": rec["lines_code"],
                "lines_comment": rec["lines_comment"],
                "bytes": rec["bytes"],
            })

        if rec["parse_error"]:
            parse_errors.append({"file": rec["rel"], "error": rec["parse_error"]})

        debt.extend(rec["debt"])

    functions.sort(key=lambda f: (-f["complexity"], -f["depth"], f["file"], f["line"]))
    large_files.sort(key=lambda f: -f["lines_total"])
    debt.sort(key=lambda d: (d["priority"], d["file"], d["line"]))

    func_count = len(functions)
    complexity_sum = sum(f["complexity"] for f in functions)
    stats = {
        "function_count": func_count,
        "python_function_count": sum(1 for f in functions if f["ext"] in PY_EXTENSIONS),
        "js_function_count": sum(1 for f in functions if f["ext"] in JS_EXTENSIONS),
        "max_complexity": functions[0]["complexity"] if functions else 0,
        "max_depth": max((f["depth"] for f in functions), default=0),
        "avg_complexity": round(complexity_sum / func_count, 2) if func_count else 0.0,
        "over_threshold": sum(1 for f in functions if f["complexity"] > COMPLEXITY_WARN),
        "large_files": len(large_files),
        "text_files": totals["text_files"],
        "python_files": totals["python_files"],
        "code_lines": totals["lines_code"],
        "debt_total": len(debt),
        "debt_high": sum(1 for d in debt if d["priority"] == 0),
        "parse_errors": len(parse_errors),
    }

    debt_truncated = len(debt) > MAX_DEBT_ITEMS
    if debt_truncated:
        debt = debt[:MAX_DEBT_ITEMS]

    debt_by_priority = {"高": 0, "中": 0, "低": 0}
    debt_by_tag = {}
    debt_files = {}
    for item in debt:
        debt_by_priority[item["priority_label"]] = debt_by_priority.get(item["priority_label"], 0) + 1
        debt_by_tag[item["tag"]] = debt_by_tag.get(item["tag"], 0) + 1
        debt_files[item["file"]] = debt_files.get(item["file"], 0) + 1

    sunburst = []
    for module, langs in sorted(module_lang.items(), key=lambda kv: -sum(kv[1].values())):
        children = [
            {"name": lang, "value": value}
            for lang, value in sorted(langs.items(), key=lambda kv: -kv[1])
        ]
        sunburst.append({
            "name": module,
            "value": sum(c["value"] for c in children),
            "children": children,
        })

    dependency = build_dependency_graph(records)
    degrees = dependency.pop("_degrees")
    hotspots = build_hotspots(records, degrees, dependency["coupling"])
    coupling = dependency["coupling"]

    report = {
        "meta": meta,
        "summary": {
            "files": totals["files"],
            "text_files": totals["text_files"],
            "code_files": totals["code_files"],
            "python_files": totals["python_files"],
            "bytes": totals["bytes"],
            "lines_total": totals["lines_total"],
            "lines_code": totals["lines_code"],
            "lines_comment": totals["lines_comment"],
            "lines_blank": totals["lines_blank"],
            "max_complexity": stats["max_complexity"],
            "max_depth": stats["max_depth"],
            "avg_complexity": stats["avg_complexity"],
            "function_count": stats["function_count"],
            "python_function_count": stats["python_function_count"],
            "js_function_count": stats["js_function_count"],
            "over_threshold": stats["over_threshold"],
            "large_files": stats["large_files"],
            "debt_total": stats["debt_total"],
            "debt_high": stats["debt_high"],
            "parse_errors": stats["parse_errors"],
            "skipped_files": len(skipped),
            "hotspot_total": hotspots["total"],
            "hotspot_high": sum(1 for item in hotspots["items"] if item["level"] == "高危"),
            "cycle_count": coupling["stats"]["cycle_count"],
            "god_files": coupling["stats"]["god_count"],
        },
        "health": compute_health(stats),
        "thresholds": {
            "large_file_lines": LARGE_FILE_LINES,
            "complexity_warn": COMPLEXITY_WARN,
            "depth_warn": DEPTH_WARN,
        },
        "languages": sorted(by_language.values(), key=lambda l: -l["code_lines"] - l["total_lines"] * 0.001),
        "extensions": sorted(by_ext.values(), key=lambda e: -e["files"]),
        "tree": build_tree(meta.get("root_name", "root"), records),
        "sunburst": sunburst,
        "dependency": dependency,
        "hotspots": hotspots,
        "coupling": coupling,
        "functions": functions[:MAX_FUNCTION_ITEMS],
        "function_truncated": len(functions) > MAX_FUNCTION_ITEMS,
        "large_files": large_files[:MAX_LARGE_ITEMS],
        "large_truncated": len(large_files) > MAX_LARGE_ITEMS,
        "debt": debt,
        "debt_truncated": debt_truncated,
        "debt_stats": {
            "by_priority": debt_by_priority,
            "by_tag": debt_by_tag,
            "files": [{"file": f, "count": c} for f, c in sorted(debt_files.items(), key=lambda kv: -kv[1])],
        },
        "parse_errors": parse_errors[:MAX_PARSE_ERRORS],
        "skipped": skipped[:MAX_PARSE_ERRORS],
    }
    return report


# --------------------------------------------------------------------------
# 仓库列表（严格限制在 SCAN_ROOT 的直接子目录）
# --------------------------------------------------------------------------
def list_projects():
    root = os.path.realpath(SCAN_ROOT)
    projects = []
    try:
        names = sorted(os.listdir(root))
    except OSError as exc:
        raise ScanError("无法读取 %s：%s" % (SCAN_ROOT, exc))

    for name in names:
        if name.startswith("."):
            continue
        full = os.path.join(root, name)
        if os.path.islink(full) or not os.path.isdir(full):
            continue
        projects.append({"name": name, "path": full})

    return {"root": SCAN_ROOT, "projects": projects}


# --------------------------------------------------------------------------
# 真实扫描
# --------------------------------------------------------------------------
def scan_repository(root):
    started = time.time()
    records = []
    truncated = False

    try:
        walker = os.walk(root)
        for dirpath, dirnames, filenames in walker:
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in IGNORE_DIRS
                and not d.startswith(".")
                and not os.path.islink(os.path.join(dirpath, d))
            )
            for file_name in sorted(filenames):
                if len(records) >= MAX_FILES:
                    truncated = True
                    break
                abs_path = os.path.join(dirpath, file_name)
                if os.path.islink(abs_path):
                    continue
                rel = os.path.relpath(abs_path, root).replace(os.sep, "/")
                records.append(analyze_file(abs_path, rel, file_name))
            if truncated:
                break
    except OSError:
        # 根目录在扫描途中被删除 / 无权限等场景：返回已完成的部分结果
        pass

    duration_ms = int((time.time() - started) * 1000)
    meta = {
        "demo": False,
        "root": root,
        "root_name": os.path.basename(root) or root,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_ms": duration_ms,
        "truncated": truncated,
        "limits": {
            "max_files": MAX_FILES,
            "max_file_bytes": MAX_FILE_BYTES,
            "max_debt_items": MAX_DEBT_ITEMS,
        },
        "ignored_dirs": sorted(IGNORE_DIRS),
    }
    return aggregate(records, meta)


# --------------------------------------------------------------------------
# 内置示例报告
# --------------------------------------------------------------------------
def build_demo_report():
    started = time.time()

    # (相对路径, 语言, 扩展名, 代码行, 注释行, 空行, 是否代码)
    files = [
        ("src/api/server.py", "Python", ".py", 412, 96, 58, True),
        ("src/api/router.py", "Python", ".py", 180, 40, 30, True),
        ("src/api/auth.py", "Python", ".py", 240, 52, 41, True),
        ("src/api/models.py", "Python", ".py", 150, 30, 22, True),
        ("src/api/schemas.py", "Python", ".py", 120, 18, 20, True),
        ("src/core/hub.py", "Python", ".py", 260, 44, 36, True),
        ("src/services/order.py", "Python", ".py", 380, 70, 55, True),
        ("src/services/payment.py", "Python", ".py", 310, 64, 48, True),
        ("src/services/inventory.py", "Python", ".py", 205, 38, 30, True),
        ("src/services/notify.py", "Python", ".py", 96, 20, 14, True),
        ("src/utils/geo.py", "Python", ".py", 140, 26, 20, True),
        ("src/utils/text.py", "Python", ".py", 88, 12, 12, True),
        ("src/utils/cache.py", "Python", ".py", 160, 34, 25, True),
        ("src/cli.py", "Python", ".py", 120, 24, 18, True),
        ("tests/test_order.py", "Python", ".py", 210, 30, 40, True),
        ("tests/test_payment.py", "Python", ".py", 180, 22, 35, True),
        ("web/src/main.ts", "TypeScript", ".ts", 130, 20, 25, True),
        ("web/src/api/client.ts", "TypeScript", ".ts", 175, 30, 28, True),
        ("web/src/store/cart.ts", "TypeScript", ".ts", 260, 44, 38, True),
        ("web/src/components/CartPanel.vue", "Vue", ".vue", 340, 60, 52, True),
        ("web/src/components/Checkout.vue", "Vue", ".vue", 420, 72, 66, True),
        ("web/src/styles/main.css", "CSS", ".css", 210, 25, 30, True),
        ("web/index.html", "HTML", ".html", 90, 10, 12, True),
        ("scripts/deploy.sh", "Shell", ".sh", 70, 18, 10, True),
        ("config/settings.yaml", "YAML", ".yaml", 85, 12, 8, False),
        ("package.json", "JSON", ".json", 40, 0, 2, False),
        ("README.md", "Markdown", ".md", 180, 0, 40, False),
        ("docs/architecture.md", "Markdown", ".md", 240, 0, 60, False),
    ]

    # 相对路径 -> [(函数名, 圈复杂度, 嵌套深度, 行数, 参数数)]
    functions = {
        "src/api/server.py": [
            ("create_app", 6, 2, 48, 2),
            ("register_middleware", 11, 3, 62, 3),
            ("handle_exception", 8, 2, 35, 3),
        ],
        "src/api/router.py": [
            ("build_router", 5, 2, 40, 2),
            ("dispatch", 9, 3, 55, 4),
        ],
        "src/api/auth.py": [
            ("login", 7, 2, 46, 3),
            ("verify_token", 13, 4, 70, 2),
            ("refresh_token", 6, 2, 38, 2),
        ],
        "src/api/models.py": [
            ("to_dict", 4, 1, 30, 2),
            ("from_row", 6, 2, 42, 2),
        ],
        "src/api/schemas.py": [
            ("validate_payload", 8, 3, 55, 2),
        ],
        "src/core/hub.py": [
            ("dispatch_event", 14, 4, 96, 4),
            ("resolve_plugin", 9, 3, 58, 3),
        ],
        "src/services/order.py": [
            ("process_order", 24, 6, 168, 5),
            ("apply_coupon", 12, 4, 74, 4),
            ("split_shipment", 9, 3, 58, 3),
        ],
        "src/services/payment.py": [
            ("reconcile", 19, 5, 132, 4),
            ("charge", 10, 3, 66, 4),
            ("refund", 7, 2, 44, 3),
        ],
        "src/services/inventory.py": [
            ("reserve_stock", 11, 4, 78, 4),
            ("release_stock", 5, 2, 36, 3),
        ],
        "src/services/notify.py": [
            ("send_email", 6, 2, 40, 4),
        ],
        "src/utils/geo.py": [
            ("haversine", 4, 1, 22, 4),
            ("in_polygon", 9, 3, 48, 2),
        ],
        "src/utils/text.py": [
            ("slugify", 5, 2, 26, 2),
            ("truncate", 3, 1, 18, 3),
        ],
        "src/utils/cache.py": [
            ("get_or_set", 7, 3, 44, 4),
            ("evict", 6, 2, 38, 2),
        ],
        "src/cli.py": [
            ("main", 8, 2, 52, 1),
        ],
        "tests/test_order.py": [
            ("test_process_order", 5, 2, 44, 2),
            ("test_coupon_stack", 4, 2, 36, 2),
        ],
        "tests/test_payment.py": [
            ("test_reconcile", 6, 2, 48, 2),
        ],
        "web/src/main.ts": [
            ("bootstrap", 6, 2, 42, 1),
            ("renderApp", 9, 3, 58, 2),
        ],
        "web/src/api/client.ts": [
            ("request", 14, 4, 96, 3),
            ("normalizeError", 8, 3, 44, 1),
        ],
        "web/src/store/cart.ts": [
            ("addItem", 12, 4, 88, 2),
            ("recalculate", 17, 5, 120, 2),
            ("applyDiscount", 11, 3, 74, 3),
        ],
    }

    # 相对路径 -> [(类型, 模块说明符, 相对层级)]，用于演示依赖关系图
    # 刻意保留 src/api/router.py ↔ src/services/order.py 与 web/src/api/client.ts ↔
    # web/src/store/cart.ts 两组循环依赖，以及 src/core/hub.py 这个高扇入上帝文件。
    imports_spec = {
        "src/api/server.py": [("from", "router", 1), ("from", "auth", 1), ("from", "models", 1),
                              ("from", "schemas", 1), ("from", "core.hub", 2)],
        "src/api/router.py": [("from", "auth", 1), ("from", "services.order", 2), ("from", "core.hub", 2)],
        "src/api/auth.py": [("from", "models", 1), ("from", "utils.cache", 2), ("from", "core.hub", 2)],
        "src/api/schemas.py": [("from", "models", 1), ("from", "core.hub", 2)],
        "src/api/models.py": [("import", "src.utils.text", 0)],
        "src/core/hub.py": [("from", "utils.cache", 2), ("from", "utils.text", 2), ("from", "utils.geo", 2)],
        "src/services/order.py": [("from", "inventory", 1), ("from", "payment", 1), ("from", "utils.geo", 2),
                                  ("from", "api.router", 2), ("from", "core.hub", 2)],
        "src/services/payment.py": [("from", "utils.cache", 2), ("from", "core.hub", 2)],
        "src/services/inventory.py": [("from", "utils.cache", 2), ("from", "core.hub", 2)],
        "src/services/notify.py": [("from", "utils.text", 2), ("from", "core.hub", 2)],
        "src/cli.py": [("import", "src.api.server", 0), ("from", "core.hub", 1)],
        "tests/test_order.py": [("from", "src.services.order", 2)],
        "tests/test_payment.py": [("from", "src.services.payment", 2)],
        "web/src/main.ts": [("import", "./api/client", 0), ("import", "./store/cart", 0)],
        "web/src/api/client.ts": [("import", "../store/cart", 0)],
        "web/src/store/cart.ts": [("require", "../api/client", 0)],
    }

    debt_spec = [
        ("src/api/auth.py", 87, "FIXME", "token 过期后未刷新，导致 401 循环重试 @linwei"),
        ("src/api/auth.py", 132, "TODO", "登录失败次数未做限流，存在暴力破解风险"),
        ("src/services/order.py", 41, "FIXME", "并发下单时库存锁顺序不一致，可能死锁 @chenyu"),
        ("src/services/order.py", 96, "TODO", "优惠券叠加规则散落在 if 分支里，需要抽成策略类"),
        ("src/services/order.py", 152, "TODO", "稍后补充拆单场景的单元测试"),
        ("src/services/payment.py", 63, "FIXME", "对账失败时没有回滚事务，线上出现过脏数据 @chenyu"),
        ("src/services/payment.py", 118, "HACK", "临时绕过渠道返回码不一致的问题，等渠道修复后删除"),
        ("src/services/inventory.py", 57, "TODO", "P0 库存快照需要改成增量同步"),
        ("src/api/server.py", 210, "TODO", "全局异常处理器还没有覆盖 WebSocket 分支"),
        ("src/api/server.py", 268, "XXX", "中间件顺序被硬编码，调整前先确认鉴权依赖"),
        ("src/utils/cache.py", 74, "TODO", "可选：换成 Redis 之前先加一层本地缓存"),
        ("src/utils/geo.py", 33, "TODO", "多边形判断对边界点未做容差处理"),
        ("src/cli.py", 45, "TODO", "命令行帮助文本待补充"),
        ("web/src/store/cart.ts", 88, "FIXME", "购物车数量为 0 时未触发清空事件 @zhangmin"),
        ("web/src/store/cart.ts", 141, "TODO", "折扣计算逻辑与后端重复，考虑统一"),
        ("web/src/components/Checkout.vue", 205, "TODO", "表单校验规则需要抽到独立模块"),
        ("web/src/components/CartPanel.vue", 66, "TODO", "稍后优化动画性能"),
        ("scripts/deploy.sh", 22, "TODO", "部署脚本缺少回滚步骤"),
    ]

    records = []
    for rel, language, ext, code, comment, blank, is_code in files:
        total = code + comment + blank
        file_functions = [
            {
                "name": name,
                "line": 20 + index * 45,
                "end_line": 20 + index * 45 + lines - 1,
                "lines": lines,
                "complexity": complexity,
                "depth": depth,
                "params": params,
                "async": False,
                "docstring": complexity < 12,
            }
            for index, (name, complexity, depth, lines, params) in enumerate(functions.get(rel, []))
        ]
        records.append({
            "rel": rel,
            "name": rel.split("/")[-1],
            "ext": ext,
            "language": language,
            "is_code": is_code,
            "bytes": total * 34,
            "lines_total": total,
            "lines_code": code,
            "lines_comment": comment,
            "lines_blank": blank,
            "functions": file_functions,
            "debt": [
                make_debt_item(rel, line, tag, text)
                for (d_rel, line, tag, text) in debt_spec
                if d_rel == rel
            ],
            "imports": [
                {
                    "kind": kind,
                    "module": module,
                    "level": level,
                    "names": [],
                    "line": 1 + index * 7,
                }
                for index, (kind, module, level) in enumerate(imports_spec.get(rel, []))
            ],
            "complexity": 1 + sum(item["complexity"] for item in file_functions),
            "function_count": len(file_functions),
            "max_function_lines": max((item["lines"] for item in file_functions), default=0),
            "parse_error": None,
            "skipped": None,
        })

    duration_ms = int((time.time() - started) * 1000)
    meta = {
        "demo": True,
        "root": os.path.join(SCAN_ROOT, "demo-shop") + "（内置示例）",
        "root_name": "demo-shop",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_ms": duration_ms,
        "truncated": False,
        "limits": {
            "max_files": MAX_FILES,
            "max_file_bytes": MAX_FILE_BYTES,
            "max_debt_items": MAX_DEBT_ITEMS,
        },
        "ignored_dirs": sorted(IGNORE_DIRS),
    }
    return aggregate(records, meta)


# --------------------------------------------------------------------------
# Markdown 体检报告
# --------------------------------------------------------------------------
def _md_cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def _md_table(lines, headers, rows):
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in rows:
        lines.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
    lines.append("")


def build_markdown_report(report):
    """把体检报告渲染成可直接贴进 README 的 Markdown 文本。"""
    report = report or {}
    meta = report.get("meta") or {}
    summary = report.get("summary") or {}
    health = report.get("health") or {}
    thresholds = report.get("thresholds") or {}
    hotspots = report.get("hotspots") or {}
    coupling = report.get("coupling") or {}
    dependency = report.get("dependency") or {}

    def num(value):
        try:
            return format(int(value), ",")
        except (TypeError, ValueError):
            return "-"

    lines = []
    lines.append("# 工程代码健康度体检报告")
    lines.append("")
    lines.append("- 扫描目标：`%s`" % meta.get("root", "-"))
    lines.append("- 生成时间：%s" % meta.get("generated_at", "-"))
    lines.append("- 扫描耗时：%s ms" % meta.get("duration_ms", "-"))
    lines.append("- 数据来源：%s" % ("内置示例报告" if meta.get("demo") else "本地真实扫描"))
    lines.append("")

    lines.append("## 一、总体结论")
    lines.append("")
    lines.append("**健康度评分：%s / 100（等级 %s · %s）**" % (
        health.get("score", "-"), health.get("grade", "-"), health.get("grade_label", "")))
    lines.append("")
    for text in health.get("warnings") or []:
        lines.append("- " + text)
    lines.append("")

    lines.append("## 二、核心指标")
    lines.append("")
    _md_table(lines, ["指标", "数值"], [
        ["文件总数", num(summary.get("files"))],
        ["代码文件数", num(summary.get("code_files"))],
        ["Python 文件数", num(summary.get("python_files"))],
        ["代码总行数（不含注释与空行）", num(summary.get("lines_code"))],
        ["注释行数", num(summary.get("lines_comment"))],
        ["空行数", num(summary.get("lines_blank"))],
        ["函数总数（Python + JS/TS）", num(summary.get("function_count"))],
        ["最大圈复杂度", summary.get("max_complexity", "-")],
        ["平均圈复杂度", summary.get("avg_complexity", "-")],
        ["最大嵌套深度", summary.get("max_depth", "-")],
        ["超过 %s 复杂度的函数数" % thresholds.get("complexity_warn", COMPLEXITY_WARN),
         summary.get("over_threshold", "-")],
        ["超过 %s 行的大文件数" % thresholds.get("large_file_lines", LARGE_FILE_LINES),
         summary.get("large_files", "-")],
        ["TODO / FIXME 债务总数", num(summary.get("debt_total"))],
        ["高优先级债务数", num(summary.get("debt_high"))],
        ["热点文件数", num(summary.get("hotspot_total"))],
        ["高危热点数", num(summary.get("hotspot_high"))],
        ["循环依赖组数", num(summary.get("cycle_count"))],
        ["上帝文件数", num(summary.get("god_files"))],
    ])

    lines.append("## 三、健康度维度")
    lines.append("")
    _md_table(lines, ["维度", "得分", "权重", "说明"], [
        [dim.get("name", ""), dim.get("score", "-"), "%d%%" % round(float(dim.get("weight") or 0) * 100),
         dim.get("detail", "")]
        for dim in health.get("dimensions") or []
    ])

    lines.append("## 四、语言占比")
    lines.append("")
    languages = report.get("languages") or []
    total_code = sum(int(item.get("code_lines") or 0) for item in languages) or 1
    _md_table(lines, ["语言", "文件数", "代码行数", "总行数", "代码行占比"], [
        [item.get("name", ""), num(item.get("files")), num(item.get("code_lines")),
         num(item.get("total_lines")),
         "%.1f%%" % (int(item.get("code_lines") or 0) / total_code * 100)]
        for item in languages[:15]
    ])

    lines.append("## 五、复杂度与异味热点 Top 10")
    lines.append("")
    hot_items = (hotspots.get("items") or [])[:10]
    if hot_items:
        _md_table(lines, ["文件", "语言", "风险分", "等级", "估算圈复杂度", "函数数", "最长函数行数",
                          "代码行数", "扇入 / 扇出", "异味"], [
            [item.get("file", ""), item.get("language", ""), item.get("risk", "-"),
             item.get("level", ""), item.get("complexity", "-"), item.get("function_count", "-"),
             item.get("max_function_lines", "-"), num(item.get("lines_code")),
             "%s / %s" % (item.get("fan_in", 0), item.get("fan_out", 0)),
             "；".join(item.get("smells") or []) or "—"]
            for item in hot_items
        ])
        lines.append("**重构建议**")
        lines.append("")
        for item in hot_items:
            lines.append("- `%s`（%s，风险 %.1f）：%s" % (
                item.get("file", ""), item.get("level", ""), float(item.get("risk") or 0),
                item.get("advice", "")))
        lines.append("")
    else:
        lines.append("未发现代码文件。")
        lines.append("")

    lines.append("## 六、循环依赖清单")
    lines.append("")
    cycles = coupling.get("cycles") or []
    if cycles:
        for index, cycle in enumerate(cycles, start=1):
            lines.append("%d. **%d 个文件成环**：%s" % (
                index, cycle.get("size", 0), " → ".join(cycle.get("path") or [])))
            lines.append("   - 成员：%s" % "、".join("`%s`" % f for f in cycle.get("files") or []))
            lines.append("   - 建议：%s" % cycle.get("advice", ""))
        lines.append("")
    else:
        lines.append("未检测到循环依赖。")
        lines.append("")

    lines.append("## 七、高扇入 / 高扇出上帝文件")
    lines.append("")
    god_files = coupling.get("god_files") or []
    if god_files:
        _md_table(lines, ["文件", "入度", "出度", "判定依据", "重构建议"], [
            [item.get("id", ""), item.get("in_degree", 0), item.get("out_degree", 0),
             "；".join(item.get("reasons") or []), item.get("advice", "")]
            for item in god_files
        ])
    else:
        lines.append("没有文件超过扇入 %d / 扇出 %d 阈值。" % (
            (coupling.get("thresholds") or {}).get("fan_in", GOD_FAN_IN),
            (coupling.get("thresholds") or {}).get("fan_out", GOD_FAN_OUT)))
        lines.append("")

    lines.append("## 八、核心依赖枢纽")
    lines.append("")
    dep_stats = dependency.get("stats") or {}
    lines.append("仓库内部依赖：%s 个文件、%s 条边%s。" % (
        num(dep_stats.get("files")), num(dep_stats.get("edges")),
        "（另有 %s 条外部或未解析引用未计入）" % num(dep_stats.get("unresolved"))
        if dep_stats.get("unresolved") else ""))
    lines.append("")
    hubs = dependency.get("hubs") or {}
    hub_in = hubs.get("in") or []
    hub_out = hubs.get("out") or []
    if hub_in:
        lines.append("**被依赖最多的文件（入度 Top %d）**" % len(hub_in))
        lines.append("")
        _md_table(lines, ["文件", "语言", "入度", "出度"], [
            [item.get("id", ""), item.get("language", ""), item.get("in_degree", 0),
             item.get("out_degree", 0)]
            for item in hub_in
        ])
    if hub_out:
        lines.append("**引用最多的文件（出度 Top %d）**" % len(hub_out))
        lines.append("")
        _md_table(lines, ["文件", "语言", "入度", "出度"], [
            [item.get("id", ""), item.get("language", ""), item.get("in_degree", 0),
             item.get("out_degree", 0)]
            for item in hub_out
        ])
    if not hub_in and not hub_out:
        lines.append("未发现仓库内部相对模块依赖。")
        lines.append("")

    lines.append("## 九、大文件预警（>%s 行）" % thresholds.get("large_file_lines", LARGE_FILE_LINES))
    lines.append("")
    large_files = (report.get("large_files") or [])[:30]
    if large_files:
        _md_table(lines, ["文件", "语言", "总行数", "代码行数"], [
            [item.get("file", ""), item.get("language", ""), num(item.get("lines_total")),
             num(item.get("lines_code"))]
            for item in large_files
        ])
    else:
        lines.append("没有超过阈值的文件。")
        lines.append("")

    lines.append("## 十、TODO / FIXME 债务清单")
    lines.append("")
    debt = report.get("debt") or []
    debt_stats = (report.get("debt_stats") or {}).get("by_priority") or {}
    lines.append("共 %s 条，高 %s 条、中 %s 条、低 %s 条。" % (
        num(summary.get("debt_total")), num(debt_stats.get("高")),
        num(debt_stats.get("中")), num(debt_stats.get("低"))))
    lines.append("")
    if debt:
        shown = debt[:500]
        _md_table(lines, ["优先级", "标签", "文件 : 行", "描述", "负责人"], [
            [item.get("priority_label", ""), item.get("tag", ""),
             "%s : %s" % (item.get("file", ""), item.get("line", "")),
             item.get("text") or "（无描述）", item.get("owner") or "—"]
            for item in shown
        ])
        if len(debt) > len(shown):
            lines.append("> 清单较长，此处仅列出前 %d 条。" % len(shown))
            lines.append("")
    else:
        lines.append("没有发现 TODO / FIXME 债务。")
        lines.append("")

    lines.append("## 十一、指标口径")
    lines.append("")
    lines.append("- 代码行数已排除空行与注释行，Python docstring 计入注释行。")
    lines.append("- Python 圈复杂度按 AST 决策点计数；JS / TS / C / C++ 等语言在去除注释与字符串后按 "
                 "if / for / while / switch / case / catch / except / && / || / ?? 计数。")
    lines.append("- 热点风险分 = 0.4 × 圈复杂度 + 0.3 × 代码行数 + 0.3 ×（扇入 + 扇出），三项均按对数归一化到 0–1。")
    lines.append("- 循环依赖由 Tarjan 强连通分量检测，双向依赖是循环依赖的最小形态。")
    lines.append("- 上帝文件判定：入度 ≥ %d 或出度 ≥ %d。" % (GOD_FAN_IN, GOD_FAN_OUT))
    lines.append("- 忽略目录：%s。" % ("、".join(meta.get("ignored_dirs") or []) or "无"))
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# HTTP 服务
# --------------------------------------------------------------------------
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/charts.js": ("charts.js", "application/javascript; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def safe_print(message):
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        print(message.encode("ascii", "replace").decode("ascii"), flush=True)


class InspectorHandler(BaseHTTPRequestHandler):
    server_version = "RepoInspector/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        safe_print("[%s] %s - %s" % (time.strftime("%H:%M:%S"), self.address_string(), fmt % args))

    # ---- 响应工具 ----
    def send_json(self, payload, status=200):
        # errors="replace" 兜底：非法文件名的孤立代理字符等不会导致响应编码失败
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, message, status=400):
        self.send_json({"ok": False, "error": message}, status=status)

    def send_text(self, text, content_type="text/markdown; charset=utf-8", status=200):
        body = text.encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_static(self, route):
        entry = STATIC_FILES.get(route)
        if not entry:
            self.send_error_json("未找到资源：%s" % route, status=404)
            return
        file_name, content_type = entry
        file_path = os.path.join(BASE_DIR, file_name)
        try:
            with open(file_path, "rb") as handle:
                body = handle.read()
        except OSError:
            self.send_error_json("静态文件缺失：%s" % file_name, status=500)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ---- 路由 ----
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path

        if route == "/api/health":
            self.send_json({
                "ok": True,
                "data": {
                    "service": "repo-inspector",
                    "scan_root": SCAN_ROOT,
                    "python": sys.version.split()[0],
                    "limits": {
                        "max_files": MAX_FILES,
                        "max_file_bytes": MAX_FILE_BYTES,
                        "max_debt_items": MAX_DEBT_ITEMS,
                    },
                },
            })
            return

        if route == "/api/demo":
            try:
                self.send_json({"ok": True, "data": build_demo_report()})
            except Exception as exc:  # noqa: BLE001
                self.send_error_json("生成示例报告失败：%s" % exc, status=500)
            return

        if route == "/api/projects":
            try:
                self.send_json({"ok": True, "data": list_projects()})
            except ScanError as exc:
                self.send_error_json(str(exc), status=400)
            except Exception as exc:  # noqa: BLE001
                self.send_error_json("读取仓库列表失败：%s" % exc, status=500)
            return

        if route == "/api/scan":
            params = urllib.parse.parse_qs(parsed.query)
            raw_path = params.get("path", [""])[0]
            self.handle_scan(raw_path)
            return

        if route == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_static(route)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/report.md":
            self.handle_report_markdown()
            return
        if parsed.path != "/api/scan":
            self.send_error_json("未找到接口：%s" % parsed.path, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 65536:
            self.send_error_json("请求体过大。", status=413)
            return
        raw_body = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (ValueError, UnicodeDecodeError):
            self.send_error_json("请求体必须是 UTF-8 JSON。")
            return
        if not isinstance(payload, dict):
            self.send_error_json("请求体必须是 JSON 对象。")
            return
        self.handle_scan(payload.get("path", ""))

    def handle_report_markdown(self):
        """把前端已有的体检报告渲染成 Markdown，避免重复扫描仓库。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_REPORT_BODY:
            self.send_error_json("请求体过大。", status=413)
            return
        raw_body = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (ValueError, UnicodeDecodeError):
            self.send_error_json("请求体必须是 UTF-8 JSON。")
            return
        if not isinstance(payload, dict):
            self.send_error_json("请求体必须是 JSON 对象。")
            return
        report = payload.get("report")
        if not isinstance(report, dict):
            self.send_error_json("缺少 report 字段。")
            return
        try:
            self.send_text(build_markdown_report(report))
        except Exception as exc:  # noqa: BLE001
            self.send_error_json("生成 Markdown 报告失败：%s" % exc, status=500)

    def handle_scan(self, raw_path):
        try:
            target = resolve_scan_target(raw_path)
        except ScanError as exc:
            self.send_error_json(str(exc), status=400)
            return
        try:
            report = scan_repository(target)
        except Exception as exc:  # noqa: BLE001
            self.send_error_json("扫描失败：%s" % exc, status=500)
            return
        self.send_json({"ok": True, "data": report})


def configure_scan_root(path):
    """调整扫描白名单根目录（CLI / 测试用）。"""
    global SCAN_ROOT
    SCAN_ROOT = os.path.abspath(path)
    return SCAN_ROOT


def main():
    parser = argparse.ArgumentParser(description="本地工程仓库架构与代码质量体检工作台")
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口（默认 8092）")
    parser.add_argument(
        "--scan-root",
        default=None,
        help="扫描白名单根目录（默认取 REPO_INSPECTOR_SCAN_ROOT 或 %s）" % DEFAULT_SCAN_ROOT,
    )
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    if args.scan_root:
        configure_scan_root(args.scan_root)

    server = ThreadingHTTPServer((args.host, args.port), InspectorHandler)
    safe_print("=" * 62)
    safe_print("  本地工程仓库架构与代码质量体检工作台")
    safe_print("  扫描白名单根目录：%s" % SCAN_ROOT)
    safe_print("  访问地址：http://%s:%d/" % (args.host, args.port))
    safe_print("  按 Ctrl+C 停止服务")
    safe_print("=" * 62)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        safe_print("\n服务已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
