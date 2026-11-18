// 两个任务入口（Jenkinsfile / Jenkinsfile.release）共享的公共调用参数。
// 只放 ci.call 支持的键；模式差异（BUILD_PROFILE/RELEASE_TAG）由入口用 withEnv 注入。
return [
    registry                : 'hub.wust.edu.cn',
    imageRepository         : 'intellect/intellect-webui',
    registryCredentialsId   : 'intellect-harbor-robot',
    buildScript             : 'ci/build.sh',
    timeoutMinutes          : 720,
    // Team 依赖先统一解析为一个提交，两种架构都使用该提交，避免 main 更新造成差异。
    additionalRepositories  : [[
        name             : 'team',
        repoUrl          : 'https://gitee.com/wustbd/intellect-team.git',
        branch           : 'main',
        revisionVariable : 'TEAM_SOURCE_SHA'
    ]],
    // 同一份原生构建产物同时发布到 Harbor 和阿里云，公共库分别合并双架构标签。
    mirrors                 : [[
        registry             : 'crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com',
        registryCredentialsId: 'intellect-aliyun-registry',
        repositoryMap        : ['intellect/intellect-webui': 'ontoweb/intellect-webui']
    ]]
]
