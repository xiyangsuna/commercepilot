# CommercePilot v0.2 国内商品真实数据替代路线探针报告

> 探针时间：2026-12-13 17:02–17:25 CST（UTC 09:02–09:25）
> 背景：Shopme 免 Key 路线已失效（见 `docs/shopme-review.md`），本报告寻找其他合法的免登录国内商品/价格公开路由。
> 纪律：只用公开页面/公开接口；不绕登录墙、不解验证码、不伪造 cookie/签名；正常浏览器 UA、请求间隔 ≥2 秒；每源 ≤5 次请求（两处超预算 1 次，均在下文披露）。
> 关键词：`宠物喂食器`、`车载收纳盒`。探针脚本：`/tmp/domestic_price_probe.py`、`_probe2.py`、`_probe3.py`、`_probe4.py`；原始结果：`/tmp/probe_results.json`、`probe_results2.json`、`probe_results3.json`、`probe_results4.json`、`probe_suning_price.json`。

## 结论先行

**没有一条纯 HTTP 免登录路线能同时稳定拿到「标题 + 价格」**。各大电商搜索页要么是登录墙（1688、淘宝、微博搜索），要么是风控验证页（京东、购物党），要么是 WAF 挑战（什么值得买），要么是无数据的 JS 空壳、数据走签名接口（拼多多、淘宝 mtop）。

真正可用的拼图是三块，组合起来覆盖选品分析的证据需求：

| 用途 | 可用路线 | 状态 |
|---|---|---|
| 商品标题/链接/品牌（零售侧供给面） | **苏宁搜索页 SSR** | connected（价格异步加载，未验证到接口） |
| 需求证据（内容量、播放量、热度） | **B站搜索接口** + **微博热搜接口** | connected（B站有 412 限流，需慢速） |
| 价格/好价证据 | 什么值得买（需真实浏览器过 WAF）、苏宁价格接口（需浏览器抓包定位） | 待浏览器路线验证 |

**推荐 v0.2 主源方案**：苏宁 SSR 做商品主源（标题/链接/品牌/类目结构真实可得），B站 + 微博热搜做需求证据源，价格字段先走「苏宁商品页/什么值得买浏览器验证」补齐，1688 供应价继续走用户授权适配器或手动导入（Tier B/C），不要指望免登录直连。

## 逐源结论表

| # | 源 | 结论 | HTTP 证据 | 需登录/验证码 | 标题 | 价格 | 销量/热度 | 店铺 | 链接 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 什么值得买 smzdm | failed（WAF） | 200 跳转页 → 202 WAF probe | WAF JS 挑战 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 2 | 京东 search.jd.com | failed（风控） | 200 → risk_handler「京东验证」 | 滑块验证 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 3 | 1688 s.1688.com | needs_login | 200 → JS 跳 login.1688.com | 登录墙 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 4 | 淘宝 s.taobao.com | needs_login | 200 空壳（关键词命中 0） | 数据走 mtop 签名接口 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 5 | 拼多多 | failed | 页面空壳；API 403/40003 | 需 anti-content 签名 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 6 | B站搜索接口 | **connected** | 200 JSON code=0；连打出现 412 | 否（412 限流） | ✓（视频标题） | ✗ | ✓（播放/收藏/评论） | ✓（UP主） | ✓ |
| 7 | 微博 | 部分 connected | 搜索→访客墙；热搜接口 200 | 搜索需登录；热搜免登录 | ✓（热词） | ✗ | ✓（热度值） | — | ✓ |
| 8a | 慢慢买 manmanbuy | failed（本机网络） | 旧搜索 URL 404；搜索子域断连 | 未知 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 8b | 购物党 gwdang | failed（验证码） | 200 → slider/verify 滑块页 | 滑块验证 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 8c | 苏宁易购 | **connected（部分）** | 搜索页 200 SSR 188KB | 否 | ✓ | △ 异步未验证 | ✗ | △ shopId | ✓ |
| 8d | 网易严选 | failed | suggest 返回 `{"code":"403"}`；搜索页空壳 | 接口拒绝 | ✗ | ✗ | ✗ | ✗ | ✗ |
| 8e | 唯品会 | failed | suggest 返回搜索页模板空壳 | 数据走签名接口 | ✗ | ✗ | ✗ | ✗ | ✗ |

字段图例：✓ 本次实测可得；△ 有线索但未验证完整；✗ 不可得。

## 逐源详情

### 1. 什么值得买（smzdm.com）— failed（WAF 挑战）

- 请求：`https://search.smzdm.com/?c=home&s=宠物喂食器&order=time&v=b`（及车载收纳盒、format=json 变体，共 5 次）
- 首轮：HTTP 200，3,649 字节，落到 `redirect_to_search.html?ssmx_ab=...` 的 JS 跳转页（A/B 分流脚本），无商品数据。
- 第二轮（带服务端下发的正常会话 cookie 重试）：HTTP **202**，209 字节，内容为 WAF 挑战页 `<script src="/C2WF946J0/probe.js">`，响应下发 `x-waf-captcha-referer` cookie；再次请求超时。
- 判定：纯 HTTP 客户端过不了 WAF 的 JS 探针；**不尝试绕过**。真实浏览器大概率可正常打开（WAF 探针在真浏览器中可完成），值得用浏览器路线复验——什么值得买的好价帖含标题+价格+商城+链接，是理想的价格证据源，但只能走浏览器或其官方合作渠道。
- 风险：WAF 策略可能随 IP 信誉变化；浏览器路线需控制频率，避免触发账号/IP 风控。

### 2. 京东（search.jd.com）— failed（风控验证）

- 请求：`https://search.jd.com/Search?keyword=宠物喂食器&enc=utf-8`、`/s_new.php` ajax、移动端 `so.m.jd.com/ware/search.action`（共 4 次）
- 结果：PC 与移动端搜索均 302 到 `cfe.m.jd.com/privatedomain/risk_handler/...`，页面标题「京东验证」（2,704 字节风控页）；`s_new.php` 落到 `h5st.m.jd.com/file-no.2/public/error.html` 错误页。
- 判定：当前出口 IP 被京东风控拦截，需滑块验证；按纪律不解验证码。京东搜索数据接口另有 h5st 签名，伪造签名不在合法路线内。
- 补充线索（未验证）：京东有公开价格接口 `p.3.cn/prices/mgets?skuIds=J_<id>`，但前提是先有 SKU id，搜索发现环节已被风控卡住，单独立项价值有限。

### 3. 1688（s.1688.com）— needs_login

- 请求：`https://s.1688.com/selloffer/offer_search.htm?keywords=<GBK编码>&n=y`（两词）、移动端 `m.1688.com/page/search.html`（共 3 次）
- 结果：PC 端 200 返回 5,427 字节 JS 跳转脚本，目标 `login.1688.com/member/signin.htm?from=sm...`；移动端同样含 signin 跳转。价格字段完全不可得（页面无任何商品数据）。
- 判定：1688 搜索已全面登录墙。供应价/起批量只能走 Tier B（用户授权的已登录适配器）或 Tier C 手动导入，与 v0.2 既定分层一致。

### 4. 淘宝（s.taobao.com）— needs_login

- 请求：`https://s.taobao.com/search?q=宠物喂食器`（两词 + 深挖 1 次，共 3 次）
- 结果：200，40,560 字节，但关键词命中数 = 0、无价格、无标题——是纯 JS 空壳，商品数据由页面 JS 调用 mtop 签名接口加载（签名需登录态 token）。未尝试任何绕过。
- 判定：与预期一致，登录墙 + 签名接口双重门槛，免登录路线不存在。

### 5. 拼多多 — failed

- 请求：移动搜索页 `mobile.yangkeduo.com/search_result.html?search_key=...`、PC `www.pinduoduo.com/search/...`、接口 `apiv3.yangkeduo.com/api/search/search`（共 4 次）
- 结果：移动页 200 但 49KB 空壳（关键词命中 0，数据走接口）；PC 路径 400；搜索接口 **403**，返回 `{"error_msg":"","error_code":40003}`（缺 anti-content 签名头）。伪造签名头不在合法路线内。
- 判定：免登录公开路线不存在。

### 6. B站搜索接口 — connected（需求证据源）

- 请求：`https://api.bilibili.com/x/web-interface/search/all/v2?keyword=...&page=1`、`search/type?search_type=video&order=click`（共 5 次）
- 结果：HTTP 200，JSON `{"code":0,"message":"OK",...}`，**无需登录、无需 WBI 签名**（本次实测）。结构：`data.numResults`、`data.result[]`（title/author/play/favorites/review/bvid/pubdate/tag/duration）。
- 样例（宠物喂食器，默认排序）：「2026宠物自动喂食器选购指南！究竟谁才是最有性价比的哈基米食堂？」UP主 顾得养宠研究社，播放 342,596，收藏 1,426，评论 201，BV1BCPCz2E5t。
- 样例（宠物喂食器，按播放排序）：「不是？自动喂食器是这样用的吗？」金山嘟吧，播放 2,476,578；「喂食器app提示我称重异常，点进去一看。。。」吃一口棉花糖雪糕，播放 1,682,451，收藏 10,870。
- 量级：宠物喂食器视频结果 1,000（封顶显示）、专栏 814；车载收纳盒视频 1,000、专栏 1,000。`numResults` 在 1000 封顶，只能作量级信号。
- **412 情况**：第 5 次请求（车载收纳盒 order=click）返回 HTTP 412（52 字节），是 B站风控限流。接入必须慢速（建议 ≥5 秒间隔、单关键词缓存 30–60 分钟、412 指数退避），并预留 buvid 等服务端正常下发 cookie 的会话保持（非伪造）。
- 定位：需求/内容热度证据（选品的「有没有人关注、带货内容多不多」），不提供商品价格。标题/描述中偶有价格提及，可由 LLM 抽取但须标注为非结构化证据。

### 7. 微博 — 搜索 needs_login，热搜 connected

- 请求：`s.weibo.com/weibo?q=...`、`m.weibo.cn/api/container/getIndex`、`weibo.com/ajax/side/hotSearch`、`weibo.com/ajax/statuses/hot_band`（共 4 次）
- 搜索：两个搜索入口均跳 `passport.weibo.com/visitor/visitor`（Sina Visitor System 访客墙），免登录拿不到关键词搜索结果；未尝试访客 cookie 流程（属登录态获取，不在路线内）。
- 热搜：`hotSearch` 与 `hot_band` 均 200 免登录返回 JSON。样例：热词「奥迪A4L跌到19.5万」热度 1,119,584（hot_band，分类=汽车，rank 1）；「雨果回应4比3王楚钦」817,703。字段含 word/num/rank/category/onboard_time。
- 定位：热点发现与品类热度旁证（如汽车类热词对车载品类的启发），不能做关键词级需求查询。

### 8a. 慢慢买（manmanbuy.com）— failed（本机网络下不可达）

- 请求：旧搜索 URL（SearchKey.aspx / search.aspx / Search.aspx）共 4 次 + 首页 1 次 + 发现的新搜索端点 1 次（第 6 次，超出自设 5 次预算，特此披露；间隔数分钟）
- 结果：旧 URL 全部 404（站点已改版）；首页 200（331KB SSR），从表单发现现行搜索端点 `https://s.manmanbuy.com/pc/search/result?keyword=...`；但 `s.manmanbuy.com` 子域两次均 **RemoteDisconnected**（连接被重置），无法验证结果页。
- 判定：端点已定位但本机网络不可达（疑似该子域对本出口 IP 的 TLS/WAF 策略）。换网络或浏览器路线值得复验——慢慢买是比价站，若通可直接给多平台价格。

### 8b. 购物党（gwdang.com）— failed（滑块验证）

- 请求：`https://www.gwdang.com/search?query=...`（两词）
- 结果：200 跳 `slider/verify.html`，页面明示「您的IP地址可能曾被滥用，或浏览器Cookie没有启用」。滑块验证码，按纪律不解。

### 8c. 苏宁易购（suning.com）— connected（部分：标题/链接/品牌可得，价格未验证）

- 请求：`https://search.suning.com/宠物喂食器/`、`/车载收纳盒/`（共 6 次：第 6 次为价格接口验证，超预算 1 次，特此披露）
- 搜索页：200，188KB **服务端渲染**，关键词命中 21 次（宠物喂食器），商品标题、品牌、商品链接均在 HTML 中，无需登录。
- 样例标题（宠物喂食器）：
  1. 「小米 米家智能宠物喂食器2 精准称重 LED高清大屏防潮锁鲜猫咪狗狗可用 5L智能大粮仓」
  2. 「松下(Panasonic)宠物喂食器二代自动猫喂食器智能定时定量猫粮狗 猫咪自动投食机 CP-JNF02-W」
  3. 「松下(Panasonic)宠物喂食器三代… CP-JNF03-W 实时视频语音，2L+3L分仓」
  商品链接样例：`https://product.suning.com/0070977076/12428260154.html`（shopId/partNumber 结构）。车载收纳盒页品牌样例：苏宁宜品、茶花(CHAHUA)。
- 价格：搜索页 HTML 中**无价格**（价格异步加载）；旧公开价格接口 `ds.suning.cn/ds/generalForTile/...` 实测返回 404 `{"status":1000,"rs":[],"message":"error"}`，已失效。当前价格接口需用真实浏览器抓包定位（页面 JS 调用），本次纯 HTTP 探针未定位到——这是苏宁路线落地前必须补的一步。
- 销量/店铺：HTML 中未解析到销量文本；店铺以 shopId 形式存在于链接中，店铺名未验证。
- 风险：苏宁品类覆盖偏家电/3C/家居，长尾品类（如小众宠物用品）供给面窄于淘宝/拼多多；价格口径为苏宁零售价（含自营与第三方），做选品利润模型时须标注平台口径，不能当作全网均价。

### 8d. 网易严选 — failed

- `you.163.com/xhr/search/suggest.json` 返回 `{"code":"403"}`；搜索页 8KB 空壳。严选自营品类也窄，价值低，不再深挖。

### 8e. 唯品会 — failed

- `category.vip.com/suggest.php` 返回搜索页 HTML 模板（16KB，含 `{$name}` 占位符），无数据；真实数据走签名接口。唯品会以服饰特卖为主，与选品场景契合度低。

## 接入建议（v0.2）

1. **商品主源：苏宁 SSR 搜索**。解析 `search.suning.com/{keyword}/` 的标题/链接/shopId/品牌，落地前先用浏览器抓包定位当前价格接口（或解析商品详情页价格），价格接口定位是唯一未闭环项。缓存：单关键词 30 分钟；请求间隔 ≥3 秒；失败如实标 `failed`，不编造价格。
2. **需求证据：B站 + 微博热搜**。B站 `search/type?search_type=video` 给内容量/播放/收藏/发布时间（注意 1000 封顶与 412 退避）；微博 `hot_band` 给热点词与热度。两者喂给 Trend/Scout 做需求侧证据，报告中与商品证据分开标注来源。
3. **价格证据补强：什么值得买浏览器路线**。WAF 只拦非浏览器客户端；用真实浏览器低频打开搜索页取好价帖（标题/价格/商城/链接），或评估其官方合作。京东/淘宝/拼多多/1688 维持 Tier B/C（用户授权适配器/手动导入），不要投入绕墙开发。
4. **慢慢买复验**：端点已定位（`s.manmanbuy.com/pc/search/result?keyword=`），换浏览器/网络复验一次；若通，可作为多平台比价补充源。
5. **数据诚实标注**：苏宁价 = 苏宁零售价口径；B站热度 = 内容热度非销量；所有源在 UI/报告中标注来源与抓取时间，`numResults=1000` 标注为封顶量级。

## 风险提示

- 各平台风控（京东 risk_handler、B站 412、SMZDM WAF、购物党滑块）表明出口 IP 已被多家标记为自动化流量；接入后必须限速+缓存+退避，412/403 立即熔断该源并降级为手动导入，不要重试轰炸。
- 苏宁价格接口未定位前，选品利润模型的价格字段只能用「待补」状态，禁止用标题猜价或用其他平台价格冒充苏宁价。
- 淘宝/拼多多/1688 的签名接口与登录墙是平台明确的访问控制，本报告所有结论均基于不绕过原则；未来若走 Tier B，必须是用户本人授权的已登录会话，且频率克制。
- 本探针为单 IP、单时点结果；京东/SMZDM 的拦截程度可能随 IP 信誉变化，结论应理解为「当前环境下不可用」，接入前建议在目标部署环境复验一次。
