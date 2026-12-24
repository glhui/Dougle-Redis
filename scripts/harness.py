#!/usr/bin/env python3
"""Dougle-Redis Software Factory Harness Layer.

Deterministic stage state machine, decoupled build/test/sanitizer gate runner,
blind-box report desensitizer, and multi-agent CLI pipeline driver.
Never performs any mutating Git operations.
"""

from __future__ import annotations

import argparse
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SPECS_DIR = ROOT_DIR / "specs"
MODULES_JSON = SPECS_DIR / "modules.json"
BUILD_DIR = ROOT_DIR / "build"
REGISTRY_LOCK = BUILD_DIR / ".modules.lock"
REPORTS_DIR = BUILD_DIR / "reports"
NORMAL_LIB = BUILD_DIR / "libdougle_test.so"
SANITIZE_DIR = BUILD_DIR / "sanitize"
SANITIZE_LIB = SANITIZE_DIR / "libdougle_test.so"
TEMP_DIR = Path("/tmp/opencode/dougle-harness")


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def registry_lock():
    REGISTRY_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with REGISTRY_LOCK.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def load_registry() -> dict:
    if not MODULES_JSON.exists():
        return {"schema_version": 1, "modules": {}}
    with MODULES_JSON.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_registry(registry: dict) -> None:
    SPECS_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(registry, indent=2, ensure_ascii=False) + "\n"
    tmp_path = MODULES_JSON.with_name(f".{MODULES_JSON.name}.{os.getpid()}.tmp")
    tmp_path.write_text(payload, encoding="utf-8")
    os.replace(tmp_path, MODULES_JSON)


def update_module_stages(mod: str, stages: dict[str, str]) -> None:
    with registry_lock():
        registry = load_registry()
        entry = get_module_entry(registry, mod)
        entry["stages"].update(stages)
        entry["updated_at"] = utc_now_iso()
        save_registry(registry)


def get_module_entry(registry: dict, mod: str) -> dict:
    modules = registry.get("modules", {})
    if mod not in modules:
        raise KeyError(
            f"模块 '{mod}' 未在 specs/modules.json 注册。可先执行: "
            f"python3 scripts/harness.py plan-done {mod} --category <cat>"
        )
    return modules[mod]


def discover_test_files(entry: dict, mod: str) -> tuple[list[Path], list[Path]]:
    patterns = entry.get("test_patterns", {})
    unit_patterns = patterns.get("unit") or [f"tests/unit/test_{mod}*.py"]
    smoke_patterns = patterns.get("smoke") or [f"tests/smoke/test_{mod}*.c"]

    unit_files: set[Path] = set()
    for pat in unit_patterns:
        for matched in glob.glob(str(ROOT_DIR / pat)):
            p = Path(matched)
            if p.is_file():
                unit_files.add(p)

    smoke_files: set[Path] = set()
    for pat in smoke_patterns:
        for matched in glob.glob(str(ROOT_DIR / pat)):
            p = Path(matched)
            if p.is_file():
                smoke_files.add(p)

    return sorted(unit_files), sorted(smoke_files)


def primary_sources_exist(entry: dict) -> tuple[bool, list[str]]:
    sources = entry.get("sources", [])
    if not sources:
        return False, []
    missing = [src for src in sources if not (ROOT_DIR / src).is_file()]
    return len(missing) == 0, missing


def headers_exist(entry: dict) -> tuple[bool, list[str]]:
    headers = entry.get("headers", [])
    if not headers:
        return False, []
    missing = [hdr for hdr in headers if not (ROOT_DIR / hdr).is_file()]
    return len(missing) == 0, missing


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def redact_sensitive_text(text: str) -> str:
    if not text:
        return ""
    out = text.replace(str(ROOT_DIR) + "/", "")
    out = out.replace(str(ROOT_DIR), ".")
    out = re.sub(
        r"(?:\.\./|/[^\s:]+/)?redis-5\.0\.14\.1-reference(?:/[^\s:)\"']+)?(?::\d+(?::\d+)?)?",
        "<reference-redacted>",
        out,
    )
    out = re.sub(
        r"(?:\.\./|\./|/[^\s:]+/)?tests/[^\s:)\"']+(?::\d+(?::\d+)?)?",
        "<test-path>",
        out,
    )
    out = re.sub(
        r"(?:\.\./|\./|/[^\s:]+/)?bin/(?:smoke|test)_[^\s:)\"']+(?::\d+(?::\d+)?)?",
        "<test-bin>",
        out,
    )
    out = re.sub(
        r"/tmp/opencode/dougle-harness/[^\s:)\"']+(?::\d+(?::\d+)?)?",
        "<temp-artifact>",
        out,
    )
    return out


def extract_sanitizer_stack_top(raw_output: str, max_frames: int = 8) -> list[str]:
    if not raw_output:
        return []

    findings: list[str] = []
    in_shadow = False
    frame_count = 0

    for raw_line in raw_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "Shadow bytes around the buggy address" in line or "Shadow byte legend" in line:
            in_shadow = True
            continue
        if in_shadow:
            if line.startswith("==") and "ABORTING" in line:
                in_shadow = False
            else:
                continue

        if (
            "ERROR: AddressSanitizer:" in line
            or "ERROR: LeakSanitizer:" in line
            or "WARNING: AddressSanitizer:" in line
            or "SUMMARY: AddressSanitizer:" in line
            or "SUMMARY: UndefinedBehaviorSanitizer:" in line
            or "SUMMARY: LeakSanitizer:" in line
            or re.match(r"^(?:READ|WRITE) of size \d+", line)
        ):
            clean = re.sub(r"^==\d+==", "", line).strip()
            findings.append(redact_sensitive_text(clean))
            continue

        if "runtime error:" in line:
            if "tests/" in line:
                msg_idx = line.find("runtime error:")
                findings.append(f"<test-Trigger>: {redact_sensitive_text(line[msg_idx:])}")
            else:
                findings.append(redact_sensitive_text(line))
            continue

        frame_match = re.match(r"^#(\d+)\s+0x[0-9a-fA-F]+\s+in\s+(.+)$", line)
        if frame_match and frame_count < max_frames:
            idx = frame_match.group(1)
            rest = frame_match.group(2)
            if "tests/" in rest or "smoke_test_" in rest or "_probe" in rest:
                if not findings or not findings[-1].endswith("<test-caller>"):
                    findings.append(f"#{idx} <test-caller>")
            else:
                findings.append(f"#{idx} {redact_sensitive_text(rest)}")
                frame_count += 1

    return findings


def sanitize_assertion_summary(message: str, body: str) -> str:
    for src in (message, body):
        match = re.search(r"DIAG: ([^\r\n]{1,1000})", src)
        if match:
            return redact_sensitive_text("DIAG: " + match.group(1).strip())

    candidates: list[str] = []

    for src in (message, body):
        if not src:
            continue
        for raw_line in src.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            if stripped.startswith(">"):
                continue
            if stripped.startswith("E "):
                stripped = stripped[2:].strip()
            elif src is body:
                continue

            if re.match(r"^[+\s]*where\b", stripped):
                continue
            if "tests/" in stripped and stripped.endswith("AssertionError"):
                continue

            cleaned = redact_sensitive_text(stripped)
            cleaned = re.sub(
                r"<+CDLL '[^']*', handle [0-9a-fA-F]+ at 0x[0-9a-fA-F]+>+",
                "<c-lib>",
                cleaned,
            )
            cleaned = re.sub(
                r"<+_?FuncPtr object at 0x[0-9a-fA-F]+>+",
                "<c-fn>",
                cleaned,
            )
            cleaned = re.sub(r"\bhandle [0-9a-fA-F]+\b", "handle <redacted>", cleaned)
            cleaned = re.sub(r"0x[0-9a-fA-F]{8,}", "<addr>", cleaned)
            cleaned = re.sub(
                r"\b(?:self\.|lib\.|ctypes\.)[A-Za-z0-9_.]+\([^)]*\)", "<call>", cleaned
            )
            if cleaned and cleaned not in candidates:
                candidates.append(cleaned)

    if not candidates:
        return "断言未通过或测试进程异常退出（测试源码已脱敏）"
    return " | ".join(candidates[:4])


def scenario_from_case_name(case_name: str) -> str:
    base = re.sub(r"^test_", "", case_name)
    base = re.sub(r"\[.*\]$", lambda m: f" (参数特征 {redact_sensitive_text(m.group(0))})", base)
    return base.replace("_", " ")


def parse_pytest_junit(xml_path: Path, raw_stderr: str, raw_stdout: str) -> tuple[dict, list[dict]]:
    stats = {"total": 0, "passed": 0, "failed": 0, "skipped": 0}
    failures: list[dict] = []

    if not xml_path.is_file():
        san = extract_sanitizer_stack_top(raw_stdout + "\n" + raw_stderr)
        failures.append(
            {
                "suite": "unit",
                "case": "<pytest-collection-or-crash>",
                "scenario": "测试加载或子进程运行期中断（例如缺失符号或崩溃）",
                "expected_vs_actual": redact_sensitive_text(
                    next(
                        (
                            ln.strip()
                            for ln in (raw_stderr + "\n" + raw_stdout).splitlines()
                            if any(
                                k in ln
                                for k in (
                                    "AttributeError",
                                    "OSError",
                                    "undefined symbol",
                                    "Fatal Python error",
                                    "Segmentation fault",
                                    "Aborted",
                                )
                            )
                        ),
                        "测试进程非正常退出，未能产出完整结果集",
                    )
                ),
                "sanitizer": san,
            }
        )
        stats["failed"] = 1
        return stats, failures

    tree = ET.parse(xml_path)
    root = tree.getroot()
    testcases = list(root.iter("testcase"))
    stats["total"] = len(testcases)

    for tc in testcases:
        case_name = tc.attrib.get("name", "unknown_case")
        skipped_el = tc.find("skipped")
        failure_el = tc.find("failure")
        error_el = tc.find("error")

        if skipped_el is not None:
            stats["skipped"] += 1
            continue

        problem_el = failure_el if failure_el is not None else error_el
        if problem_el is None:
            stats["passed"] += 1
            continue

        stats["failed"] += 1
        msg = problem_el.attrib.get("message", "")
        body = problem_el.text or ""
        sys_err = (tc.findtext("system-err") or "") + "\n" + raw_stderr
        sys_out = tc.findtext("system-out") or ""
        san = extract_sanitizer_stack_top(body + "\n" + sys_err + "\n" + sys_out)

        failures.append(
            {
                "suite": "unit",
                "case": redact_sensitive_text(case_name),
                "scenario": scenario_from_case_name(case_name),
                "expected_vs_actual": sanitize_assertion_summary(msg, body),
                "sanitizer": san,
            }
        )

    return stats, failures


def compile_and_run_smoke(
    smoke_files: list[Path],
    *,
    lib_dir: Path,
    out_bin_dir: Path,
    sanitize: bool,
    extra_env: dict[str, str] | None = None,
) -> tuple[dict, list[dict]]:
    stats = {"total": len(smoke_files), "passed": 0, "failed": 0, "skipped": 0}
    failures: list[dict] = []
    if not smoke_files:
        return stats, failures

    out_bin_dir.mkdir(parents=True, exist_ok=True)
    cc = os.environ.get("CC", "gcc")
    cflags = [
        "-std=c11",
        "-Wall",
        "-W",
        "-g",
        f"-I{ROOT_DIR / 'src'}",
    ]
    if sanitize:
        cflags.extend(["-O1", "-fno-omit-frame-pointer", "-fsanitize=address,undefined"])
    else:
        cflags.append("-O2")

    ldflags = [
        f"-L{lib_dir}",
        "-ldougle_test",
        f"-Wl,-rpath,{lib_dir}",
        "-lm",
        "-lpthread",
        "-ldl",
    ]

    suite_label = "sanitize-smoke" if sanitize else "smoke"
    for c_file in smoke_files:
        stem = c_file.stem
        bin_path = out_bin_dir / f"smoke_{stem}"
        compile_cmd = [cc, *cflags, str(c_file), "-o", str(bin_path), *ldflags]
        comp = run_cmd(compile_cmd)
        if comp.returncode != 0:
            stats["failed"] += 1
            undef_lines = [
                redact_sensitive_text(ln.strip())
                for ln in comp.stderr.splitlines()
                if "undefined reference" in ln or "implicit declaration" in ln or "error:" in ln
            ]
            # Strip raw test source lines from compiler diagnostics
            filtered_diag = [ln for ln in undef_lines if not ln.startswith("|") and "^" not in ln][
                :4
            ]
            failures.append(
                {
                    "suite": suite_label,
                    "case": stem,
                    "scenario": f"冒烟测试链接/编译契约校验 ({stem})",
                    "expected_vs_actual": " | ".join(filtered_diag)
                    if filtered_diag
                    else "冒烟测试与头文件/符号契约编译链接失败",
                    "sanitizer": [],
                }
            )
            continue

        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)
        proc = run_cmd([str(bin_path)], env=env)
        if proc.returncode == 0:
            stats["passed"] += 1
            continue

        stats["failed"] += 1
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        san = extract_sanitizer_stack_top(combined)

        assert_fn_match = re.search(
            r":\d+:\s*([A-Za-z0-9_]+):\s*Assertion\s+.+?\s+failed",
            combined,
        )
        failed_case = assert_fn_match.group(1) if assert_fn_match else stem

        value_hints: list[str] = []
        for ln in combined.splitlines():
            s = ln.strip()
            if not s or "Assertion `" in s or "Assertion '" in s:
                continue
            if any(tok in s.lower() for tok in ("expected", "actual", "got ", "mismatch", "fail")):
                if "AddressSanitizer" not in s and "SUMMARY:" not in s:
                    value_hints.append(redact_sensitive_text(s))

        if assert_fn_match and not value_hints:
            exp_vs_act = f"C 冒烟断言在函数 `{failed_case}` 处未满足 (exit={proc.returncode})"
        elif value_hints:
            exp_vs_act = " | ".join(value_hints[:3])
        else:
            exp_vs_act = f"冒烟进程非零退出 (exit={proc.returncode})"

        failures.append(
            {
                "suite": suite_label,
                "case": failed_case,
                "scenario": scenario_from_case_name(failed_case),
                "expected_vs_actual": exp_vs_act,
                "sanitizer": san,
            }
        )

    return stats, failures


def run_unit_pytest(
    unit_files: list[Path],
    *,
    test_lib: Path,
    sanitize: bool,
    extra_env: dict[str, str] | None = None,
) -> tuple[dict, list[dict]]:
    if not unit_files:
        return {"total": 0, "passed": 0, "failed": 0, "skipped": 0}, []

    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    xml_path = TEMP_DIR / f"junit_{os.getpid()}_{'san' if sanitize else 'norm'}.xml"
    env = os.environ.copy()
    env["DOUGLE_TEST_LIB"] = str(test_lib)
    if extra_env:
        env.update(extra_env)

    rel_files = [str(p.relative_to(ROOT_DIR)) for p in unit_files]
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--tb=short",
        "--no-header",
        f"--junitxml={xml_path}",
        *rel_files,
    ]
    try:
        proc = run_cmd(cmd, env=env)
        stats, failures = parse_pytest_junit(xml_path, proc.stderr, proc.stdout)
        suite_label = "sanitize-unit" if sanitize else "unit"
        for item in failures:
            item["suite"] = suite_label
        if proc.returncode != 0 and stats["failed"] == 0:
            san = extract_sanitizer_stack_top((proc.stdout or "") + "\n" + (proc.stderr or ""))
            stats["failed"] = 1
            failures.append(
                {
                    "suite": suite_label,
                    "case": "<process-exit>",
                    "scenario": "测试子进程退出阶段检测到异常或 Sanitizer 错误",
                    "expected_vs_actual": f"pytest exit code {proc.returncode}",
                    "sanitizer": san,
                }
            )
        return stats, failures
    finally:
        if xml_path.exists():
            xml_path.unlink()


def find_libasan_path() -> str | None:
    cc = os.environ.get("CC", "gcc")
    proc = run_cmd([cc, "-print-file-name=libasan.so"])
    candidate = (proc.stdout or "").strip()
    if (
        proc.returncode == 0
        and candidate
        and candidate != "libasan.so"
        and Path(candidate).exists()
    ):
        return candidate
    return None


def collect_git_readonly_summary() -> tuple[str, str]:
    st = run_cmd(["git", "status", "--short"])
    status_lines: list[str] = []
    for ln in (st.stdout or "").splitlines():
        if "__pycache__" in ln:
            continue
        status_lines.append(redact_sensitive_text(ln))
    diff_stat = run_cmd(["git", "diff", "--stat", "--", "src", "specs", "Makefile"])
    return "\n".join(status_lines).strip(), redact_sensitive_text((diff_stat.stdout or "").strip())


def format_gate_report(
    *,
    mod: str,
    entry: dict,
    overall: str,
    build_status: str,
    build_diag: str,
    test_lint_status: str,
    test_lint_diag: str,
    suite_stats: dict[str, dict],
    failures: list[dict],
) -> str:
    git_status, git_diff_stat = collect_git_readonly_summary()
    lines: list[str] = [
        f"# 验证报告 · `{mod}`",
        "",
        f"- **生成时间**: `{utc_now_iso()}`",
        f"- **验证结果**: `{overall}`",
        f"- **契约**: `{entry.get('spec', '')}`",
        f"- **公开头文件**: {', '.join(f'`{h}`' for h in entry.get('headers', []))}",
        f"- **实现文件**: {', '.join(f'`{s}`' for s in entry.get('sources', []))}",
        "",
        "## 1. 阶段结果",
        "",
        "| 检查项 | 结果 | 说明 |",
        "| --- | --- | --- |",
        f"| `build-mod` (`check-src`) | `{build_status}` | {build_diag} |",
        f"| `check-test` (lint/tidy) | `{test_lint_status}` | {test_lint_diag} |",
    ]

    for suite_key, label in (
        ("unit", "单元测试"),
        ("smoke", "冒烟测试"),
        ("sanitize_unit", "单元测试（ASan + UBSan）"),
        ("sanitize_smoke", "冒烟测试（ASan + UBSan）"),
    ):
        st = suite_stats.get(suite_key)
        if st is None:
            lines.append(f"| {label} | `SKIP` | 未执行或无匹配测试 |")
        else:
            status_tag = "PASS" if st["failed"] == 0 else "FAIL"
            if st["passed"] == 0 and st["failed"] == 0:
                status_tag = "SKIP"
            detail = (
                f"共 {st['total']} 项，通过 {st['passed']} 项，"
                f"失败 {st['failed']} 项，跳过 {st['skipped']} 项"
            )
            lines.append(f"| {label} | `{status_tag}` | {detail} |")

    lines.append("")
    lines.append("## 2. 失败原因（已脱敏）")
    lines.append("")
    if not failures:
        if overall == "SKIP":
            lines.append("没有实际通过的测试。构建成功，功能尚未验证。")
        elif overall == "PASS":
            lines.append("本次执行的检查均通过。未执行的项目见上表。")
        else:
            lines.append("失败由构建或静态门禁阶段触发，详见上方 阶段结果。")
    else:
        for idx, item in enumerate(failures, start=1):
            lines.append(f"### [{idx}] `{item['suite']}` :: `{item['case']}`")
            lines.append(f"- **输入/场景特征**: {item['scenario']}")
            lines.append(f"- **预期与实际**: `{item['expected_vs_actual']}`")
            if item.get("sanitizer"):
                lines.append("- **Sanitizer 栈顶 (`src/` 视角)**:")
                lines.append("  ```text")
                for frame in item["sanitizer"]:
                    lines.append(f"  {frame}")
                lines.append("  ```")
            lines.append("")

    lines.append("")
    lines.append("## 3. 工作区变更（只读，手动提交）")
    lines.append("")
    lines.append("```text")
    lines.append(git_status if git_status else "（工作区干净）")
    if git_diff_stat:
        lines.append("---")
        lines.append(git_diff_stat)
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def write_report(mod: str, entry: dict, content: str) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    rel_report = entry.get("report") or f"build/reports/{mod}.md"
    report_path = ROOT_DIR / rel_report
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(content, encoding="utf-8")
    return report_path


def contract_digest(entry: dict) -> str:
    """Only public requirements and headers determine the reviewed version."""
    digest = hashlib.sha256()
    for path in [entry["spec"], *entry["headers"]]:
        data = (ROOT_DIR / path).read_bytes()
        digest.update(path.encode() + b"\0" + len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def review_status(entry: dict) -> str:
    approved = entry.get("approved_contract")
    if not approved:
        return "REVIEW" if entry["stages"]["plan"] == "REVIEW" else "LEGACY"
    try:
        if approved != contract_digest(entry):
            return "CHANGED"
    except OSError:
        return "MISSING"
    return "OK" if entry["stages"]["plan"] == "DONE" else "REVIEW"


def cmd_ready(args: argparse.Namespace) -> int:
    entry = get_module_entry(load_registry(), args.mod)
    status = review_status(entry)
    if status != "OK":
        print(
            f"[{status}] 请先核对 {entry['spec']} 和 {entry['headers']}，"
            f"由本人在终端执行 python3 scripts/harness.py approve {args.mod}",
            file=sys.stderr,
        )
        return 1
    print(f"[ready] {entry['spec']} {entry['headers']} {entry['stages']}")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    mod = args.mod
    with registry_lock():
        registry = load_registry()
        entry = get_module_entry(registry, mod)
        digest = contract_digest(entry)
        if "[待确认]" in (ROOT_DIR / entry["spec"]).read_text(encoding="utf-8"):
            print(f"[approve] 请先通过 /plan-mod {mod} 解决 [待确认] 项。", file=sys.stderr)
            return 1
        previous = entry.get("approved_contract")
        if previous and previous != digest:
            entry["stages"].update(build="PENDING", test="PENDING", verify="PENDING")
        entry["approved_contract"] = digest
        entry["stages"]["plan"] = "DONE"
        entry["updated_at"] = utc_now_iso()
        save_registry(registry)
    print(f"[approve] {mod} 已登记本次审核的契约版本。")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    registry = load_registry()
    modules = registry.get("modules", {})
    targets = [args.mod] if args.mod else list(modules.keys())

    header = (
        f"{'MODULE':<10} {'REVIEW':<9} {'PLAN':<8} {'TEST':<8} {'BUILD':<8} "
        f"{'VERIFY':<8} {'SRC_READY':<10} {'TESTS':<8} {'REPORT'}"
    )
    print(header)
    print("-" * len(header))
    for mod in targets:
        if mod not in modules:
            print(f"{mod:<10} (unregistered in specs/modules.json)")
            continue
        entry = modules[mod]
        stages = entry.get("stages", {})
        src_ok, _ = primary_sources_exist(entry)
        unit_f, smoke_f = discover_test_files(entry, mod)
        test_count = f"{len(unit_f)}u/{len(smoke_f)}s"
        rep_rel = entry.get("report", f"build/reports/{mod}.md")
        rep_mark = rep_rel if (ROOT_DIR / rep_rel).is_file() else "-"
        print(
            f"{mod:<10} {review_status(entry):<9} "
            f"{stages.get('plan', 'PENDING'):<8} "
            f"{stages.get('test', 'PENDING'):<8} "
            f"{stages.get('build', 'PENDING'):<8} "
            f"{stages.get('verify', 'PENDING'):<8} "
            f"{('yes' if src_ok else 'no'):<10} "
            f"{test_count:<8} "
            f"{rep_mark}"
        )

    git_status, git_diff_stat = collect_git_readonly_summary()
    print("\n[Git Read-Only Status]")
    print(git_status if git_status else "(clean)")
    if git_diff_stat:
        print("\n[Git Diff Stat (src/ specs/ Makefile)]")
        print(git_diff_stat)
    return 0


def cmd_plan_done(args: argparse.Namespace) -> int:
    mod = args.mod
    with registry_lock():
        registry = load_registry()
        modules = registry.setdefault("modules", {})
        entry = modules.get(mod)
        if entry is None:
            cat = args.category or "ds"
            entry = {
                "category": cat,
                "spec": f"specs/{mod}.md",
                "headers": args.headers or [f"src/{cat}/{mod}.h"],
                "sources": args.sources or [f"src/{cat}/{mod}.c"],
                "optional_sources": [],
                "test_patterns": {
                    "unit": [f"tests/unit/test_{mod}*.py"],
                    "smoke": [f"tests/smoke/test_{mod}*.c"],
                },
                "report": f"build/reports/{mod}.md",
                "stages": {
                    "plan": "PENDING",
                    "test": "PENDING",
                    "build": "PENDING",
                    "verify": "PENDING",
                },
            }
            modules[mod] = entry
        else:
            if args.category:
                entry["category"] = args.category
            if args.headers:
                entry["headers"] = args.headers
            if args.sources:
                entry["sources"] = args.sources

        spec_path = ROOT_DIR / entry["spec"]
        hdr_ok, missing_hdrs = headers_exist(entry)
        if not spec_path.is_file():
            print(f"[plan-done] FAIL: 缺少规格文件 {entry['spec']}", file=sys.stderr)
            return 1
        if not hdr_ok:
            print(f"[plan-done] FAIL: 缺少头文件契约 {missing_hdrs}", file=sys.stderr)
            return 1

        if review_status(entry) != "OK":
            entry["stages"].update(plan="REVIEW", build="PENDING", test="PENDING", verify="PENDING")
            entry.pop("approved_contract", None)
        entry["updated_at"] = utc_now_iso()
        save_registry(registry)
    print(f"[plan-done] {review_status(entry)} {mod} {entry['spec']} {entry['headers']}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    mod = args.mod
    if mod:
        update_module_stages(mod, {"verify": "PENDING", "build": "PENDING"})

    proc = run_cmd(["make", "check-src"])
    if proc.returncode != 0:
        if mod:
            update_module_stages(mod, {"build": "FAIL"})
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode

    if mod:
        with registry_lock():
            registry = load_registry()
            entry = get_module_entry(registry, mod)
            src_ok, missing = primary_sources_exist(entry)
            if src_ok:
                entry["stages"]["build"] = "DONE"
                msg = f"[build-mod] PASS: '{mod}' 源码构建与 check-src 通过 (build=DONE)"
            else:
                entry["stages"]["build"] = "PENDING"
                msg = (
                    f"[build-mod] HEADER-OK: 现有 src/ 检查通过，但 '{mod}' 尚未创建实现文件 "
                    f"{missing} (build=PENDING)"
                )
            entry["updated_at"] = utc_now_iso()
            save_registry(registry)
        print(msg)
    else:
        with registry_lock():
            registry = load_registry()
            for _, item in registry.get("modules", {}).items():
                ok, _ = primary_sources_exist(item)
                if ok:
                    item["stages"]["build"] = "DONE"
                    item["updated_at"] = utc_now_iso()
            save_registry(registry)
        print("[build-mod] PASS: 全量 src/ 构建与 check-src 通过")
    return 0


def cmd_check_test(args: argparse.Namespace) -> int:
    if args.mod:
        update_module_stages(args.mod, {"verify": "PENDING", "test": "PENDING"})
    proc = run_cmd(["make", "check-test-raw"])
    if proc.returncode != 0:
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode

    with registry_lock():
        registry = load_registry()
        targets = [args.mod] if args.mod else list(registry.get("modules", {}).keys())
        for mod in targets:
            entry = registry.get("modules", {}).get(mod)
            if entry is None:
                continue
            unit_f, smoke_f = discover_test_files(entry, mod)
            if unit_f or smoke_f:
                entry["stages"]["test"] = "READY"
                entry["updated_at"] = utc_now_iso()
        save_registry(registry)
    print("[check-test] PASS: tests/ 格式与静态检查通过（未触发任何 src/ 编译）")
    return 0


def cmd_test_mod(args: argparse.Namespace) -> int:
    registry = load_registry()
    mod = args.mod
    entry = get_module_entry(registry, mod)
    unit_files, smoke_files = discover_test_files(entry, mod)

    if not unit_files and not smoke_files:
        print(f"[test-mod] SKIP: 模块 '{mod}' 暂无匹配测试文件")
        return 0

    if not NORMAL_LIB.is_file():
        print(
            f"[test-mod] RED (NO_BUILD): {NORMAL_LIB.relative_to(ROOT_DIR)} 尚未构建；"
            "按解耦规则不隐式触发 src/ 编译，允许处于 RED 状态。"
        )
        return 0

    u_stats, u_fail = run_unit_pytest(unit_files, test_lib=NORMAL_LIB, sanitize=False)
    s_stats, s_fail = compile_and_run_smoke(
        smoke_files,
        lib_dir=BUILD_DIR,
        out_bin_dir=ROOT_DIR / "bin",
        sanitize=False,
    )
    all_fail = u_fail + s_fail
    print(
        f"[test-mod] {mod}: unit({u_stats['passed']}/{u_stats['total']} passed), "
        f"smoke({s_stats['passed']}/{s_stats['total']} passed)"
    )
    if all_fail:
        print(
            f"[test-mod] RED: {len(all_fail)} 个用例未通过"
            f"（详细脱敏诊断请运行 make gate-mod MOD={mod}）"
        )
        for item in all_fail:
            print(f"  - [{item['suite']}] {item['case']}: {item['expected_vs_actual']}")
        return 1
    print(f"[test-mod] GREEN: '{mod}' 测试通过")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    registry = load_registry()
    mod = args.mod
    entry = get_module_entry(registry, mod)

    suite_stats: dict[str, dict] = {}
    failures: list[dict] = []

    src_ok, missing_srcs = primary_sources_exist(entry)
    if not src_ok:
        entry["stages"]["build"] = "PENDING"
        entry["stages"]["verify"] = "FAIL"
        entry["updated_at"] = utc_now_iso()
        update_module_stages(mod, {"build": "PENDING", "verify": "FAIL"})
        report_md = format_gate_report(
            mod=mod,
            entry=entry,
            overall="FAIL",
            build_status="PENDING",
            build_diag=f"缺少实现文件: {', '.join(missing_srcs)}",
            test_lint_status="SKIP",
            test_lint_diag="源码尚未实现，跳过测试运行",
            suite_stats=suite_stats,
            failures=[],
        )
        rep_path = write_report(mod, entry, report_md)
        rel_rep = rep_path.relative_to(ROOT_DIR)
        args.repair_agent = "build"
        print(f"[gate-mod] FAIL: '{mod}' 缺少源码实现 {missing_srcs}。报告: {rel_rep}")
        return 1

    build_proc = run_cmd(["make", "check-src"])
    if build_proc.returncode != 0:
        entry["stages"]["build"] = "FAIL"
        entry["stages"]["verify"] = "FAIL"
        entry["updated_at"] = utc_now_iso()
        update_module_stages(mod, {"build": "FAIL", "verify": "FAIL"})
        diag_lines = [
            redact_sensitive_text(ln.strip())
            for ln in ((build_proc.stderr or "") + "\n" + (build_proc.stdout or "")).splitlines()
            if "error:" in ln or "warning:" in ln
        ][:4]
        diag = " ; ".join(diag_lines) if diag_lines else "make check-src 失败"
        report_md = format_gate_report(
            mod=mod,
            entry=entry,
            overall="FAIL",
            build_status="FAIL",
            build_diag=diag,
            test_lint_status="SKIP",
            test_lint_diag="因源码门禁未通过而跳过",
            suite_stats=suite_stats,
            failures=[],
        )
        rep_path = write_report(mod, entry, report_md)
        rel_rep = rep_path.relative_to(ROOT_DIR)
        args.repair_agent = "build"
        print(f"[gate-mod] FAIL: '{mod}' 源码编译或 clang-tidy 失败。报告: {rel_rep}")
        sys.stderr.write(build_proc.stderr)
        return 1

    entry["stages"]["build"] = "DONE"
    unit_files, smoke_files = discover_test_files(entry, mod)

    if not unit_files and not smoke_files:
        entry["stages"]["test"] = "PENDING"
        entry["stages"]["verify"] = "SKIP"
        entry["updated_at"] = utc_now_iso()
        update_module_stages(mod, {"build": "DONE", "test": "PENDING", "verify": "SKIP"})
        report_md = format_gate_report(
            mod=mod,
            entry=entry,
            overall="SKIP",
            build_status="PASS",
            build_diag="src/ 编译、格式化与 clang-tidy 全部通过",
            test_lint_status="SKIP",
            test_lint_diag=f"未发现 {mod} 测试文件，按规则标记 SKIP 且不阻塞构建",
            suite_stats=suite_stats,
            failures=[],
        )
        rep_path = write_report(mod, entry, report_md)
        print(
            f"[gate-mod] SKIP: '{mod}' 构建通过，测试未就绪标记为 SKIP。"
            f"报告: {rep_path.relative_to(ROOT_DIR)}"
        )
        return 0

    lint_proc = run_cmd(["make", "check-test-raw"])
    if lint_proc.returncode != 0:
        entry["stages"]["verify"] = "FAIL"
        entry["updated_at"] = utc_now_iso()
        update_module_stages(mod, {"build": "DONE", "test": "FAIL", "verify": "FAIL"})
        report_md = format_gate_report(
            mod=mod,
            entry=entry,
            overall="FAIL",
            build_status="PASS",
            build_diag="src/ 编译、格式化与 clang-tidy 全部通过",
            test_lint_status="FAIL",
            test_lint_diag="tests/ 静态门禁 check-test 未通过（需由 test Agent 修复）",
            suite_stats=suite_stats,
            failures=[],
        )
        rep_path = write_report(mod, entry, report_md)
        args.repair_agent = "test"
        print(f"[gate-mod] FAIL: check-test 未通过。报告: {rep_path.relative_to(ROOT_DIR)}")
        return 1

    entry["stages"]["test"] = "READY"

    u_stats, u_fail = run_unit_pytest(unit_files, test_lib=NORMAL_LIB, sanitize=False)
    suite_stats["unit"] = u_stats
    failures.extend(u_fail)

    s_stats, s_fail = compile_and_run_smoke(
        smoke_files,
        lib_dir=BUILD_DIR,
        out_bin_dir=ROOT_DIR / "bin",
        sanitize=False,
    )
    suite_stats["smoke"] = s_stats
    failures.extend(s_fail)

    if not args.no_sanitize:
        san_build = run_cmd(["make", "build-sanitize"])
        if san_build.returncode != 0:
            failures.append(
                {
                    "suite": "sanitizer-build",
                    "case": "build-sanitize",
                    "scenario": "使用 -fsanitize=address,undefined 构建 src/ 共享库",
                    "expected_vs_actual": redact_sensitive_text(
                        (san_build.stderr or "build-sanitize 失败").strip().splitlines()[0]
                        if (san_build.stderr or "").strip()
                        else "build-sanitize 失败"
                    ),
                    "sanitizer": [],
                }
            )
        else:
            san_env_smoke = {
                "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1:allocator_may_return_null=1",
                "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
            }
            ss_stats, ss_fail = compile_and_run_smoke(
                smoke_files,
                lib_dir=SANITIZE_DIR,
                out_bin_dir=SANITIZE_DIR / "bin",
                sanitize=True,
                extra_env=san_env_smoke,
            )
            suite_stats["sanitize_smoke"] = ss_stats
            failures.extend(ss_fail)

            libasan = find_libasan_path()
            if libasan and unit_files:
                TEMP_DIR.mkdir(parents=True, exist_ok=True)
                backup_lib = TEMP_DIR / f"libdougle_test.so.bak.{os.getpid()}"
                shutil.copy2(NORMAL_LIB, backup_lib)
                try:
                    shutil.copy2(SANITIZE_LIB, NORMAL_LIB)
                    san_env_unit = {
                        "LD_PRELOAD": libasan,
                        "ASAN_OPTIONS": (
                            "detect_leaks=0:halt_on_error=1:allocator_may_return_null=1"
                        ),
                        "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
                    }
                    su_stats, su_fail = run_unit_pytest(
                        unit_files,
                        test_lib=NORMAL_LIB,
                        sanitize=True,
                        extra_env=san_env_unit,
                    )
                    suite_stats["sanitize_unit"] = su_stats
                    failures.extend(su_fail)
                finally:
                    if backup_lib.exists():
                        shutil.move(str(backup_lib), str(NORMAL_LIB))

    # An assertion failure alone does not identify the responsible side.
    overall = "PASS" if not failures else "FAIL"
    if not failures and not (u_stats["passed"] or s_stats["passed"]):
        overall = "SKIP"
    entry["stages"]["verify"] = overall
    entry["updated_at"] = utc_now_iso()
    update_module_stages(mod, {"build": "DONE", "test": "READY", "verify": overall})

    report_md = format_gate_report(
        mod=mod,
        entry=entry,
        overall=overall,
        build_status="PASS",
        build_diag="src/ 编译、格式化与 clang-tidy 全部通过",
        test_lint_status="PASS",
        test_lint_diag="tests/ 格式与静态检查通过",
        suite_stats=suite_stats,
        failures=failures,
    )
    rep_path = write_report(mod, entry, report_md)
    print(report_md)
    print(f"[gate-mod] {overall}: 脱敏报告已写入 {rep_path.relative_to(ROOT_DIR)}")
    return 1 if overall == "FAIL" else 0


def invoke_opencode_agent(agent: str, prompt: str, model: str | None = None) -> int:
    opencode_bin = shutil.which("opencode")
    if not opencode_bin:
        local = Path.home() / ".opencode/bin/opencode"
        if local.is_file():
            opencode_bin = str(local)
    if not opencode_bin:
        print("[harness] ERROR: 未在 PATH 中找到 `opencode` CLI。", file=sys.stderr)
        return 1
    cmd = [opencode_bin, "run", "--agent", agent]
    if model:
        cmd.extend(["--model", model])
    cmd.append(prompt)
    print(f"\n==> [Harness] 启动角色会话: agent={agent}")
    proc = subprocess.run(cmd, cwd=str(ROOT_DIR), check=False)
    return proc.returncode


def cmd_run(args: argparse.Namespace) -> int:
    mod = args.mod
    stages = [s.strip() for s in args.stages.split(",")]
    if any(s not in {"plan", "test", "build", "verify"} for s in stages):
        print("[run] 仅支持 plan、build、test、verify。", file=sys.stderr)
        return 1
    if "plan" in stages:
        rc = invoke_opencode_agent(
            "spec",
            f"为 {mod} 执行 Plan。按 .opencode/commands/plan-mod.md，"
            f"将模块名替换为 {mod}。完成 plan-done 后停下等待人工审核。",
            args.model,
        )
        if rc == 0:
            print(
                f"[run] 已停止在审核环节。请检查 /plan-mod {mod} 的实际产物。"
                "审核通过后另行启动后续阶段。"
            )
        return rc
    if cmd_ready(args):
        return 1

    entry = get_module_entry(load_registry(), mod)
    contract = f"{entry['spec']} 和 {', '.join(entry['headers'])}"
    report = entry.get("report", f"build/reports/{mod}.md")

    def worker(stage: str, repair: bool = False) -> int:
        if cmd_ready(args):
            return 1
        update_module_stages(mod, {stage: "PENDING", "verify": "PENDING"})
        if stage == "test":
            task = f"仅按契约在 tests/ 下编写测试并运行 make check-test MOD={mod}。"
            if repair:
                task = f"仅修复测试静态检查错误，运行 make check-test MOD={mod}。"
        else:
            task = f"实现 {', '.join(entry['sources'])}，运行 make build-mod MOD={mod}。"
            if repair:
                task = (
                    f"仅按本轮脱敏报告 {report} 修复确定违反契约的实现，"
                    f"再运行 make build-mod MOD={mod}。无法确定原因则停止。"
                )
        rc = invoke_opencode_agent(stage, f"模块 {mod}，契约 {contract}。{task}", args.model)
        if rc:
            return rc
        current = get_module_entry(load_registry(), mod)
        expected = "DONE" if stage == "build" else "READY"
        if current["stages"][stage] != expected:
            print(f"[run] {stage} 未达到 {expected}，停止。", file=sys.stderr)
            return 1
        return 0

    for stage in ("build", "test"):
        if stage in stages and (rc := worker(stage)):
            return rc
    if "verify" in stages:
        for attempt in range(max(0, args.max_retries) + 1):
            if cmd_ready(args):
                return 1
            args.repair_agent = None
            rc = cmd_gate(args)
            current = get_module_entry(load_registry(), mod)
            if current["stages"]["verify"] == "SKIP":
                print("[run] SKIP 未验证。请补测试后再运行。", file=sys.stderr)
                return 1
            if not rc:
                break
            if not args.repair_agent or attempt >= args.max_retries:
                print(f"[run] 请根据 {report} 核对契约、测试或环境。", file=sys.stderr)
                return rc
            if rc := worker(args.repair_agent, repair=True):
                return rc
    return cmd_status(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Dougle-Redis Software Factory Harness Layer (No-Git-Mutation)"
    )
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_status = sub.add_parser("status", help="查看模块状态机与只读 Git 摘要")
    p_status.add_argument("mod", nargs="?", help="可选模块名（如 sds）")
    p_status.set_defaults(func=cmd_status)

    p_plan = sub.add_parser("plan-done", help="登记或确认模块 Plan 契约已落仓")
    p_plan.add_argument("mod", help="模块名（如 dict）")
    p_plan.add_argument("--category", help="src 子目录分类（如 memory/ds/types）")
    p_plan.add_argument(
        "--header", dest="headers", action="append", help="头文件路径（可多次传入）"
    )
    p_plan.add_argument(
        "--source", dest="sources", action="append", help="源文件路径（可多次传入）"
    )
    p_plan.set_defaults(func=cmd_plan_done)

    for name, fn, help_text in (
        ("ready", cmd_ready, "只读检查人工审核版本"),
        ("approve", cmd_approve, "仅由开发者本人登记已审核的契约和所有公开头文件"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("mod")
        command.set_defaults(func=fn)

    p_build = sub.add_parser("build", help="仅执行 src/ 构建与静态检查（独立于测试）")
    p_build.add_argument("mod", nargs="?", help="可选模块名")
    p_build.set_defaults(func=cmd_build)

    p_ct = sub.add_parser("check-test", help="仅执行 tests/ 静态门禁（不触发 src/ 编译）")
    p_ct.add_argument("mod", nargs="?", help="可选模块名")
    p_ct.set_defaults(func=cmd_check_test)

    p_tm = sub.add_parser("test-mod", help="在不触发 src/ 编译的前提下运行指定模块测试")
    p_tm.add_argument("mod", help="模块名")
    p_tm.set_defaults(func=cmd_test_mod)

    p_gate = sub.add_parser("gate", help="运行构建 + 测试 + Sanitizer 门禁并产出脱敏报告")
    p_gate.add_argument("mod", help="模块名")
    p_gate.add_argument("--no-sanitize", action="store_true", help="跳过 ASan/UBSan 阶段")
    p_gate.set_defaults(func=cmd_gate)

    p_run = sub.add_parser("run", help="Plan 后停下审核，或执行 Build -> Test -> Gate")
    p_run.add_argument("mod", help="模块名")
    p_run.add_argument(
        "--stages",
        default="plan",
        help="默认 plan。含 plan 时只规划。审核后用 build,test,verify",
    )
    p_run.add_argument("--max-retries", type=int, default=3, help="Gate 失败后最大自动修复轮数")
    p_run.add_argument("--model", help="可选覆盖模型 ID（provider/model）")
    p_run.add_argument("--no-sanitize", action="store_true", help="跳过 ASan/UBSan 阶段")
    p_run.set_defaults(func=cmd_run)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.mod and not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*", args.mod):
            parser.error("无效模块名")
        if args.mod and args.subcmd in {"build", "check-test", "test-mod", "gate"}:
            entry = get_module_entry(load_registry(), args.mod)
            if review_status(entry) != "LEGACY" and cmd_ready(args):
                return 1
        return args.func(args)
    except (KeyError, OSError) as exc:
        print(f"[harness] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
