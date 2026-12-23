# Dougle-Redis 开发镜像
# Ubuntu 24.04 + Redis 5.0 源码编译所需的全部依赖。
# 第三方库（jemalloc/lua/hiredis/linenoise/geohash-int）直接复用项目 deps/，
# 由 make 在容器内按需构建，因此镜像里只需工具链。
#
#   docker build -f docker/Dockerfile -t dougle-redis-dev .
#   docker run --rm -it -v "$PWD":/workspace -w /workspace dougle-redis-dev

FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        autoconf \
        pkg-config \
        libssl-dev \
        tcl tcl-dev \
        gdb \
        valgrind \
        git \
        curl wget \
        python3 \
        ca-certificates \
        sudo \
        vim less \
    && rm -rf /var/lib/apt/lists/*

# 与 WSL 用户一致的非 root 用户（UID 1000），便于挂载目录权限对齐
# 基础镜像自带 ubuntu 用户占用 UID 1000，先移除再创建 dougle
RUN (userdel -r ubuntu || true) \
    && useradd -m -u 1000 -s /bin/bash dougle \
    && echo 'dougle ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/dougle

USER dougle
WORKDIR /workspace

CMD ["/bin/bash"]