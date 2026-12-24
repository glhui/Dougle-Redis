# Dougle-Redis src 构建规则
#
# 目录约定（include 时带模块前缀，如 #include "memory/zmalloc.h"）：
#   core/         服务器核心：入口、server 结构、配置、事件循环、命令表
#   memory/       内存抽象：zmalloc（第一步）
#   ds/           底层数据结构：sds、adlist、dict、intset、ziplist、skiplist...
#   types/        对象系统与类型命令：object、t_string、t_list、t_hash...
#   net/          网络：anet、networking、客户端连接
#   persistence/  持久化：rdb、aof
#   replication/  复制 / 哨兵 / 集群（后期）
#   util/         通用工具：crc64、sha1、lzf、随机数、字符串工具
#
# 分配器切换：
#   make MALLOC=libc      （默认，zmalloc 走 malloc/free）
#   make MALLOC=jemalloc  （zmalloc 走 je_malloc/je_free，deps 自动构建）
#   切换 MALLOC 时会自动清理旧目标文件，避免两种分配器的 .o 混用。

export PATH := $(HOME)/.local/bin:$(PATH)

CC ?= gcc
CLANG_FORMAT ?= clang-format
CLANG_TIDY ?= clang-tidy
OPTIMIZATION ?= -O2
CFLAGS += -std=c11 -Wall -W -Wno-missing-field-initializers \
          $(OPTIMIZATION) -g -ggdb -fPIC -I.
LDFLAGS +=
LIBS = -lm -lpthread -ldl

MALLOC ?= libc

# ---------- 源文件与产物 ----------
MODULES = core memory ds types net persistence replication util
ALL_SRC_C = $(wildcard *.c) $(foreach d,$(MODULES),$(wildcard $(d)/*.c))
ALL_SRC_H = $(wildcard *.h) $(foreach d,$(MODULES),$(wildcard $(d)/*.h))
# 分配器后端：两份自包含实现，只编入选中的一个
SOURCES := $(filter-out memory/zmalloc_libc.c memory/zmalloc_jemalloc.c,$(ALL_SRC_C))
ifeq ($(MALLOC),libc)
  SOURCES += memory/zmalloc_libc.c
else ifeq ($(MALLOC),jemalloc)
  SOURCES += memory/zmalloc_jemalloc.c
endif

BUILD_DIR = ../build
OBJ_DIR = $(BUILD_DIR)/obj
OBJECTS = $(patsubst %.c,$(OBJ_DIR)/%.o,$(SOURCES))
DEPS = $(OBJECTS:.o=.d)
TARGET = ../bin/dougle-server
SERVER_MAIN_OBJ = $(OBJ_DIR)/core/server.o
TEST_OBJECTS = $(filter-out $(SERVER_MAIN_OBJ),$(OBJECTS))
TEST_LIB = $(BUILD_DIR)/libdougle_test.so

SAN_DIR = $(BUILD_DIR)/sanitize
SAN_OBJ_DIR = $(SAN_DIR)/obj
SAN_SOURCES = $(filter-out core/server.c,$(SOURCES))
SAN_OBJECTS = $(patsubst %.c,$(SAN_OBJ_DIR)/%.o,$(SAN_SOURCES))
SAN_DEPS = $(SAN_OBJECTS:.o=.d)
SAN_CFLAGS = $(filter-out -O2,$(CFLAGS)) -O1 -fno-omit-frame-pointer -fsanitize=address,undefined
SAN_LDFLAGS = $(LDFLAGS) -fsanitize=address,undefined
SAN_LIB = $(SAN_DIR)/libdougle_test.so

# ---------- 分配器选择 ----------
ifeq ($(MALLOC),libc)
  CFLAGS += -DUSE_MALLOC_LIBC
else ifeq ($(MALLOC),jemalloc)
  CFLAGS += -DUSE_JEMALLOC -I../deps/jemalloc/include
  LIBS += ../deps/jemalloc/lib/libjemalloc.a
else
  $(error MALLOC 仅支持 libc 或 jemalloc，当前值: $(MALLOC))
endif

# 记录上次的 MALLOC 选择，不一致时自动清理（防止 .o 混用两种分配器）
MALLOC_STAMP = $(BUILD_DIR)/.malloc-choice
PREV_MALLOC := $(shell cat $(MALLOC_STAMP) 2>/dev/null)
ifneq ($(PREV_MALLOC),$(MALLOC))
  $(shell rm -rf $(OBJ_DIR) $(SAN_DIR) $(TARGET) $(TEST_LIB); mkdir -p $(BUILD_DIR); echo "$(MALLOC)" > $(MALLOC_STAMP))
endif

# ---------- 主目标 ----------
ifeq ($(strip $(SOURCES)),)
all:
	@echo "==> src/ 下还没有任何 .c 源文件。"
	@echo "==> 建议第一步：编写 memory/zmalloc.h + memory/zmalloc.c（libc 版），再执行 make。"
else ifeq ($(strip $(wildcard core/server.c)),)
all: $(TEST_LIB)
else
all: $(TARGET)
endif

$(TARGET): $(OBJECTS)
	@mkdir -p ../bin
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(OBJECTS) $(LIBS)
	@echo ""
	@echo "==> 构建完成: $(TARGET)  (MALLOC=$(MALLOC))"

$(TEST_LIB): $(TEST_OBJECTS)
	@mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) -shared $(LDFLAGS) -o $@ $(TEST_OBJECTS) $(LIBS)

$(OBJ_DIR)/%.o: %.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -c $< -o $@

-include $(DEPS)

# ---------- Sanitizer 隔离构建（ASan + UBSan，不污染常规 build/obj） ----------
build-sanitize: $(SAN_LIB)

$(SAN_LIB): $(SAN_OBJECTS)
	@mkdir -p $(SAN_DIR)
	$(CC) $(SAN_CFLAGS) -shared $(SAN_LDFLAGS) -o $@ $(SAN_OBJECTS) $(LIBS)

$(SAN_OBJ_DIR)/%.o: %.c
	@mkdir -p $(dir $@)
	$(CC) $(SAN_CFLAGS) -MMD -MP -c $< -o $@

-include $(SAN_DEPS)

# ---------- jemalloc 依赖（仅 MALLOC=jemalloc 时） ----------
# deps/jemalloc 是指向 jemalloc-5.2.1 的软链接；
# 源码包缺少现成 configure，首次构建前需执行 autogen.sh（依赖 autoconf）。
../deps/jemalloc/lib/libjemalloc.a:
	@if [ ! -f ../deps/jemalloc/configure ]; then \
		echo "==> 生成 jemalloc configure（autogen.sh，需要 autoconf）"; \
		cd ../deps/jemalloc && ./autogen.sh; \
	fi
	cd ../deps && $(MAKE) jemalloc

ifeq ($(MALLOC),jemalloc)
# jemalloc.h 等头文件在构建过程中生成，编译业务代码前必须先构建依赖
$(OBJECTS): | ../deps/jemalloc/lib/libjemalloc.a
$(SAN_OBJECTS): | ../deps/jemalloc/lib/libjemalloc.a
TIDY_DEPS = ../deps/jemalloc/lib/libjemalloc.a
else
TIDY_DEPS =
endif

# ---------- 质量门禁（格式化与静态检查，递归覆盖 tests/** 全子目录） ----------
TEST_C_SOURCES = $(shell find ../tests -type f -name '*.c' -not -path '*/.*' 2>/dev/null | sort)
TEST_C_HEADERS = $(shell find ../tests -type f -name '*.h' -not -path '*/.*' 2>/dev/null | sort)
TEST_C_FILES = $(TEST_C_SOURCES) $(TEST_C_HEADERS)
TEST_PY_FILES = $(shell find ../tests -type f -name '*.py' -not -path '*/.*' -not -path '*/__pycache__/*' 2>/dev/null | sort)

format-src:
ifneq ($(strip $(ALL_SRC_C)),)
	$(CLANG_FORMAT) -i $(ALL_SRC_C)
endif
ifneq ($(strip $(ALL_SRC_H)),)
	$(CLANG_FORMAT) --dry-run --Werror $(ALL_SRC_H)
endif

format-check-src:
ifneq ($(strip $(ALL_SRC_C) $(ALL_SRC_H)),)
	$(CLANG_FORMAT) --dry-run --Werror $(ALL_SRC_C) $(ALL_SRC_H)
endif

tidy-src: $(TIDY_DEPS)
ifneq ($(strip $(SOURCES) $(ALL_SRC_H)),)
	$(CLANG_TIDY) --quiet --warnings-as-errors='*' $(SOURCES) $(ALL_SRC_H) -- $(CFLAGS)
endif

check-src: all
	$(MAKE) format-src
	$(MAKE) tidy-src
	$(MAKE) format-check-src

format-test:
ifneq ($(strip $(TEST_C_FILES)),)
	$(CLANG_FORMAT) -i $(TEST_C_FILES)
endif
ifneq ($(strip $(TEST_PY_FILES)),)
	cd .. && python3 -m ruff check --select I --fix --quiet tests && python3 -m ruff format tests
endif

format-check-test:
ifneq ($(strip $(TEST_C_FILES)),)
	$(CLANG_FORMAT) --dry-run --Werror $(TEST_C_FILES)
endif
ifneq ($(strip $(TEST_PY_FILES)),)
	cd .. && python3 -m ruff format --check tests
endif

tidy-test: $(TIDY_DEPS)
ifneq ($(strip $(TEST_C_SOURCES) $(TEST_C_HEADERS)),)
	$(CLANG_TIDY) --quiet --warnings-as-errors='*' $(TEST_C_SOURCES) $(TEST_C_HEADERS) -- $(CFLAGS)
endif
ifneq ($(strip $(TEST_PY_FILES)),)
	cd .. && python3 -m ruff check tests
endif

check-test-raw:
	$(MAKE) format-test
	$(MAKE) tidy-test
	$(MAKE) format-check-test

check-test: check-test-raw

# ---------- 开发者手动全量测试入口（Agent 请使用解耦的 test-mod / gate-mod） ----------
SMOKE_SOURCES = $(wildcard ../tests/smoke/test_*.c)
SMOKE_BINS = $(patsubst ../tests/smoke/%.c,../bin/smoke_%,$(SMOKE_SOURCES))

test: $(TEST_LIB)
	@cd .. && python3 -m pytest -q --tb=line tests/unit

smoke: $(SMOKE_BINS)
ifeq ($(strip $(SMOKE_SOURCES)),)
	@echo "==> 还没有冒烟测试（约定路径：tests/smoke/test_*.c）。"
else
	@mkdir -p ../build/smoke
	@cd ../build/smoke && rm -f CTestTestfile.cmake && \
		for t in $(SMOKE_BINS); do \
			name=$$(basename $$t); \
			echo "add_test($$name $$PWD/../../bin/$$name)" >> CTestTestfile.cmake; \
		done && \
		ctest --output-on-failure
endif

../bin/smoke_%: ../tests/smoke/%.c $(TEST_OBJECTS)
	@mkdir -p ../bin
	$(CC) $(CFLAGS) -o $@ $< $(TEST_OBJECTS) $(LIBS)

# ---------- 清理 ----------
clean:
	rm -rf $(BUILD_DIR) $(TARGET) ../bin/smoke_* ../bin/test_*

distclean: clean
	cd ../deps && $(MAKE) distclean

.PHONY: all build-sanitize clean distclean test smoke \
        format-src format-check-src tidy-src check-src \
        format-test format-check-test tidy-test check-test check-test-raw
