// 公共流水线代码由 Jenkins 的 Managed files（ID: multi-arch-ci）集中管理。
// 加载后释放准备节点，再调用已固定的代码快照；业务凭据仍使用当前项目的作用域。
def ci
stage('读取 Jenkins 公共流水线') {
    node('ci-metadata || arm64') {
        configFileProvider([configFile(fileId: 'multi-arch-ci',
                targetLocation: '.multi-arch-ci/public-pipeline.groovy', replaceTokens: false)]) {
            ci = load '.multi-arch-ci/public-pipeline.groovy'
            archiveArtifacts(artifacts: '.multi-arch-ci/public-pipeline.groovy', fingerprint: true)
        }
    }
}

// 源码仓库、main 分支和 Git 凭据由 Jenkins 的“Pipeline script from SCM”配置。
// 公共库从本次 SCM 检出继承提交和凭据，自动在 ARM64、AMD64 原生 Agent 上构建。


ci.call(
    // 项目只描述非敏感的发布目标；实际账号、口令和 Token 保存在 Jenkins Credentials。
    registry: 'hub.wust.edu.cn',
    imageRepository: 'intellect/intellect-webui',
    registryCredentialsId: 'intellect-harbor-robot',
    buildScript: 'ci/build.sh',
    timeoutMinutes: 720,
    // Team 依赖先统一解析为一个提交，两种架构都使用该提交，避免 main 更新造成差异。
    additionalRepositories: [[
        name: 'team',
        repoUrl: 'https://gitee.com/wustbd/intellect-team.git',
        branch: 'main',
        revisionVariable: 'TEAM_SOURCE_SHA'
    ]],
    // 同一份原生构建产物同时发布到 Harbor 和阿里云，公共库分别合并双架构标签。
    mirrors: [[
        registry: 'crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com',
        registryCredentialsId: 'intellect-aliyun-registry',
        repositoryMap: [
            'intellect/intellect-webui': 'ontoweb/intellect-webui'
        ]
    ]]
)
