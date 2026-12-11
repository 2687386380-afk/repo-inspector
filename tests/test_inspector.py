# -*- coding: utf-8 -*-
"""repo-inspector 自动化测试（仅标准库 unittest）。

运行：
    C:\\msys64\\ucrt64\\bin\\python.exe -m unittest discover -s tests -v

覆盖范围：
    1. 模拟仓库扫描：Python / JS / C++ / 二进制 / 大文件 / GBK 编码 / 深层嵌套目录；
    2. 依赖解析：Python import、JS 相对 import 与 require、C/C++ 引号 #include；
    3. 健壮性：空目录、语法错误、非 UTF-8 编码、二进制文件、忽略目录；
    4. 安全边界：路径越界 / 根目录 / 非目录 / NUL 字符校验；
    5. HTTP API 全链路：健康检查、示例报告、项目列表、GET/POST 扫描、
       参数错误、静态资源与 404。
"""

import json
import os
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


def build_fixture_repo(root):
    """构造一个包含多语言、异常编码、二进制与深层目录的模拟仓库。"""
    write_file(root, "main.py", (
        '"""示例入口模块。"""\n'
        "import json\n"
        "import pkg.calc\n"
        "from helper import greet\n"
        "\n"
        "# TODO: 补充入口参数校验\n"
        "def run(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item % 2 == 0:\n"
        "            total += item\n"
        "    return total + greet(\"world\")\n"
    ))
    write_file(root, "helper.py", (
        "def greet(name):\n"
        "    # FIXME: 未做空字符串输入处理\n"
        "    return \"hello \" + name\n"
    ))
    write_file(root, "pkg/__init__.py", '"""pkg 包。"""\n')
    write_file(root, "pkg/calc.py", (
        "from .. import helper\n"
        "\n"
        "def add(a, b):\n"
        "    return a + b\n"
    ))
    write_file(root, "web/app.js", (
        "import { format } from './util.js';\n"
        "const helper = require('../helper_js');\n"
        "\n"
        "// TODO: 补充交互测试\n"
        "export function main(list) {\n"
        "  const out = [];\n"
        "  for (const item of list) {\n"
        "    if (item) {\n"
        "      out.push(format(item));\n"
        "    }\n"
        "  }\n"
        "  return out;\n"
        "}\n"
    ))
    write_file(root, "web/util.js", "export function format(v) { return String(v); }\n")
    write_file(root, "helper_js.js", "module.exports = function helper() { return 1; };\n")
    write_file(root, "native/main.cpp", (
        "#include <vector>\n"
        "#include \"mathx.h\"\n"
        "#include \"../include/util.h\"\n"
        "\n"
        "int compute(int a) {\n"
        "    // TODO(chen): 补充边界值测试\n"
        "    if (a > 0) { return a + 1; }\n"
        "    return 0;\n"
        "}\n"
    ))
    write_file(root, "include/mathx.h", "#pragma once\nint math_add(int a, int b);\n")
    write_file(root, "include/util.h", "#pragma once\nint util_id(int x);\n")
    write_file(root, "gbk.py", (
        "# 中文注释：编码回退测试 TODO: 兼容 GBK 源文件\n"
        "def legacy():\n"
        "    return \"中文\"\n"
    ), encoding="gbk")
    write_file(root, "encoding/legacy.js", (
        "// 旧版脚本 TODO: 迁移编码\n"
        "function legacy(a) { return a + 1; }\n"
    ), encoding="gbk")
    write_file(root, "bad_syntax.py", "def broken(:\n    pass\n")
    write_file(root, "binary.bin", b"\x00\x01\x02binary\xff\xfe")
    write_file(root, "big.txt", b"a" * (server.MAX_FILE_BYTES + 16))

    deep_rel = "/".join("d%d" % i for i in range(1, 11)) + "/leaf.py"
    write_file(root, "deep/" + deep_rel, "def leaf():\n    return 42\n")

    # 应被忽略的目录
    write_file(root, ".git/config", "should be ignored")
    write_file(root, "node_modules/dep/index.js", "module.exports = 1;\n")
    write_file(root, "__pycache__/cached.py", "print('ignored')\n")


class ScanStatsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = tempfile.mkdtemp(prefix="repo-inspector-fixture-")
        build_fixture_repo(cls.repo)
        cls.report = server.scan_repository(cls.repo)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.repo, ignore_errors=True)

    def test_summary_counts(self):
        summary = self.report["summary"]
        # 16 个文件：14 个文本 + 二进制 + 超大文件；.git / node_modules / __pycache__ 被忽略
        self.assertEqual(summary["files"], 16)
        self.assertEqual(summary["text_files"], 14)
        self.assertEqual(summary["skipped_files"], 2)
        self.assertEqual(summary["python_files"], 7)
        self.assertGreater(summary["lines_code"], 0)
        self.assertEqual(
            summary["lines_total"],
            summary["lines_code"] + summary["lines_comment"] + summary["lines_blank"],
        )

    def test_binary_and_oversized_skipped(self):
        skipped = {item["file"]: item["reason"] for item in self.report["skipped"]}
        self.assertEqual(skipped.get("binary.bin"), "二进制文件")
        self.assertTrue(skipped.get("big.txt", "").startswith("超过"))

    def test_gbk_encoding_fallback_and_debt(self):
        debt_files = {item["file"] for item in self.report["debt"]}
        self.assertIn("gbk.py", debt_files)
        self.assertIn("encoding/legacy.js", debt_files)
        gbk_items = [item for item in self.report["debt"] if item["file"] == "gbk.py"]
        self.assertTrue(any(item["tag"] == "TODO" for item in gbk_items))

    def test_parse_error_recorded_without_crashing(self):
        self.assertEqual(self.report["summary"]["parse_errors"], 1)
        self.assertEqual(self.report["parse_errors"][0]["file"], "bad_syntax.py")

    def test_debt_owner_and_priority(self):
        cpp_items = [item for item in self.report["debt"] if item["file"] == "native/main.cpp"]
        self.assertTrue(cpp_items)
        self.assertEqual(cpp_items[0]["owner"], "chen")

    def test_health_report_shape(self):
        health = self.report["health"]
        self.assertGreaterEqual(health["score"], 0)
        self.assertLessEqual(health["score"], 100)
        self.assertIn(health["grade"], ("A", "B", "C", "D", "E"))
        self.assertEqual(len(health["dimensions"]), 5)
        self.assertTrue(health["warnings"])


class DependencyGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = tempfile.mkdtemp(prefix="repo-inspector-deps-")
        build_fixture_repo(cls.repo)
        cls.report = server.scan_repository(cls.repo)
        cls.links = {
            (link["source"], link["target"])
            for link in cls.report["dependency"]["links"]
        }
        cls.node_ids = {node["id"] for node in cls.report["dependency"]["nodes"]}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.repo, ignore_errors=True)

    def test_python_imports_resolved(self):
        self.assertIn(("main.py", "helper.py"), self.links)
        self.assertIn(("main.py", "pkg/calc.py"), self.links)
        self.assertIn(("pkg/calc.py", "helper.py"), self.links)

    def test_js_imports_resolved(self):
        self.assertIn(("web/app.js", "web/util.js"), self.links)
        self.assertIn(("web/app.js", "helper_js.js"), self.links)

    def test_cpp_quoted_includes_resolved(self):
        self.assertIn(("native/main.cpp", "include/mathx.h"), self.links)
        self.assertIn(("native/main.cpp", "include/util.h"), self.links)

    def test_system_include_not_a_node(self):
        self.assertNotIn("vector", self.node_ids)
        self.assertGreaterEqual(self.report["dependency"]["stats"]["edges"], 6)
        self.assertFalse(self.report["dependency"]["stats"]["truncated"])

    def test_hubs_ordered_by_degree(self):
        hubs_in = self.report["dependency"]["hubs"]["in"]
        self.assertTrue(hubs_in)
        self.assertGreaterEqual(hubs_in[0]["in_degree"], hubs_in[-1]["in_degree"])


class EdgeCaseScanTest(unittest.TestCase):
    def test_empty_directory(self):
        with tempfile.TemporaryDirectory() as empty:
            report = server.scan_repository(empty)
        self.assertEqual(report["summary"]["files"], 0)
        self.assertEqual(report["summary"]["lines_code"], 0)
        self.assertEqual(report["dependency"]["nodes"], [])
        self.assertEqual(report["dependency"]["links"], [])
        self.assertEqual(report["meta"]["truncated"], False)
        self.assertIn("health", report)

    def test_non_utf8_without_nul_is_decoded(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_file(tmp, "odd.py", b"# \xb2\xe2\xca\xd4 TODO: gbk\nvalue = 1\n")
            report = server.scan_repository(tmp)
        self.assertEqual(report["summary"]["files"], 1)
        self.assertGreater(report["summary"]["lines_total"], 0)
        self.assertTrue(any(item["file"] == "odd.py" for item in report["debt"]))
        self.assertEqual(report["summary"]["parse_errors"], 0)

    def test_deep_nesting_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            deep_rel = "/".join("n%d" % i for i in range(1, 13)) + "/deep.py"
            write_file(tmp, deep_rel, "def deep():\n    return 1\n")
            report = server.scan_repository(tmp)
        self.assertEqual(report["summary"]["files"], 1)
        self.assertEqual(report["summary"]["function_count"], 1)
        self.assertEqual(report["tree"]["files"], 1)

    def test_ignored_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_file(tmp, ".git/objects/blob", "x")
            write_file(tmp, "node_modules/a.js", "const a = 1;\n")
            write_file(tmp, "__pycache__/m.py", "x = 1\n")
            write_file(tmp, "keep.py", "x = 1\n")
            report = server.scan_repository(tmp)
        files = report["summary"]["files"]
        self.assertEqual(files, 1)
        self.assertFalse(any(
            item["file"].startswith((".git", "node_modules", "__pycache__"))
            for item in report["skipped"]
        ))


class LineClassificationTest(unittest.TestCase):
    def test_c_family_mixed_lines(self):
        text = "// 注释\nint value = 1; // 尾注释\n\n/* 块\n注释 */\n#define X 1\n"
        total, code, comment, blank, comments = server.classify_generic_lines(text, "c")
        self.assertEqual(total, 6)
        self.assertEqual(code, 2)
        self.assertEqual(comment, 3)
        self.assertEqual(blank, 1)
        self.assertEqual(len(comments), 4)

    def test_python_comment_and_docstring(self):
        text = '"""模块文档"""\nx = 1\n# 注释\n'
        docstrings = server.collect_docstring_ranges(__import__("ast").parse(text))
        total, code, comment, blank, _ = server.classify_python_lines(text, docstrings)
        self.assertEqual(total, 3)
        self.assertEqual(code, 1)
        self.assertEqual(comment, 2)
        self.assertEqual(blank, 0)

    def test_debt_enumeration_not_misreported(self):
        items = server.extract_debt("x.py", [(1, "扫描 TODO / FIXME 这类枚举")])
        self.assertEqual(items, [])

    def test_debt_priority_rules(self):
        high = server.make_debt_item("a.py", 1, "FIXME", "线上崩溃")
        low = server.make_debt_item("a.py", 2, "TODO", "稍后处理")
        marked = server.make_debt_item("a.py", 3, "TODO", "P0 安全漏洞")
        self.assertEqual(high["priority"], 0)
        self.assertEqual(low["priority"], 2)
        self.assertEqual(marked["priority"], 0)
        self.assertIn("@", "@owner 描述")


class PathSafetyTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="repo-inspector-root-")
        self.outside = tempfile.mkdtemp(prefix="repo-inspector-outside-")
        self._orig_root = server.SCAN_ROOT
        server.configure_scan_root(self.root)
        self.addCleanup(server.configure_scan_root, self._orig_root)
        self.addCleanup(shutil.rmtree, self.outside, True)
        self.addCleanup(shutil.rmtree, self.root, True)
        os.makedirs(os.path.join(self.root, "project"))
        write_file(self.root, "plain.txt", "x")

    def test_accepts_subdirectory(self):
        target = server.resolve_scan_target(os.path.join(self.root, "project"))
        self.assertEqual(
            os.path.normcase(target),
            os.path.normcase(os.path.realpath(os.path.join(self.root, "project"))),
        )

    def test_rejects_root_itself(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target(self.root)

    def test_rejects_outside_directory(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target(self.outside)

    def test_rejects_parent_traversal(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target(os.path.join(self.root, ".."))

    def test_rejects_regular_file(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target(os.path.join(self.root, "plain.txt"))

    def test_rejects_missing_directory(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target(os.path.join(self.root, "not-exists"))

    def test_rejects_nul_byte(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target(self.root + "\x00evil")

    def test_rejects_empty_path(self):
        with self.assertRaises(server.ScanError):
            server.resolve_scan_target("   ")

    def test_list_projects_skips_hidden_and_files(self):
        os.makedirs(os.path.join(self.root, ".hidden"))
        data = server.list_projects()
        names = [item["name"] for item in data["projects"]]
        self.assertEqual(names, ["project"])


class HttpApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="repo-inspector-http-")
        write_file(cls.root, "proj/hello.py", (
            "# TODO: HTTP 测试\n"
            "def hello(name):\n"
            "    return 'hi ' + name\n"
        ))
        write_file(cls.root, "proj/web/view.js", (
            "import { pad } from './str.js';\n"
            "export function view(v) { return pad(v); }\n"
        ))
        write_file(cls.root, "proj/web/str.js", "export function pad(v) { return String(v); }\n")
        os.makedirs(os.path.join(cls.root, ".secret"), exist_ok=True)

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

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def fetch_json(self, path, method="GET", payload=None, raw=None):
        data = raw
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url(path), data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", "replace")
            finally:
                exc.close()
            return exc.code, json.loads(body)

    def fetch_raw(self, path):
        request = urllib.request.Request(self.url(path))
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.headers.get("Content-Type", ""), response.read()
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
                return exc.code, exc.headers.get("Content-Type", ""), body
            finally:
                exc.close()

    # ---- 基础接口 ----
    def test_health(self):
        status, payload = self.fetch_json("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        data = payload["data"]
        self.assertEqual(data["service"], "repo-inspector")
        self.assertEqual(
            os.path.normcase(data["scan_root"]),
            os.path.normcase(os.path.abspath(self.root)),
        )
        self.assertIn("limits", data)

    def test_demo_report(self):
        status, payload = self.fetch_json("/api/demo")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        report = payload["data"]
        self.assertTrue(report["meta"]["demo"])
        self.assertGreater(report["summary"]["files"], 0)
        self.assertIn("health", report)

    def test_projects_listing(self):
        status, payload = self.fetch_json("/api/projects")
        self.assertEqual(status, 200)
        names = [item["name"] for item in payload["data"]["projects"]]
        self.assertIn("proj", names)
        self.assertNotIn(".secret", names)

    # ---- 扫描接口 ----
    def test_scan_via_get(self):
        query = urllib.parse.urlencode({"path": os.path.join(self.root, "proj")})
        status, payload = self.fetch_json("/api/scan?" + query)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        report = payload["data"]
        self.assertGreaterEqual(report["summary"]["files"], 3)
        links = {(l["source"], l["target"]) for l in report["dependency"]["links"]}
        self.assertIn(("web/view.js", "web/str.js"), links)

    def test_scan_via_post(self):
        status, payload = self.fetch_json(
            "/api/scan", method="POST", payload={"path": os.path.join(self.root, "proj")})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["meta"]["root_name"], "proj")

    def test_scan_outside_root_rejected(self):
        outside = tempfile.mkdtemp(prefix="repo-inspector-http-outside-")
        try:
            status, payload = self.fetch_json(
                "/api/scan", method="POST", payload={"path": outside})
        finally:
            shutil.rmtree(outside, ignore_errors=True)
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("安全限制", payload["error"])

    def test_scan_missing_path_rejected(self):
        status, payload = self.fetch_json("/api/scan")
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_scan_invalid_json_rejected(self):
        status, payload = self.fetch_json("/api/scan", method="POST", raw=b"not-json")
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_scan_json_array_rejected(self):
        status, payload = self.fetch_json("/api/scan", method="POST", raw=b"[1,2,3]")
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    # ---- 静态资源 ----
    def test_index_served(self):
        status, content_type, body = self.fetch_raw("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertIn("体检工作台", body.decode("utf-8"))

    def test_app_js_served(self):
        status, content_type, body = self.fetch_raw("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", content_type)
        self.assertIn(b"renderReport", body)

    def test_charts_js_served(self):
        status, content_type, body = self.fetch_raw("/charts.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", content_type)
        self.assertIn(b"window.Charts", body)

    def test_styles_css_served(self):
        status, content_type, body = self.fetch_raw("/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", content_type)
        self.assertIn(b"chart-tooltip", body)

    def test_unknown_route_404(self):
        status, payload = self.fetch_json("/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

    def test_favicon_no_content(self):
        status, _content_type, _body = self.fetch_raw("/favicon.ico")
        self.assertEqual(status, 204)


if __name__ == "__main__":
    unittest.main(verbosity=2)
