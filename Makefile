# Dougle-Redis 顶层 Makefile
#
# 用法（与 Redis 源码相同的习惯，实际规则在 src/Makefile）：
#   make                  # 默认 MALLOC=libc
#   make MALLOC=jemalloc  # 切换到 jemalloc（自动构建 deps/jemalloc）
#   make check-src        # src/ 编译 + clang-format + clang-tidy 门禁（build agent 用）
#   make check-test       # tests/ clang-format + clang-tidy + ruff 门禁（test agent 用）
#   make test             # 构建并运行 PyTest 单元测试（tests/unit）
#   make smoke            # 构建并运行 CTest 冒烟测试（tests/smoke）
#   make clean            # 清理本项目目标文件
#   make distclean        # 连同 deps 一起清理
#   make docker-build     # 构建开发镜像
#   make docker-run       # 在容器内挂载本项目并进入 bash

default: all

# 未在本文件定义的 target 一律透传给 src/Makefile（Redis 式委托）。
# 命令行变量（如 MALLOC=jemalloc）会通过 MAKEFLAGS 自动传入子 make。
.DEFAULT:
	cd src && $(MAKE) $@

IMAGE ?= dougle-redis-dev

docker-build:
	docker build -f docker/Dockerfile -t $(IMAGE) .

docker-run:
	docker run --rm -it -v "$(CURDIR)":/workspace -w /workspace $(IMAGE) bash

.PHONY: default docker-build docker-run