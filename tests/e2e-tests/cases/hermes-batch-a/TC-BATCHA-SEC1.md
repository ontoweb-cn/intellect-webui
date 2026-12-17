# TC-BATCHA-SEC1：SEC-1 归档条目/路径/类型/配额限制

- 截图/日志目录：`tests/e2e-tests/results/hermes-batch-a/`
- 测试文件：`tests/test_hermes_batch_a_sec1_archive_limits.py`
- 夹具：`tests/e2e-tests/fixtures/hermes-batch-a/make_archives.py`（生成同类恶意/正常归档；R2 直传场景可直接喂入 multipart，不经系统对话框）
- 隔离声明（R3/R5）：每个用例独立 `tmp_path` 作 workspace；失败后断言无 `pkg` 目录残留
- 原生弹窗约定：无
- R6 现状口径：直接调用真实 `extract_archive`（与 HTTP 入口同一函数）；HTTP 层用既有 `test_pr2520_extract_attachment_dir.py` 回归

| 用例 | 目的 | 步骤（操作） | 预期结果 | 优先级 | 手册 |
|---|---|---|---|---|---|
| TC-BATCHA-301 | 默认条目上限常量 | 导入 `api.upload` | `_MAX_ARCHIVE_MEMBERS == 10000` | P0 | §3.1 |
| TC-BATCHA-302 | zip 条目超限拒绝+清理 | 设 `INTELLECT_WEBUI_MAX_ARCHIVE_MEMBERS=10`，解压 11 条目 zip | `ValueError`（成员/条目提示）；无残留目录 | P0 | §3.2 |
| TC-BATCHA-303 | tar 条目超限拒绝+清理 | 同上，tar 11 个目录条目 | `ValueError`；无残留目录 | P0 | §3.2 |
| TC-BATCHA-304 | 重复条目拒绝 | 解压含两个同名 `same.txt` 的 zip | `ValueError`（duplicate/重复）；无残留 | P0 | §3.2 |
| TC-BATCHA-305 | 深层/超长路径拒绝 | 解压 40 层深路径 zip 与 20 层 >1KB 长路径 zip | 均 `ValueError`（depth/path 等）；无残留 | P0 | §3.2 |
| TC-BATCHA-306 | zip 符号链接拒绝 | 解压 external_attr 为 symlink 的 zip | `ValueError`（symlink/link）；无残留 | P0 | §3.2 |
| TC-BATCHA-307 | tar 特殊成员拒绝 | 分别解压 SYMTYPE/LNKTYPE/FIFOTYPE/CHRTYPE tar | 全部 `ValueError`；无残留 | P0 | §3.2 |
| TC-BATCHA-308 | 单成员配额拒绝 | 设 `INTELLECT_WEBUI_MAX_ARCHIVE_MEMBER_MB=1`，解压含 2MB 可压缩成员 zip | `ValueError`（member/large/quota）；无残留 | P1 | §3.1 |
| TC-BATCHA-309 | 正常归档回归 | 解压合法 zip/tar | 成功提取且内容正确 | P1 | §3.2 |

> 回归修订日期：2026-12-17（原用例路径深度 12/长度 501B 未超过阈值 32/1024，修订为超阈值样本 + 独立长路径样本）
