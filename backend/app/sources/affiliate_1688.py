"""1688 官方 API 骨架（DomesticPriceProvider 实现，needs_license）。

1688 开放平台官方 API（阿里巴巴中国站）需企业认证（营业执照）才能
申请 AppKey；用户当前无执照，本客户端仅留接口骨架与状态语义：
- health 恒返回 needs_license 并说明认证路径
- search/detail 抛 ProviderUnavailable("needs_license")
- 批发价/拿货价走商家成本配置（merchant_config 手动录入/CSV 导入），
  企业认证完成后在此实现签名调用（1688 开放平台签名：HMAC-SHA1
  对 _aop_timestamp 与参数串签名，接入时按官方文档实现并补契约测试）
"""
import os

from .domestic_price import DomesticPriceProvider, ProviderUnavailable

SUPPORTED_PLATFORMS = ["1688"]
LICENSE_NOTE = ("1688 官方 API 需企业认证（营业执照），当前未认证；"
                "批发价请走商家成本配置（手动录入/供应商报价 CSV 导入）")


class Alibaba1688Provider(DomesticPriceProvider):
    name = "alibaba-1688-api"
    supported_platforms = SUPPORTED_PLATFORMS
    empty_note = "1688 工厂价不可得（needs_license）：批发价走商家成本配置"

    def _licensed(self):
        return bool(os.environ.get("ALIBABA_1688_APP_KEY") and os.environ.get("ALIBABA_1688_APP_SECRET")
                    and os.environ.get("ALIBABA_1688_ENTERPRISE_CERTIFIED") == "1")

    def search(self, keyword, platform=None, limit=20):
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ProviderUnavailable("unsupported_platform", f"1688 官方 API 不支持平台 {platform}")
        raise ProviderUnavailable("needs_license", LICENSE_NOTE)

    def detail(self, product_id=None, url=None, platform=None):
        raise ProviderUnavailable("needs_license", LICENSE_NOTE)

    def health(self):
        if self._licensed():
            return {"status": "needs_license",
                    "detail": "已配置密钥但客户端实现待企业认证后接入（骨架状态）"}
        return {"status": "needs_license", "detail": LICENSE_NOTE}
