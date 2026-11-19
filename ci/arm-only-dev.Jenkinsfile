// 临时单架构（arm64）日常构建入口。
//
// 背景：amd64 节点（ontoweb-amd64，git 2.54.0）无法完成 Gitee pack 接收，
// 共享流水线双架构并行整单失败，webui 自 2026-11-03 起没有产出新镜像。
// 本入口绕过 amd64，只产出 arm64 源码镜像（BUILD_PROFILE=dev），并推送统一 tag，
// 供 intellect-team dev 环境引用。
//
// 与共享流水线的差异：无 amd64 镜像；统一 tag 为单架构别名；不同步阿里云 mirrors。
// team 源码仍按 TEAM_SOURCE_SHA 固定（取 team main 当前 HEAD），保持 webui 镜像内嵌
// 的 team 代码可追溯。
//
// 恢复双架构：把 `intellect-webui-build-main` 的 Script Path 改回 `Jenkinsfile`，
// 并删除本文件与 ci/push-single-arch.sh。

def imageVersion
def commit
def teamSha

timeout(time: 360, unit: 'MINUTES') {
    node('arm64') {
        deleteDir()
        def revision = checkout(scm)
        commit = revision.GIT_COMMIT ?: env.GIT_COMMIT
        if (!(commit ==~ /[0-9a-fA-F]{40,64}/)) {
            error("未取得完整 Git 提交号：${commit}")
        }

        def publishDate = sh(returnStdout: true, label: '生成北京时间日期标签',
            script: 'TZ=Asia/Shanghai LC_ALL=C date +%Y%m%d').trim()
        def jobHash = sh(returnStdout: true, label: '生成任务标识',
            script: 'printf "%s" "$JOB_NAME" | sha256sum | cut -c1-12').trim()
        if (!(publishDate ==~ /[0-9]{8}/) || !(jobHash ==~ /[0-9a-f]{12}/)) {
            error('日期标签或任务标识无效。')
        }
        imageVersion = "${publishDate}-${env.BUILD_NUMBER}-${commit.take(8).toLowerCase()}-${jobHash}"

        withCredentials([usernamePassword(credentialsId: 'gitee-token',
                usernameVariable: 'GIT_USER', passwordVariable: 'GIT_TOKEN')]) {
            writeFile(file: '.git-askpass', text: '''#!/bin/sh
case "$1" in
  *sername*) printf '%s\\n' "$GIT_USER" ;;
  *) printf '%s\\n' "$GIT_TOKEN" ;;
esac
''')
            sh 'chmod 700 .git-askpass'
            teamSha = sh(returnStdout: true, label: '解析 team main HEAD', script: '''
                set -e
                GIT_ASKPASS="$PWD/.git-askpass" GIT_TERMINAL_PROMPT=0 \
                  git ls-remote https://gitee.com/wustbd/intellect-team.git refs/heads/main | cut -f1
            ''').trim()
            sh 'rm -f .git-askpass'
            if (!(teamSha ==~ /[0-9a-f]{40}/)) {
                error("未取得 team main 提交号：'${teamSha}'")
            }

            echo "单架构构建：arm64；webui 提交：${commit}；team 提交：${teamSha}；镜像版本：${imageVersion}"
            withEnv([
                'TARGET_ARCH=arm64',
                "IMAGE_VERSION=${imageVersion}",
                'REGISTRY=hub.wust.edu.cn',
                'IMAGE_REPOSITORY=intellect/intellect-webui',
                "IMAGE_REF=intellect/intellect-webui:${imageVersion}-arm64",
                'BUILD_PROFILE=dev',
                "TEAM_SOURCE_SHA=${teamSha}",
                'GIT_CONFIG_COUNT=1',
                'GIT_CONFIG_KEY_0=http.version',
                'GIT_CONFIG_VALUE_0=HTTP/1.1'
            ]) {
                withCredentials([usernamePassword(credentialsId: 'intellect-harbor-robot',
                        usernameVariable: 'HARBOR_USER', passwordVariable: 'HARBOR_PASSWORD')]) {
                    // 共享流水线在 build-and-push.sh 里先 login 再跑 build.sh；
                    // 本入口同样需要，否则拉取私有 runtime 基底会报 not found。
                    sh(label: '登录 Harbor', script: 'printf \'%s\' "$HARBOR_PASSWORD" | docker login "$REGISTRY" --username "$HARBOR_USER" --password-stdin')
                    sh(label: '构建 webui 源码镜像（arm64）', script: 'bash ci/build.sh')
                    sh(label: '推送 arm64 镜像与统一标签', script: 'bash ci/push-single-arch.sh')
                    sh(label: '登出 Harbor', script: 'docker logout "$REGISTRY" >/dev/null 2>&1 || true')
                }
            }
        }

        sh 'mkdir -p .multi-arch-ci'
        writeFile(file: '.multi-arch-ci/source-locks.json', text: """{
  "primary": {"repoUrl": "https://gitee.com/wustbd/intellect-webui.git", "branch": "main", "revision": "${commit}"},
  "team": {"revision": "${teamSha}"},
  "imageVersion": "${imageVersion}",
  "arches": ["arm64"],
  "mode": "single-arch-temporary"
}
""", encoding: 'UTF-8')
        archiveArtifacts(artifacts: '.multi-arch-ci/source-locks.json', fingerprint: true)
    }
}
