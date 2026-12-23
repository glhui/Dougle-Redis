import os
import random
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROBE_SRC = os.path.join(ROOT, "tests", "unit", "zmalloc_sanitizer_probe.c")
SRC_DIR = os.path.join(ROOT, "src")
BUILD_DIR = os.path.join(ROOT, "build")


def _backend():
    stamp = os.path.join(BUILD_DIR, ".malloc-choice")
    choice = "libc"
    if os.path.isfile(stamp):
        choice = open(stamp).read().strip() or "libc"
    if choice == "jemalloc":
        return (
            os.path.join(SRC_DIR, "memory", "zmalloc_jemalloc.c"),
            [
                "-DUSE_JEMALLOC",
                "-I" + os.path.join(ROOT, "deps", "jemalloc", "include"),
            ],
            [os.path.join(ROOT, "deps", "jemalloc", "lib", "libjemalloc.a")],
        )
    return os.path.join(SRC_DIR, "memory", "zmalloc_libc.c"), ["-DUSE_MALLOC_LIBC"], []


def _build_probe(tmp_path):
    backend, defines, extra_libs = _backend()
    exe = str(tmp_path / "zmalloc_sanitizer_probe")
    cmd = [
        "cc",
        "-std=c11",
        "-Wall",
        "-W",
        "-O1",
        "-g",
        "-fsanitize=address,undefined",
        "-fno-omit-frame-pointer",
        "-I" + SRC_DIR,
        *defines,
        "-o",
        exe,
        PROBE_SRC,
        backend,
        *extra_libs,
        "-lm",
        "-lpthread",
        "-ldl",
    ]
    subprocess.run(cmd, check=True)
    return exe


def _run(exe, arg, timeout=120):
    env = dict(os.environ)
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:allocator_may_return_null=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    return subprocess.run(
        [exe, arg],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


def test_asan_ubsan_random_seeds(tmp_path):
    exe = _build_probe(tmp_path)
    seeds = [1, 20261223, random.SystemRandom().randrange(1, 2**31 - 1)]
    for seed in seeds:
        res = _run(exe, str(seed))
        assert res.returncode == 0, res.stderr
        assert "AddressSanitizer" not in res.stderr
        assert "runtime error:" not in res.stderr


def test_asan_detects_out_of_bounds(tmp_path):
    exe = _build_probe(tmp_path)
    res = _run(exe, "--oob-probe")
    assert res.returncode != 0
    assert "AddressSanitizer" in res.stderr


def test_oom_handler_under_sanitizers(tmp_path):
    exe = _build_probe(tmp_path)
    res = _run(exe, "--oom-probe")
    assert res.returncode == 0, res.stderr
