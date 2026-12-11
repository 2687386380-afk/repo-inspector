# -*- coding: utf-8 -*-
"""复杂度热点、循环依赖、Markdown 导出与前端契约测试（仅标准库 unittest）。

运行：
    python -m unittest discover -s tests -v

覆盖范围：
    1. 文件级复杂度估算：Python（AST）、JS/TS（去注释字符串 + 正则）、C/C++（正则 + 大括号配对）；
    2. 热点风险分与代码异味的排序、分级与过滤；
    3. 循环依赖 / 双向依赖 / 上帝文件检测；
    4. Markdown 体检报告渲染与 /api/report.md 接口；
    5. 前端契约：内联 SVG favicon、深色模式、零 CDN、零硬编码绝对路径、零不安全 innerHTML。
"""

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write_file(root, rel, content, encoding="utf-8"):
    abs_path = os.path.join(root, rel.replace("/", os.sep))
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if isinstance(content, bytes):
        with open(abs_path, "wb") as handle:
            handle.write(content)
    else:
        with open(abs_path, "w", encoding=encoding, newline="") as handle:
            handle.write(content)
    return abs_path


def analyze_source(tmp, rel, content):
    abs_path = write_file(tmp, rel, content)
    return server.analyze_file(abs_path, rel, os.path.basename(rel))


# ---------------------------------------------------------------------------
# 1. 文件级复杂度
# ---------------------------------------------------------------------------
class FileComplexityTest(unittest.TestCase):
    def test_python_uses_ast_decision_points(self):
        source = (
            "def check(a, b):\n"
            "    if a and b:\n"
            "        return 1\n"
            "    for i in range(3):\n"
            "        if i:\n"
            "            pass\n"
            "    try:\n"
            "        pass\n"
            "    except ValueError:\n"
            "        pass\n"
            "    return 2\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            record = analyze_source(tmp, "mod.py", source)
        # 分支点：if + and + for + if + except = 5
        self.assertEqual(record["complexity"], 6)
        self.assertEqual(record["function_count"], 1)
        self.assertEqual(record["max_function_lines"], 11)

    def test_python_broken_syntax_falls_back_to_regex(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = analyze_source(tmp, "broken.py", "def f(:\n    if x:\n        pass\n")
        self.assertGreaterEqual(record["complexity"], 2)
        self.assertTrue(record["parse_error"])

    def test_js_counts_branches_after_stripping_comments_and_strings(self):
        source = (
            "function f(a, b) {\n"
            "  // if (commented) { }\n"
            "  const text = 'for while switch';\n"
            "  if (a && b) { return 1; }\n"
            "  for (let i = 0; i < 3; i += 1) { if (i) { continue; } }\n"
            "  while (a || b) { a -= 1; }\n"
            "  switch (a) { case 1: break; default: break; }\n"
            "  try { risky(); } catch (e) { log(e); }\n"
            "  return b ?? 0;\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            record = analyze_source(tmp, "web.js", source)
        # 注释与字符串里的关键字不应计入：if×2 + && + for + while + || + switch + case + catch + ?? = 10
        self.assertEqual(record["complexity"], 11)
        self.assertEqual(record["function_count"], 1)
        self.assertGreaterEqual(record["max_function_lines"], 8)

    def test_c_like_functions_scanned_by_brace_matching(self):
        source = (
            "#include <stdio.h>\n"
            "int add(int a, int b) {\n"
            "    return a + b;\n"
            "}\n"
            "void loop(int n) {\n"
            "    for (int i = 0; i < n; i++) {\n"
            "        if (i) { printf(\"%d\", i); }\n"
            "    }\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            record = analyze_source(tmp, "native.c", source)
        self.assertEqual(record["function_count"], 2)
        self.assertEqual(record["max_function_lines"], 5)
        # 分支点：for + if = 2
        self.assertEqual(record["complexity"], 3)

    def test_non_code_file_has_no_complexity(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = analyze_source(tmp, "README.md", "# 标题\n\nif while for\n")
        self.assertFalse(record["is_code"])
        self.assertEqual(record["complexity"], 0)
        self.assertEqual(record["function_count"], 0)

    def test_strip_code_text_keeps_line_structure(self):
        text = 'a = "x\ny"\n// comment\nb = 1\n'
        stripped = server.strip_code_text(text, "c")
        self.assertEqual(stripped.count("\n"), text.count("\n"))
        self.assertNotIn("comment", stripped)
        self.assertIn("b = 1", stripped)


# ---------------------------------------------------------------------------
# 2. 热点风险分
# ---------------------------------------------------------------------------
class HotspotTest(unittest.TestCase):
    def test_risk_is_monotonic(self):
        low = server.hotspot_risk(10, 2, 0, 0)
        mid = server.hotspot_risk(10, 60, 0, 0)
        high = server.hotspot_risk(900, 120, 10, 12)
        self.assertLess(low, mid)
        self.assertLess(mid, high)
        self.assertGreaterEqual(high, 70)

    def test_levels(self):
        self.assertEqual(server.hotspot_level(85), "高危")
        self.assertEqual(server.hotspot_level(60), "警戒")
        self.assertEqual(server.hotspot_level(35), "关注")
        self.assertEqual(server.hotspot_level(5), "健康")

    def test_hotspots_sorted_and_shaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_file(tmp, "small.py", "def f():\n    return 1\n")
            write_file(tmp, "big.py", (
                "def g(items):\n"
                + "".join("    if items:\n        pass\n" for _ in range(30))
                + "    return items\n"
            ))
            report = server.scan_repository(tmp)

        hotspots = report["hotspots"]
        self.assertFalse(hotspots["truncated"])
        items = hotspots["items"]
        self.assertTrue(items)
        risks = [item["risk"] for item in items]
        self.assertEqual(risks, sorted(risks, reverse=True))
        self.assertEqual(items[0]["file"], "big.py")

        top = items[0]
        for key in ("file", "name", "language", "lines_code", "function_count",
                    "max_function_lines", "complexity", "fan_in", "fan_out",
                    "risk", "level", "smells", "advice"):
            self.assertIn(key, top)
        self.assertTrue(top["smells"])
        self.assertTrue(top["advice"].endswith("。"))
        self.assertEqual(report["summary"]["hotspot_total"], len(items))

    def test_non_code_files_excluded_from_hotspots(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_file(tmp, "keep.py", "def f():\n    if True:\n        return 1\n    return 2\n")
            write_file(tmp, "notes.md", "# 文档\n")
            report = server.scan_repository(tmp)
        files = [item["file"] for item in report["hotspots"]["items"]]
        self.assertIn("keep.py", files)
        self.assertNotIn("notes.md", files)


# ---------------------------------------------------------------------------
# 3. 循环依赖与耦合度
# ---------------------------------------------------------------------------
class CouplingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = tempfile.mkdtemp(prefix="repo-inspector-coupling-")
        # 双向依赖：a.py <-> b.py
        write_file(cls.repo, "a.py", "import b\n\ndef run():\n    return b.value()\n")
        write_file(cls.repo, "b.py", "import a\n\ndef value():\n    return 1\n")
        # 三节点环：c -> d -> e -> c
        write_file(cls.repo, "c.py", "import d\n\ndef c():\n    return d.d()\n")
        write_file(cls.repo, "d.py", "import e\n\ndef d():\n    return e.e()\n")
        write_file(cls.repo, "e.py", "import c\n\ndef e():\n    return c.c()\n")
        # 无环：leaf.py 不依赖任何人
        write_file(cls.repo, "leaf.py", "def leaf():\n    return 0\n")
        # 上帝文件：hub.py 被 9 个模块依赖
        write_file(cls.repo, "hub.py", "def hub():\n    return 1\n")
        for index in range(9):
            write_file(cls.repo, "m%d.py" % index,
                       "import hub\n\ndef m%d():\n    return hub.hub()\n" % index)

        cls.report = server.scan_repository(cls.repo)
        cls.coupling = cls.report["coupling"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.repo, ignore_errors=True)

    def test_cycles_detected(self):
        cycles = self.coupling["cycles"]
        groups = {tuple(sorted(cycle["files"])) for cycle in cycles}
        self.assertIn(("a.py", "b.py"), groups)
        self.assertIn(("c.py", "d.py", "e.py"), groups)
        self.assertEqual(self.coupling["stats"]["cycle_count"], len(cycles))

    def test_cycle_path_is_closed_loop(self):
        for cycle in self.coupling["cycles"]:
            path = cycle["path"]
            self.assertGreaterEqual(len(path), 3)
            self.assertEqual(path[0], path[-1])
            self.assertEqual(set(path), set(cycle["files"]))
            self.assertTrue(cycle["advice"])

    def test_bidirectional_pairs(self):
        pairs = {(pair["a"], pair["b"]) for pair in self.coupling["bidirectional"]}
        self.assertIn(("a.py", "b.py"), pairs)

    def test_nodes_and_links_flagged(self):
        nodes = {node["id"]: node for node in self.report["dependency"]["nodes"]}
        self.assertTrue(nodes["a.py"]["in_cycle"])
        self.assertTrue(nodes["d.py"]["in_cycle"])
        self.assertFalse(nodes["hub.py"]["in_cycle"])
        cycle_links = [
            link for link in self.report["dependency"]["links"] if link["cycle"]
        ]
        self.assertTrue(cycle_links)

    def test_god_file_detected_with_advice(self):
        god = {item["id"]: item for item in self.coupling["god_files"]}
        self.assertIn("hub.py", god)
        self.assertGreaterEqual(god["hub.py"]["in_degree"], server.GOD_FAN_IN)
        self.assertTrue(god["hub.py"]["reasons"])
        self.assertTrue(god["hub.py"]["advice"])

    def test_summary_exposes_coupling_counts(self):
        summary = self.report["summary"]
        self.assertEqual(summary["cycle_count"], len(self.coupling["cycles"]))
        self.assertEqual(summary["god_files"], len(self.coupling["god_files"]))

    def test_acyclic_repo_has_no_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_file(tmp, "one.py", "import two\n\ndef one():\n    return two.two()\n")
            write_file(tmp, "two.py", "def two():\n    return 2\n")
            report = server.scan_repository(tmp)
        self.assertEqual(report["coupling"]["cycles"], [])
        self.assertEqual(report["coupling"]["bidirectional"], [])
        self.assertEqual(report["summary"]["cycle_count"], 0)

    def test_strongly_connected_helper(self):
        adjacency = {
            "x": {"y"},
            "y": {"z"},
            "z": {"x"},
            "z2": set(),
        }
        components = server.find_strongly_connected(adjacency)
        self.assertEqual([sorted(c) for c in components], [["x", "y", "z"]])


# ---------------------------------------------------------------------------
# 4. Markdown 体检报告
# ---------------------------------------------------------------------------
class MarkdownReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = server.build_demo_report()
        cls.markdown = server.build_markdown_report(cls.report)

    def test_sections_present(self):
        for heading in ("# 工程代码健康度体检报告", "## 一、总体结论", "## 二、核心指标",
                        "## 四、语言占比", "## 五、复杂度与异味热点 Top 10",
                        "## 六、循环依赖清单", "## 七、高扇入 / 高扇出上帝文件"):
            self.assertIn(heading, self.markdown)

    def test_hotspot_top10_listed(self):
        for item in self.report["hotspots"]["items"][:10]:
            self.assertIn(item["file"], self.markdown)
        self.assertIn("风险分", self.markdown)

    def test_cycles_listed_with_chain(self):
        self.assertTrue(self.report["coupling"]["cycles"])
        for cycle in self.report["coupling"]["cycles"]:
            self.assertIn(cycle["path"][0], self.markdown)
            self.assertIn(" → ", self.markdown)

    def test_language_share_table(self):
        self.assertIn("| 语言 | 文件数 | 代码行数 | 总行数 | 代码行占比 |", self.markdown)
        self.assertIn("Python", self.markdown)

    def test_pipe_in_values_is_escaped(self):
        report = server.build_demo_report()
        report["coupling"]["god_files"] = [{
            "id": "a|b.py",
            "name": "a|b.py",
            "in_degree": 9,
            "out_degree": 1,
            "reasons": ["高扇入：被 9 个模块依赖"],
            "advice": "拆分。",
            "in_cycle": False,
        }]
        markdown = server.build_markdown_report(report)
        self.assertIn("a\\|b.py", markdown)

    def test_empty_report_does_not_crash(self):
        markdown = server.build_markdown_report({})
        self.assertIn("# 工程代码健康度体检报告", markdown)


class ReportEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="repo-inspector-report-")
        write_file(cls.root, "proj/hello.py", (
            "import helper\n\n"
            "def hello(name):\n"
            "    if name:\n"
            "        return helper.greet(name)\n"
            "    return ''\n"
        ))
        write_file(cls.root, "proj/helper.py", "import hello\n\ndef greet(name):\n    return 'hi ' + name\n")

        cls._orig_root = server.SCAN_ROOT
        server.configure_scan_root(cls.root)
        cls._orig_log = server.InspectorHandler.log_message
        server.InspectorHandler.log_message = lambda *args, **kwargs: None

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.InspectorHandler)
        cls.httpd.daemon_threads = True
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        server.InspectorHandler.log_message = cls._orig_log
        server.configure_scan_root(cls._orig_root)
        shutil.rmtree(cls.root, ignore_errors=True)

    def post(self, payload, raw=None):
        data = raw if raw is not None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            "http://127.0.0.1:%d/api/report.md" % self.port,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.headers.get("Content-Type", ""), response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.headers.get("Content-Type", ""), exc.read()
            finally:
                exc.close()

    def test_report_markdown_endpoint(self):
        report = server.scan_repository(os.path.join(self.root, "proj"))
        status, content_type, body = self.post({"report": report})
        self.assertEqual(status, 200)
        self.assertIn("text/markdown", content_type)
        text = body.decode("utf-8")
        self.assertIn("# 工程代码健康度体检报告", text)
        self.assertIn("循环依赖清单", text)
        self.assertIn("hello.py", text)

    def test_report_markdown_requires_report(self):
        status, _content_type, body = self.post({"path": "x"})
        self.assertEqual(status, 400)
        self.assertFalse(json.loads(body.decode("utf-8"))["ok"])

    def test_report_markdown_rejects_invalid_json(self):
        status, _content_type, _body = self.post(None, raw=b"not-json")
        self.assertEqual(status, 400)


# ---------------------------------------------------------------------------
# 5. 前端契约
# ---------------------------------------------------------------------------
def read_asset(name):
    with open(os.path.join(BASE_DIR, name), encoding="utf-8") as handle:
        return handle.read()


class FrontendContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read_asset("index.html")
        cls.app = read_asset("app.js")
        cls.charts = read_asset("charts.js")
        cls.css = read_asset("styles.css")

    def test_inline_svg_favicon(self):
        self.assertIn('<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,', self.html)
        head = self.html.split("</head>", 1)[0]
        favicon = head.split('href="data:image/svg+xml,', 1)[1].split('"', 1)[0]
        self.assertIn("%3Csvg", favicon)
        self.assertEqual(favicon.count("circle"), 6)  # 3 个白底节点 + 3 个钴蓝内核
        self.assertIn("%231d4ed8", favicon)  # 钴蓝
        self.assertIn("%233730a3", favicon)  # 靛青
        self.assertEqual(favicon.count("%3Cpath"), 3)  # 三条依赖连线

    def test_dark_mode_wired_end_to_end(self):
        self.assertIn('data-theme="light"', self.html)
        self.assertIn('id="themeToggle"', self.html)
        self.assertIn("initTheme", self.app)
        self.assertIn("prefers-color-scheme", self.app)
        self.assertIn('[data-theme="dark"]', self.css)
        self.assertIn("isDarkTheme", self.charts)

    def test_dark_mode_covers_form_controls_and_disabled_states(self):
        for selector in (
            '[data-theme="dark"] input',
            '[data-theme="dark"] select',
            '[data-theme="dark"] select option',
            '[data-theme="dark"] button:disabled',
            '[data-theme="dark"] .dep-canvas',
        ):
            self.assertIn(selector, self.css)

    def test_new_sections_present(self):
        for marker in ('id="hotspotChart"', 'id="hotspotBody"', 'id="couplingSection"',
                       'id="cycleList"', 'id="godBody"', 'data-dep-mode="cycle"'):
            self.assertIn(marker, self.html)
        self.assertIn("Charts.hotspot", self.app)
        self.assertIn("hotspot:", self.charts)

    def test_html_classes_are_defined_in_stylesheet(self):
        defined = {
            raw.replace("\\", "")
            for raw in re.findall(r"\.((?:[A-Za-z0-9_\-]|\\.)+)", self.css)
        }
        used = set()
        for attr in re.findall(r'class="([^"]+)"', self.html):
            used.update(attr.split())
        missing = sorted(used - defined)
        self.assertEqual(missing, [], "index.html 使用了未定义的样式类：%s" % missing)

    def test_export_uses_server_endpoint(self):
        self.assertIn("/api/report.md", self.app)
        self.assertNotIn("function buildMarkdown", self.app)

    def test_no_external_resources(self):
        for name, content in (("index.html", self.html), ("app.js", self.app),
                              ("charts.js", self.charts), ("styles.css", self.css)):
            for token in ("http://", "https://"):
                for chunk in content.split(token)[1:]:
                    host = chunk.split("/", 1)[0].split('"', 1)[0].split("'", 1)[0]
                    self.assertIn(
                        host, ("www.w3.org",),
                        "%s 引用了外部资源：%s%s" % (name, token, host),
                    )

    def test_no_hardcoded_absolute_paths(self):
        for name, content in (("index.html", self.html), ("app.js", self.app),
                              ("charts.js", self.charts), ("styles.css", self.css),
                              ("server.py", read_asset("server.py"))):
            self.assertNotRegex(content, r"[A-Za-z]:\\\\", "%s 出现硬编码绝对路径" % name)
            self.assertNotRegex(content, r"[A-Za-z]:\\", "%s 出现硬编码绝对路径" % name)

    def test_no_unsafe_dom_injection(self):
        for name, content in (("app.js", self.app), ("charts.js", self.charts)):
            for forbidden in ("innerHTML +=", "outerHTML", "document.write",
                              "insertAdjacentHTML", "eval(", "new Function"):
                self.assertNotIn(forbidden, content, "%s 使用了 %s" % (name, forbidden))
            self.assertIn("function escapeHtml", content)

    def test_javascript_braces_balanced(self):
        regex_openers = "([{,;:=!&|?+-*%<>~^"
        for name, content in (("app.js", self.app), ("charts.js", self.charts)):
            depth = 0
            index = 0
            length = len(content)
            previous = ""
            while index < length:
                ch = content[index]
                if content.startswith("//", index):
                    newline = content.find("\n", index)
                    index = length if newline < 0 else newline
                    continue
                if content.startswith("/*", index):
                    end = content.find("*/", index + 2)
                    index = length if end < 0 else end + 2
                    continue
                if ch in "'\"":
                    quote = ch
                    index += 1
                    while index < length:
                        current = content[index]
                        if current == "\\":
                            index += 2
                            continue
                        index += 1
                        if current == quote:
                            break
                    previous = quote
                    continue
                if ch == "/" and (previous == "" or previous in regex_openers):
                    # 正则字面量：跳过到未转义的结束斜杠，避免把 /'/g 误判成字符串
                    index += 1
                    in_class = False
                    while index < length:
                        current = content[index]
                        if current == "\\":
                            index += 2
                            continue
                        if current == "\n":
                            break
                        if current == "[":
                            in_class = True
                        elif current == "]":
                            in_class = False
                        elif current == "/" and not in_class:
                            index += 1
                            break
                        index += 1
                    previous = "/"
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    self.assertGreaterEqual(depth, 0, "%s 大括号提前闭合" % name)
                if not ch.isspace():
                    previous = ch
                index += 1
            self.assertEqual(depth, 0, "%s 大括号不配对" % name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
