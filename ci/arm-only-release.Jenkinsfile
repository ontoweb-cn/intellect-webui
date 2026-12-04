// 临时单架构（arm64）发版入口。
//
// 背景：双架构共享流水线里 `ontoweb-amd64` agent 无法把工作区挂进编译容器
// （docker run -v 报 bind source path does not exist: /home/jenkins/agent-local/...），
// amd64 分支失败会拖垮整单，统一 tag 也就推不出去（2026-12-04 v0.7.5 发版即此）。
// 本入口只产出 arm64 release 镜像，并推送统一 tag 供 ai.wust.edu.cn（arm64 节点）使用。
//
// 与共享流水线 release 的差异：只产 arm64；统一 tag 为单架构别名；不同步阿里云 mirrors。
// team 源码仍按发布时 team main HEAD 固定，保持 webui 镜像内嵌的 team 代码可追溯。
//
// 恢复双架构：把 `intellect-webui-release` 的 Script Path 改回 `Jenkinsfile.release`，
// 并删除本文件。

def releaseTag
def imageVersion
def commit
def teamSha

timeout(time: 720, unit: 'MINUTES') {
    node('arm64') {
        deleteDir()
        def revision = checkout(scm)
        commit = revision.GIT_COMMIT ?: env.GIT_COMMIT
        if (!(commit ==~ /[0-9a-fA-F]{40,64}/)) {
            error("未取得完整 Git 提交号：${commit}")
        }

        releaseTag = sh(returnStdout: true, label: '解析发版 tag', script: '''
            set -e
            git describe --tags --exact-match HEAD 2>/dev/null \
              || git tag --points-at HEAD | grep -E '^v[0-9]+\\.[0-9]+\\.[0-9]+$' | head -1
        ''').trim()
        if (!(releaseTag ==~ /v[0-9]+\.[0-9]+\.[0-9]+/)) {
            error("release 构建需要检出 tag vX.Y.Z，当前提交无匹配 tag：'${releaseTag}'")
        }
        imageVersion = releaseTag.substring(1)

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

            echo "单架构发版：arm64；webui 提交：${commit}；tag：${releaseTag}；team 提交：${teamSha}；镜像版本：${imageVersion}"
            withEnv([
                'TARGET_ARCH=arm64',
                "IMAGE_VERSION=${imageVersion}",
                'REGISTRY=hub.wust.edu.cn',
                'IMAGE_REPOSITORY=intellect/intellect-webui',
                "IMAGE_REF=intellect/intellect-webui:${imageVersion}-arm64",
                'BUILD_PROFILE=release',
                "RELEASE_TAG=${releaseTag}",
                "TEAM_SOURCE_SHA=${teamSha}",
                'GIT_CONFIG_COUNT=1',
                'GIT_CONFIG_KEY_0=http.version',
                'GIT_CONFIG_VALUE_0=HTTP/1.1'
            ]) {
                withCredentials([usernamePassword(credentialsId: 'intellect-harbor-robot',
                        usernameVariable: 'HARBOR_USER', passwordVariable: 'HARBOR_PASSWORD')]) {
                    sh(label: '登录 Harbor', script: 'printf \'%s\' "$HARBOR_PASSWORD" | docker login "$REGISTRY" --username "$HARBOR_USER" --password-stdin')
                    sh(label: '构建 webui release 镜像（arm64）', script: 'bash ci/build.sh')
                    sh(label: '推送 arm64 镜像与统一标签', script: 'bash ci/push-single-arch.sh')
                    sh(label: '登出 Harbor', script: 'docker logout "$REGISTRY" >/dev/null 2>&1 || true')
                }
            }
        }

        sh 'mkdir -p .multi-arch-ci'
        writeFile(file: '.multi-arch-ci/source-locks.json', text: """{
  "primary": {"repoUrl": "https://gitee.com/wustbd/intellect-webui.git", "branch": "refs/tags/${releaseTag}", "revision": "${commit}"},
  "team": {"revision": "${teamSha}"},
  "imageVersion": "${imageVersion}",
  "arches": ["arm64"],
  "mode": "single-arch-temporary"
}
""", encoding: 'UTF-8')
        archiveArtifacts(artifacts: '.multi-arch-ci/source-locks.json', fingerprint: true)
    }
}
