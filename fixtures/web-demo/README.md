# Pigsy Scout Web 演示样本

由 `python3 -m pigsy_scout.webreplay` 生成，可在没有 `data/` 的干净仓库里演示 W1 页面：

```bash
python3 -m pigsy_scout web --replay        # 或 data/ 不存在时直接 python3 -m pigsy_scout web
```

- 来源：已随代码交付的录制来源包 `fixtures/fts-2026-11-30.json`（10 条 Find a Tender 公告），经 `configs/validate-procurement.json` 入池并冻结。入池观察时点与截止时点写死，重新生成逐字节相同。
- 性质：**演示用模拟批次**（`data_class=simulated`）。公告是录制的真实公开公告；线索、候选与指标只是演示，没有任务、事件或运营记录，不对应任何真实跟进。
- 不含 `data/ops-*` 的任何内容。真实批次的 3 / 20 / 164 条线索只能在本机 `data/` 上查看。
- `manifest.json` 记录每个文件的 sha256；服务以回放模式启动时逐个核对，不一致即拒绝启动。`web-demo/notices/` 里是入池时存的公告原文，页面展示前再与快照里的冻结 sha256 核对。
