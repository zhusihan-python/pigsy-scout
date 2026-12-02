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
- 其他文件由 P3 维护，只用于其自己的路径。

手工编写，无生成脚本。
