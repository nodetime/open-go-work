#!/bin/sh
# open-workd 远端引导脚本:只干一件事 —— 在远端弄到一个 Node 24,并把节点运行包解压好。
# 之后的安装逻辑(环境检查、注册、常驻托管)全部在运行包自带的 `open-workd install` 里,与平台无关。
#
# 用法:控制面经 `sh -s -- <子命令> ...` 把本脚本放进标准输入,不依赖远端已有任何文件。
#   check <platform>              自检系统、架构、glibc;不支持退出码 4
#   prepare <目录名> <sha256>     找 Node 24(缺才下载)+ 校验并解压 $OGW_HOME/incoming/bundle.tar.gz;
#                                 平台不支持 4,弄不到 Node 6,运行包校验或解压失败 1
#
# 输出行协议:OGW-STEP / OGW-NODE / OGW-BUNDLE,其余是给人看的普通日志。
# 环境变量:OGW_HOME(缺省 $HOME/.open-workd)、OGW_NODE_MAJOR(缺省 24)、
#           OGW_NODE_DIST_BASE(缺省 https://nodejs.org/dist)、
#           OGW_NODE_MIRROR_BASE(缺省 https://npmmirror.com/mirrors/node)
#
# 全部逻辑(含辅助函数)包在 main() 里,最后一行才调用:传输被截断时一定是语法错误而不是执行半截。
# 只用 POSIX sh 语法;不写 shell 配置、不用 sudo、不动机器上已有的 Node。

main() {
  MIN_GLIBC=2.28
  PROBE_TIMEOUT=${OGW_PROBE_TIMEOUT:-10}
  SENTINEL='__OGW__'

  log() { printf '%s\n' "$*"; }
  step() { printf 'OGW-STEP %s %s\n' "$1" "$2"; }

  # 带超时运行:没有 timeout 命令就直接跑(探测可能卡住的只有登录 shell,风险可接受)。
  # 优先用 -k:交互式 bash 默认忽略 SIGTERM,只发 TERM 杀不掉它,2 秒后必须补一个 KILL。
  run_with_timeout() {
    if ! command -v timeout >/dev/null 2>&1; then
      shift
      "$@"
    elif timeout -k 1 1 sh -c : >/dev/null 2>&1; then # 探测 -k 是否可用(sh 一定存在,true 未必是外部命令)
      timeout -k 2 "$@"
    else
      timeout "$@"
    fi
  }

  # dotted 版本比较:$1 >= $2
  ver_ge() {
    awk -v a="$1" -v b="$2" 'BEGIN {
      na = split(a, x, "."); nb = split(b, y, "."); n = (na > nb) ? na : nb
      for (i = 1; i <= n; i++) { xi = x[i] + 0; yi = y[i] + 0; if (xi > yi) exit 0; if (xi < yi) exit 1 }
      exit 0 }'
  }

  sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
      sha256sum "$1" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
      shasum -a 256 "$1" | awk '{print $1}'
    fi
  }

  # 平台 -> 与运行包清单里 platform 同口径的名字(linux-x64 / linux-arm64);不认识的输出空
  platform_name() {
    case "$(uname -m 2>/dev/null)" in
      x86_64 | amd64) arch_name=x64 ;;
      aarch64 | arm64) arch_name=arm64 ;;
      *) arch_name= ;;
    esac
    [ "$(uname -s 2>/dev/null)" = Linux ] && [ -n "$arch_name" ] && printf 'linux-%s' "$arch_name"
  }

  glibc_version() {
    out=$(getconf GNU_LIBC_VERSION 2>/dev/null </dev/null)
    case "$out" in
      glibc\ *) printf '%s' "${out#glibc }"; return 0 ;;
    esac
    out=$(ldd --version 2>&1 </dev/null | head -n 1)
    case "$out" in
      *musl*) return 0 ;;
    esac
    printf '%s' "$out" | grep -o '[0-9][0-9]*\.[0-9][0-9]*$' || true
  }

  # --- check ---------------------------------------------------------------

  cmd_check() {
    expected_platform=$1
    step preflight "检查系统、架构与 glibc"
    glibc=$(glibc_version)
    actual_platform=$(platform_name)
    # 无论通过与否都打诊断信息:不支持时用户靠它判断是机器问题还是运行包问题
    log "系统: $(uname -s 2>/dev/null) $(uname -m 2>/dev/null) glibc=${glibc:-无}(要求 >= $MIN_GLIBC,运行包平台 $expected_platform)"
    if [ -z "$actual_platform" ]; then
      log "不支持:只支持 Linux x64 / arm64"
      return 4
    fi
    if [ "$actual_platform" != "$expected_platform" ]; then
      log "不支持:远端是 $actual_platform,运行包是 $expected_platform"
      return 4
    fi
    if [ -z "$glibc" ] || ! ver_ge "$glibc" "$MIN_GLIBC"; then
      log "不支持:需要 glibc >= $MIN_GLIBC(musl/Alpine 不支持)"
      return 4
    fi
    return 0
  }

  # --- Node 探测 ------------------------------------------------------------

  # 候选路径必须真的能跑,且主版本 >= OGW_NODE_MAJOR;命中就记下来
  try_node() {
    candidate=$1
    case "$candidate" in /*) ;; *) return 1 ;; esac
    [ -x "$candidate" ] || return 1
    found_version=$(run_with_timeout "$PROBE_TIMEOUT" "$candidate" -p process.versions.node </dev/null 2>/dev/null) || return 1
    case "$found_version" in '' | *[!0-9.]*) return 1 ;; esac
    [ "${found_version%%.*}" -ge "$NODE_MAJOR" ] 2>/dev/null || return 1
    # 用 node 自己报的 execPath 作最终路径:fnm 的登录 shell 里 node 是按 shell 生成的临时链接
    # (重启后就没了),volta 是随默认版本变的 shim;写进 systemd unit 的必须是真实文件
    resolved=$(run_with_timeout "$PROBE_TIMEOUT" "$candidate" -p process.execPath </dev/null 2>/dev/null)
    case "$resolved" in /*) [ -x "$resolved" ] && candidate=$resolved ;; esac
    NODE_PATH_FOUND=$candidate
    NODE_VERSION_FOUND=$found_version
    NODE_SOURCE_FOUND=$2
    return 0
  }

  # 在用户的交互式登录 shell 里问一条命令:nvm/fnm/volta 都是 rc 文件加载的,当前 PATH 里看不到。
  # rc 文件可能往标准输出打印别的东西,所以只取哨兵之间的内容。
  login_shell_value() {
    shell_bin=${SHELL:-/bin/sh}
    [ -x "$shell_bin" ] || shell_bin=/bin/sh
    probe="printf '${SENTINEL}%s${SENTINEL}\\n' \"\$($1)\""
    # 输出写到临时文件而不是管道:被杀的 shell 若留下孙进程(rc 里的后台任务),
    # 孙进程会一直握着管道的写端,$(...) 就会等到它们退出为止
    probe_out=$(mktemp 2>/dev/null) || return 0
    run_with_timeout "$PROBE_TIMEOUT" "$shell_bin" -ilc "$probe" </dev/null >"$probe_out" 2>/dev/null || true
    raw=$(cat "$probe_out" 2>/dev/null)
    rm -f "$probe_out"
    printf '%s\n' "$raw" | sed -n "s/.*${SENTINEL}\\(.*\\)${SENTINEL}.*/\\1/p" | tail -n 1
  }

  fetch() { # $1 url  $2 目标文件
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL --connect-timeout 10 --max-time 600 -o "$2" "$1" </dev/null
    elif command -v wget >/dev/null 2>&1; then
      wget -q -T 10 -O "$2" "$1" </dev/null
    else
      return 127
    fi
  }

  download_from() { # $1 源地址前缀  $2 平台名
    dl_base=$1
    dl_work="$OGW_HOME/incoming"
    mkdir -p "$dl_work" || return 1
    if command -v xz >/dev/null 2>&1; then dl_ext=tar.xz; else dl_ext=tar.gz; fi
    fetch "$dl_base/latest-v$NODE_MAJOR.x/SHASUMS256.txt" "$dl_work/SHASUMS256.txt" || { log "无法访问 $dl_base"; return 1; }
    dl_entry=$(grep "  node-v[0-9.]*-$2\\.$dl_ext\$" "$dl_work/SHASUMS256.txt" | head -n 1)
    [ -n "$dl_entry" ] || { log "$dl_base 上没有 $2 的 Node $NODE_MAJOR 安装包"; return 1; }
    dl_want_sha=${dl_entry%% *}
    dl_file_name=${dl_entry##* }
    fetch "$dl_base/latest-v$NODE_MAJOR.x/$dl_file_name" "$dl_work/$dl_file_name" || { log "下载 $dl_file_name 失败"; return 1; }
    dl_got_sha=$(sha256_of "$dl_work/$dl_file_name")
    if [ "$dl_got_sha" != "$dl_want_sha" ]; then
      log "$dl_file_name 校验和不一致(期望 $dl_want_sha,实际 ${dl_got_sha:-无})"
      rm -f "$dl_work/$dl_file_name"
      return 1
    fi
    rm -rf "$OGW_HOME/node.tmp"
    mkdir -p "$OGW_HOME/node.tmp" || return 1
    tar -xf "$dl_work/$dl_file_name" -C "$OGW_HOME/node.tmp" --strip-components=1 || { rm -rf "$OGW_HOME/node.tmp"; return 1; }
    rm -rf "$OGW_HOME/node"
    mv "$OGW_HOME/node.tmp" "$OGW_HOME/node" || return 1
    rm -f "$dl_work/$dl_file_name" "$dl_work/SHASUMS256.txt"
    return 0
  }

  download_node() {
    platform=$(platform_name)
    [ -n "$platform" ] || return 4
    for source_base in "${OGW_NODE_DIST_BASE:-https://nodejs.org/dist}" "${OGW_NODE_MIRROR_BASE:-https://npmmirror.com/mirrors/node}"; do
      log "下载 Node $NODE_MAJOR(来源 $source_base)"
      download_from "$source_base" "$platform" && try_node "$OGW_HOME/node/bin/node" download && return 0
    done
    return 6
  }

  # 按「便宜且不打扰用户」的顺序找:当前 PATH -> 登录 shell -> 版本管理器自己的命令 -> 上次下载的 -> 下载
  find_node() {
    try_node "$(command -v node 2>/dev/null)" path && return 0
    try_node "$(login_shell_value 'command -v node')" login-shell && return 0
    try_node "$(login_shell_value "nvm which $NODE_MAJOR 2>/dev/null")" nvm && return 0
    try_node "$(login_shell_value "fnm exec --using=$NODE_MAJOR node -p process.execPath 2>/dev/null")" fnm && return 0
    try_node "$(login_shell_value "volta run --node $NODE_MAJOR node -p process.execPath 2>/dev/null")" volta && return 0
    try_node "$OGW_HOME/node/bin/node" download && return 0
    download_node
  }

  # --- prepare --------------------------------------------------------------

  unpack_bundle() { # $1 目录名  $2 期望 sha256
    bundle="$OGW_HOME/incoming/bundle.tar.gz"
    [ -f "$bundle" ] || { log "找不到已上传的运行包: $bundle"; return 1; }
    actual_sha=$(sha256_of "$bundle")
    if [ "$actual_sha" != "$2" ]; then
      log "运行包校验和不一致(期望 $2,实际 ${actual_sha:-无})"
      return 1
    fi
    target="$OGW_HOME/versions/$1"
    # 目录名是 <版本>-<提交>,工作区有未提交改动时同名目录内容会变:标记里存 sha256,对得上才复用
    if [ -f "$target/.complete" ] && [ "$(cat "$target/.complete")" = "$2" ]; then
      log "运行包已解压,复用 $target"
    else
      rm -rf "$target.tmp"
      mkdir -p "$target.tmp" || return 1
      tar -xzf "$bundle" -C "$target.tmp" --strip-components=1 || { rm -rf "$target.tmp"; return 1; }
      printf '%s\n' "$2" >"$target.tmp/.complete"
      rm -rf "$target"
      mv "$target.tmp" "$target" || return 1
    fi
    printf 'OGW-BUNDLE dir=%s\n' "$target"
  }

  cmd_prepare() {
    dir_name=$1
    want_sha=$2
    case "$dir_name" in '' | *[!A-Za-z0-9._-]*) log "目录名不合法: $dir_name"; return 2 ;; esac
    case "$want_sha" in '' | *[!0-9a-f]*) log "sha256 不合法: $want_sha"; return 2 ;; esac
    mkdir -p "$OGW_HOME" && chmod 700 "$OGW_HOME" || return 1
    step node "查找 Node $NODE_MAJOR 以上"
    find_node
    found=$?
    if [ "$found" -ne 0 ]; then
      log "弄不到 Node $NODE_MAJOR:请在远端手动安装 Node $NODE_MAJOR 以上,或检查它到 nodejs.org 的网络"
      return "$found"
    fi
    log "使用 Node v$NODE_VERSION_FOUND(来源:$NODE_SOURCE_FOUND)"
    printf 'OGW-NODE path=%s version=%s source=%s\n' "$NODE_PATH_FOUND" "$NODE_VERSION_FOUND" "$NODE_SOURCE_FOUND"
    step bundle "校验并解压运行包"
    unpack_bundle "$dir_name" "$want_sha"
  }

  # --- 入口 -----------------------------------------------------------------

  OGW_HOME=${OGW_HOME:-$HOME/.open-workd}
  NODE_MAJOR=${OGW_NODE_MAJOR:-24}
  subcommand=${1:-}
  [ $# -gt 0 ] && shift
  case "$subcommand" in
    check) cmd_check "$@" ;;
    prepare) cmd_prepare "$@" ;;
    *)
      log "用法: sh -s -- check <platform> | prepare <目录名> <sha256>"
      return 2
      ;;
  esac
}

main "$@"
