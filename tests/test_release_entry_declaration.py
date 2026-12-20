"""O-05 前置守卫：webui 仓两份发版入口的「有意分工」必须以声明固化。

team 仓 2026-12-19 的教训：兼容件与根脚本的漂移无测试钉住，三周无人发现。
webui 仓两文件是**有意不同**（单架构快速通道 vs 双架构入口）——本守卫断言
「分工声明」存在且语义正确，防止：①无意识漂移；②未来启用双架构（O-05）时
漏改声明。
"""

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPAT = REPO_ROOT / "ci" / "arm-only-release.Jenkinsfile"
ROOT = REPO_ROOT / "Jenkinsfile.release"


@pytest.mark.skipif(not COMPAT.exists() or not ROOT.exists(), reason="发版入口文件缺失")
class TestReleaseEntryDeclaration:
    def test_compat_declares_single_arch_intent(self):
        """兼容件头注必须显式声明「单架构快速通道」分工，而非逐字一致契约。"""
        head = COMPAT.read_text(encoding="utf-8")[:2000]
        assert "单架构" in head, "兼容件头注缺少「单架构」分工声明（漂移防线）"
        assert "arm64" in head, "兼容件头注缺少 arm64 目标声明"

    def test_root_is_dual_arch_entry(self):
        """根脚本必须保留双架构能力（Jenkinsfile.release 是 O-05 的启用入口）。"""
        root = ROOT.read_text(encoding="utf-8")
        assert "双架构" in root or "arm64" in root, "根脚本缺少双架构入口特征"
        assert not root.rstrip().endswith(
            COMPAT.read_text(encoding="utf-8").rstrip()
        ), "根脚本与兼容件逐字一致——分工声明失效（O-05 启用时需同步更新本守卫）"

    def test_compat_has_no_root_tail(self):
        """分工≠漂移：兼容件不得意外包含根脚本的别名/门禁专属阶段标记之外
        的根脚本全文（即「漂移式同步」），启用 O-05 时按方案文档重排。"""
        root = ROOT.read_text(encoding="utf-8").rstrip()
        compat = COMPAT.read_text(encoding="utf-8").rstrip()
        assert not compat.endswith(root), (
            "兼容件包含根脚本全文——若这是 O-05 双架构切换的结果，"
            "请同步重写本守卫（声明语义已变）"
        )
