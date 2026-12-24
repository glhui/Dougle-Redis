# Dougle-Redis 顶层 Makefile
#
# 用法（与 Redis 源码相同的习惯，底层编译规则在 src/Makefile，编排门禁在 scripts/harness.py）：
#   make                        # 默认 MALLOC=libc，仅编译 src/
#   make MALLOC=jemalloc        # 切换到 jemalloc（自动构建 deps/jemalloc）
#   make check-src              # src/ 编译 + clang-format + clang-tidy 门禁
#   make build-mod [MOD=<mod>]  # 独立构建与检查 src/ 并更新模块 build 状态（不依赖测试）
#   make check-test [MOD=<mod>] # 纯 tests/ clang-format + clang-tidy + ruff 门禁（不触发 src/ 编译）
#   make test-mod MOD=<mod>     # 纯测试运行（不隐式编译 src/；未构建时允许处于 RED 状态）
#   make gate-mod MOD=<mod>     # Harness 统一门禁（构建 + 测试/SKIP + Sanitizer + 脱敏报告 build/reports/<mod>.md）
#   make harness-status         # 查看 specs/modules.json 阶段状态机与只读 Git 摘要
#   make test                   # 开发者手动构建并运行全量 PyTest（tests/unit）
#   make smoke                  # 开发者手动构建并运行全量 CTest（tests/smoke）
#   make clean                  # 清理本项目目标文件
#   make distclean              # 连同 deps 一起清理
#   make docker-build           # 构建开发镜像
#   make docker-run             # 在容器内挂载本项目并进入 bash

default: all

MOD ?=

build-mod:
	python3 scripts/harness.py build $(MOD)

check-test:
	python3 scripts/harness.py check-test $(MOD)

test-mod:
	@if [ -z "$(MOD)" ]; then echo "用法: make test-mod MOD=<mod>" >&2; exit 1; fi
	python3 scripts/harness.py test-mod $(MOD)

gate-mod:
	@if [ -z "$(MOD)" ]; then echo "用法: make gate-mod MOD=<mod>" >&2; exit 1; fi
	python3 scripts/harness.py gate $(MOD)

harness-status:
	python3 scripts/harness.py status $(MOD)

# 未在本文件定义的 target 一律透传给 src/Makefile（Redis 式委托）。
# 命令行变量（如 MALLOC=jemalloc）会通过 MAKEFLAGS 自动传入子 make。
.DEFAULT:
	cd src && $(MAKE) $@

IMAGE ?= dougle-redis-dev

docker-build:
	docker build -f docker/Dockerfile -t $(IMAGE) .

docker-run:
	docker run --rm -it -v "$(CURDIR)":/workspace -w /workspace $(IMAGE) bash

.PHONY: default build-mod check-test test-mod gate-mod harness-status docker-build docker-run