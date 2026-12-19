# v0.8.21 发布注记（2026-12-19）

随 intellect-team v0.8.21（026e4ff0，发版流水线验证版）同号发版。

- webui 代码与 v0.8.20（`18f7fe0`，Passkey 注册/登录）完全一致：本版本无代码变更，
  仅建立与 team 同号的发布锚点（发布手册 §1 ②b）。
- v0.8.20 与 v0.8.21 曾同指一个提交，导致 `git describe --tags --exact-match`
  按字典序解析出 v0.8.20（webui-release #24 复现）——本提交让 v0.8.21 拥有唯一
  锚点；同号多标签属发布反模式，见 team 仓 release-pipeline-closeout 轮报告。
