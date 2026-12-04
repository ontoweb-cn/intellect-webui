// 公共流水线代码由 Jenkins 的 Managed files（ID: multi-arch-ci）集中管理。
// 加载后释放准备节点，再调用已固定的代码快照；业务凭据仍使用当前项目的作用域。
def ci
def common
stage('读取 Jenkins 公共流水线') {
    node('ci-metadata || arm64') {
        configFileProvider([configFile(fileId: 'multi-arch-ci',
                targetLocation: '.multi-arch-ci/public-pipeline.groovy', replaceTokens: false)]) {
            ci = load '.multi-arch-ci/public-pipeline.groovy'
            archiveArtifacts(artifacts: '.multi-arch-ci/public-pipeline.groovy', fingerprint: true)
        }
        // 两个入口共享的 ci.call 参数（避免 Jenkinsfile 与 release 入口漂移）。
        common = load 'deploy/jenkins/common-call.groovy'
    }
}

// 日常 main 与 tag 发版都产出源码镜像（2026-12-04 起不做原生编译）；
// release 任务（Jenkinsfile.release）只是多注入 BUILD_PROFILE=release 并校验 tag 指向。
// GIT_CONFIG_*：与 team 入口一致，克隆大仓/并行克隆时强制 HTTP/1.1，规避 Gitee
// 或代理的 HTTP/2 连接中断（fetch-pack: unexpected disconnect）。
withEnv([
    'BUILD_PROFILE=dev',
    'GIT_CONFIG_COUNT=1',
    'GIT_CONFIG_KEY_0=http.version',
    'GIT_CONFIG_VALUE_0=HTTP/1.1'
]) {
    ci.call(common)
}
