# product-synthetic · 商品目录查询回放样本（全部合成）

`python3 -m pigsy_scout web --replay` 下，P1 商品目录查询（Amazon SP-API、Shopify Global Catalog）只读取本目录的
`*.json`，不发出任何外网请求，也不读取任何凭据。每份文件顶层是录制列表，格式与匹配规则见 `PRODUCT-SOURCES.md`「P1 → P3 契约」。

- `data_class` 为 **simulated**：商品、ASIN、GTIN、卖家、价格全部是编造的占位值，不对应任何真实商品或账号，也不是任何真实接口的录制。
- 字段形状按官方模型写成原生形状：Amazon `catalogItems_2022-04-01.json`（`summaries[]`、`identifiers[]` 按 `marketplaceId` 分组，
  响应键 `numberOfResults` / `items`）与 `productPricingV0.json`（`payload.Offers[]`，`ListingPrice.Amount` 为主货币单位）；
  Shopify 为 JSON-RPC `tools/call` 的 `params.name=search_catalog` / `result.structuredContent.products`。
- `p1-amazon.json`（P1 维护）：关键词 / ASIN / GTIN 三种 `searchCatalogItems`、`getItemOffers`。含多卖家报价、
  品牌不一致、无品牌字段、近似型号、ASIN 与型号矛盾、报价缺字段、报价接口 403（无 Pricing 角色）、429 限频、空结果、缺 `items` 键。
- `p1-shopify.json`（P1 维护）：多商家变体、空结果、422 `invalid_profile_url` 阻断、缺 `products` 键。
- `p4-ti-lm358dr.json`（首期型号探测）：TI 公开料号页 301→200（`LM358DR` JSON-LD 与 `OPN=` 锚定表格、含同页 `LM358D` 干扰行）、基础系列页 `LM358`、`LM358D`、404 `LM358NOTREAL`。
- `p4-digikey-lm358dr.json`（首期型号探测）：按 DigiKey Product Information v4 官方 Swagger `KeywordResponse` 构造，含 `LM358DR` 精确命中（TR / CT / Digi-Reel 共享卷盘库存池 + Marketplace 真实零）、不同后缀/制造商/套装候选、仅系列名 `LM358`、403、429、空结果、缺字段。
- `p4-keepa-lm358dr.json`（首期型号探测）：按 Keepa `/search` 与 `/product` 官方对象构造，含 `LM358DR` 有型号依据 ASIN（销售商、包装数、历史价、BSR 原指标、排名下降、月购档位与未知/真实零对照）、缺型号依据/不同后缀/模块套装候选、402、429、空结果、缺字段。
- `authorized-samples/`：仅用于演示与测试本地文件离线映射通路（`authorized_file`）及 P2 数量证据 CSV 导入，不被 `ReplayFetch` 扫描。两份 JSON 样例均显式声明 `"data_class": "simulated"`，即使复制改名并在普通服务中加载，界面与证据账本仍标模拟，绝不计入运营数据；真实授权导出文件须另行提供且保持独立。
- 其他文件由 P3 维护，只用于其自己的路径。

手工编写，无生成脚本。
