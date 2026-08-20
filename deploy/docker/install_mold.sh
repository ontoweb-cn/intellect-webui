#!/usr/bin/env bash
# ============================================================================
# install_mold.sh — 安装 mold 并行链接器 + Nuitka onefile `-b binary` 兼容 wrapper
# ============================================================================
# 供多个镜像复用（Dockerfile.nuitka-builder 与 Dockerfile.ci-build-arm64）：
#   - mold 是并行链接器，能把 GNU bfd ld 的单线程最终 LTO 链接提速 10x+。
#   - Nuitka onefile 最终链接用 `ld ... -b binary ./__constants.bin -b <fmt>` 嵌入
#     编译常量 blob；mold 不支持 `-b binary`，因此用一个 C wrapper 拦截，
#     用 objcopy 把 blob 转成 .o（产生 Nuitka 期望的 `_binary_..._start/end/size`
#     符号），去掉 `-b binary <file> [-b <fmt>]`，再交给真正的 mold ld。
#   - 架构自适应：x86_64 用 mold-x86_64 + elf64-x86-64；aarch64 用
#     mold-aarch64 + elf64-littleaarch64。
#
# 用法（在 Dockerfile 内）：
#   COPY deploy/docker/install_mold.sh /usr/local/bin/install_mold.sh
#   RUN /usr/local/bin/install_mold.sh
# ============================================================================
set -euo pipefail

# 安装前缀：容器默认 /usr/local；host 模式可设 MOLD_PREFIX 装到用户可写目录
# （如 $HOME/.intellect-tools），使 mold 构建在无 root 的服务器上也可移植。
PREFIX="${MOLD_PREFIX:-/usr/local}"
mkdir -p "${PREFIX}"

MOLD_VERSION="${MOLD_VERSION:-2.4.1}"
GH_PROXY="${GH_PROXY:-https://gh-proxy.com}"

case "$(uname -m)" in
    x86_64|amd64)
        MOLD_ARCH="x86_64"
        OBJCOPY_FMT="elf64-x86-64"
        ;;
    aarch64|arm64)
        MOLD_ARCH="aarch64"
        OBJCOPY_FMT="elf64-littleaarch64"
        ;;
    *)
        echo "ERROR: unsupported arch $(uname -m) for mold" >&2
        exit 1
        ;;
esac

echo "== Installing mold ${MOLD_VERSION} (${MOLD_ARCH}, objcopy fmt=${OBJCOPY_FMT}) ..."

# ---- 下载 mold 官方 release 二进制（经国内 GitHub 代理）----
MOLD_TGZ="mold-${MOLD_VERSION}-${MOLD_ARCH}-linux.tar.gz"
MOLD_URL="${GH_PROXY}/https://github.com/rui314/mold/releases/download/v${MOLD_VERSION}/${MOLD_TGZ}"
# gh-proxy 偶发 HTTP/2 INTERNAL_ERROR，强制 HTTP/1.1 并重试以提升稳定性
curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /tmp/mold.tar.gz "$MOLD_URL"
tar xzf /tmp/mold.tar.gz -C "${PREFIX}" --strip-components=1 \
    "mold-${MOLD_VERSION}-${MOLD_ARCH}-linux/bin/mold" \
    "mold-${MOLD_VERSION}-${MOLD_ARCH}-linux/libexec/mold"
ln -sf "${PREFIX}/bin/mold" "${PREFIX}/bin/ld.mold"
rm -f /tmp/mold.tar.gz
"${PREFIX}/bin/mold" --version

# ---- 保留真实 mold ld，用于 wrapper 转发 ----
mv "${PREFIX}/libexec/mold/ld" "${PREFIX}/libexec/mold/ld.real"

# ---- 编译 mold wrapper（把 OBJCOPY_FMT 编译进 C 程序）----
cat > /tmp/mold_ld_wrapper.c << 'CEOF'
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include <ctype.h>

#define REAL_LD "__REAL_LD_PATH__"
#define OBJCOPY_FMT "__OBJCOPY_FMT__"

/* ---- growable string list ---- */
typedef struct {
    char **v;
    size_t n, cap;
} StrList;

static void sl_push(StrList *l, const char *s) {
    if (l->n >= l->cap) {
        l->cap = l->cap ? l->cap * 2 : 64;
        l->v = realloc(l->v, l->cap * sizeof(char *));
        if (!l->v) { fprintf(stderr, "mold-wrapper: realloc failed\n"); exit(1); }
    }
    l->v[l->n++] = strdup(s);
}

static void sl_free(StrList *l) {
    for (size_t i = 0; i < l->n; i++) free(l->v[i]);
    free(l->v);
    l->v = NULL; l->n = l->cap = 0;
}

/* ---- read a whole file into a NUL-terminated buffer ---- */
static char *read_file(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *buf = malloc((size_t)sz + 1);
    if (!buf) { fclose(f); return NULL; }
    size_t rd = fread(buf, 1, (size_t)sz, f);
    fclose(f);
    buf[rd] = '\0';
    return buf;
}

/* Split response-file content into whitespace-separated tokens. */
static void split_tokens(const char *s, StrList *out) {
    const char *p = s;
    while (*p) {
        while (*p && isspace((unsigned char)*p)) p++;
        if (!*p) break;
        const char *start = p;
        while (*p && !isspace((unsigned char)*p)) p++;
        char *tok = strndup(start, (size_t)(p - start));
        sl_push(out, tok);
        free(tok);
    }
}

/* Recursively expand argv/response files into a flat token list. */
static void expand(int argc, char **argv, StrList *out, int depth) {
    if (depth > 16) { fprintf(stderr, "mold-wrapper: response file nesting too deep\n"); exit(1); }
    for (int i = 0; i < argc; i++) {
        if (argv[i][0] == '@') {
            char *content = read_file(argv[i] + 1);
            if (!content) {
                fprintf(stderr, "mold-wrapper: cannot read response file %s\n", argv[i] + 1);
                exit(1);
            }
            StrList toks = {0};
            split_tokens(content, &toks);
            free(content);
            expand((int)toks.n, toks.v, out, depth + 1);
            sl_free(&toks);
        } else {
            sl_push(out, argv[i]);
        }
    }
}

static int run_objcopy(const char *infile, const char *outfile) {
    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return -1; }
    if (pid == 0) {
        execlp("objcopy", "objcopy", "-I", "binary", "-O", OBJCOPY_FMT,
               infile, outfile, (char *)NULL);
        perror("exec objcopy");
        _exit(127);
    }
    int status;
    if (waitpid(pid, &status, 0) < 0) { perror("waitpid"); return -1; }
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

int main(int argc, char **argv) {
    /* Expand everything (including @response files) into a flat token stream. */
    StrList all = {0};
    expand(argc - 1, argv + 1, &all, 0);

    /* Replace `-b binary <file> [-b <outfmt>]` with the objcopy-generated .o. */
    StrList out = {0};
    for (size_t i = 0; i < all.n; i++) {
        const char *a = all.v[i];
        if (strcmp(a, "-b") == 0 && (i + 1) < all.n && strcmp(all.v[i+1], "binary") == 0) {
            const char *file = (i + 2) < all.n ? all.v[i+2] : NULL;
            if (!file) { fprintf(stderr, "mold-wrapper: -b binary with no file\n"); return 1; }
            char o[4096];
            snprintf(o, sizeof(o), "%s.intellect-objcopy.o", file);
            int rc = run_objcopy(file, o);
            if (rc != 0) { fprintf(stderr, "mold-wrapper: objcopy failed for %s\n", file); return 1; }
            sl_push(&out, o);
            /* Consume `-b binary <file>` (3 tokens); optionally also the
               following `-b <out-format>` reset (2 more tokens).  Set i so the
               for-loop's own i++ lands on the first unprocessed token. */
            size_t skip = 3;
            if ((i + 3) < all.n && strcmp(all.v[i+3], "-b") == 0
                && (i + 4) < all.n && strcmp(all.v[i+4], OBJCOPY_FMT) == 0) {
                skip = 5;
            }
            i += skip - 1;
            continue;
        }
        sl_push(&out, a);
    }
    sl_free(&all);

    /* Re-serialize into a fresh response file and exec real mold with @file. */
    char rf[4096];
    snprintf(rf, sizeof(rf), "%s/intellect-mold-args-%ld.rsp", "/tmp", (long)getpid());
    FILE *f = fopen(rf, "w");
    if (!f) { perror("mold-wrapper: fopen rsp"); return 1; }
    for (size_t i = 0; i < out.n; i++) {
        fprintf(f, "%s\n", out.v[i]);
    }
    fclose(f);

    /* IMPORTANT: pass `@<rsp>` so mold treats it as a response file. */
    char arg1[4100];
    snprintf(arg1, sizeof(arg1), "@%s", rf);
    char *newargv[4];
    newargv[0] = (char *)REAL_LD;
    newargv[1] = arg1;
    newargv[2] = NULL;
    execv(REAL_LD, newargv);
    perror("mold-wrapper: exec real mold");
    return 127;
}
CEOF

sed -i "s|__OBJCOPY_FMT__|${OBJCOPY_FMT}|g" /tmp/mold_ld_wrapper.c
sed -i "s|__REAL_LD_PATH__|${PREFIX}/libexec/mold/ld.real|g" /tmp/mold_ld_wrapper.c
gcc -O2 -o "${PREFIX}/libexec/mold/ld" /tmp/mold_ld_wrapper.c
chmod +x "${PREFIX}/libexec/mold/ld"
rm -f /tmp/mold_ld_wrapper.c
"${PREFIX}/libexec/mold/ld" --version | head -1
echo "== mold + wrapper installed (${MOLD_ARCH}) =="
