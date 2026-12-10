# 最小调用示例

本目录是**接口演示**，标记为示例，不是正式案例答案（正式案例由平台固定运行）。

- `example_source.txt`：示意来源文本（合成，无真实论文）。
- `example_manifest.json`：机制示意图清单（A 激活 B、B 抑制 C）。
- `example_chart_manifest.json`：图表示例清单（合成数据，来源字段已注明 synthetic）。
- `example_pathway.svg`：由 `example_manifest.json` 生成的分层 SVG（文字可选、命名图层、激活箭头/抑制 T 形端）。
- `example_bar.svg`：由 `example_chart_manifest.json` 生成的图表 SVG。
- `example_bar_data.csv`：图表数据源（数据级可编辑）。

复现：

```bash
python scripts/manifest_check.py --manifest examples/example_manifest.json --text examples/example_source.txt --strict
python scripts/fig_gen.py --manifest examples/example_manifest.json --out /tmp/example
python scripts/fig_gen.py --manifest examples/example_chart_manifest.json --out /tmp/example
```

图表模式还会在 `/tmp/example` 下生成 `example_bar.png`（300 dpi）与 `example_bar.pdf`（内嵌字体）；机制图模式的 PNG/PDF 由 `export_tool.py render` 产生（见 `SKILL.md` 3.6）。
