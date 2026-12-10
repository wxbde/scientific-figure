# scientific-figure — 科研示意图生成与编辑 Skill

从来源材料（论文文字、图、数据表）生成或编辑可核验的科研示意图，交付**可编辑源文件 + 合规导出件 + 逐元素来源清单**。

## 1. 它解决什么问题

现有 Agent 绘图的主要失败形态：把机制图当配图生成、实体与方向画错、出现来源里不存在的基因/浓度/时间点/单位、图例与数据表不一致、只给位图无法编辑、导出不满足期刊要求。本 Skill 用「**清单驱动 + 脚本确定性绘制 + 反幻觉校验**」三条机制对症处理：

1. **清单是唯一事实来源**：实体、关系、方向、数值、单位、配色都先在 `fig.json` 里声明并写来源，生成器只画清单里的内容。
2. **反幻觉校验**：`manifest_check.py` 用词级匹配 + `source_term`（逐字来源词）核对标签，并校验关系来源句确实同时提到两端实体；图例与数据分类一一核对，带错不允许生成。
3. **可编辑源 + 导出**：示意图按关系图做拓扑分层布局（链式/分支不重叠），输出分层 SVG（真实 `<text>`、命名图层、实体分组）；图表用 matplotlib 一次出 SVG(文字可选)/PNG/PDF(内嵌字体)。导出前用真实几何证据检查（框重叠/越界/线穿框/占位文案/空图）。

## 2. 目录结构

```
SKILL.md                    工作流与规则（Agent 加载入口）
README.md                   本文件
scripts/
  fig_gen.py                清单 → 图（示意图/机制/流程=分层SVG；图表=SVG+PNG+PDF+CSV）
  manifest_check.py         反幻觉与一致性校验
  export_tool.py            SVG→PNG/PDF 渲染 + 导出合规检查
templates/
  manifest_schema.json      清单 JSON Schema
  presets.json              期刊导出预设（尺寸/DPI/格式）
  palette.json              色盲安全配色
examples/
  example_manifest.json     最小调用示例（示意机制图）
  example_chart_manifest.json 图表示例
  example_source.txt        示例来源文本
```

## 3. 依赖与运行

- Python 3（标准库）；图表模式需要 NumPy + matplotlib（评估环境已提供 `scientific-python`）。
- 不依赖 PyYAML、cairosvg（清单用 JSON）。
- SVG→PNG/PDF 渲染按序尝试 cairosvg / svglib / LibreOffice(soffice) / Inkscape / 无头 Chromium；至少一种可用即可，均不可用时只交 SVG 并说明。

## 4. 完整调用步骤（一个案例）

```bash
SKILL_DIR=/skills/weekly-skill            # 实际安装路径
WORK=/app/work; OUT=/app/output

# 1) 读 /input/case.json、task.md，抽取来源文本
#    （LLM 步骤，见 SKILL.md 3.1-3.2）

# 2) 写清单 work/fig.json（LLM 步骤，见 SKILL.md 3.3）

# 3) 反幻觉校验
python $SKILL_DIR/scripts/manifest_check.py --manifest $WORK/fig.json --text $WORK/source_text.txt --strict

# 4) 生成
python $SKILL_DIR/scripts/fig_gen.py --manifest $WORK/fig.json --out $OUT

# 5) 示意图 SVG 渲染 + 导出检查
python $SKILL_DIR/scripts/export_tool.py render $OUT/fig1.svg --out $OUT --dpi 600
python $SKILL_DIR/scripts/export_tool.py check $OUT/fig1.svg
python $SKILL_DIR/scripts/export_tool.py check $OUT/fig1.png --target 8.6x6.0
python $SKILL_DIR/scripts/export_tool.py check $OUT/fig1.pdf

# 6) 写 $OUT/result.json（见 SKILL.md 3.7）
```

## 5. 输入输出

- **输入**：`/input/case.json`（含 `case_id`，可能带 `output_contract` 字段）、`/input/task.md`、材料文件（PDF/图/表）。
- **输出**（每案例，置于 `/app/output/`）：
  - 可编辑源文件 `*.svg`（分层、文字可选）；
  - 导出件 `*.png`（≥目标 DPI）、`*.pdf`（字体内嵌）；
  - 图表另附 `*_data.csv`（数据级可编辑）；
  - `result.json`：`case_id` + 原始 output_contract 字段 + `status` + `artifacts` + `provenance` + `uncertainty` + `change_records`。

## 6. 关键方法

| 环节 | 方法 | 可核验点 |
|-|-|-|
| 实体/关系抽取 | 逐字读来源→写带 source 的清单 | 标签逐字比对抽取文本 |
| 方向/层级 | 关系类型词表 + `from→to` 方向 + groups 包含语义 | 箭头方向、分组边界 |
| 图例/数据映射 | 清单 `data.legend` 与 `data.rows` 严格一致，脚本绘制 | 分类集合相等、颜色数=分类数 |
| 可编辑源 | 分层 SVG + 真实 `<text>` | SVG 含 text、非 raster-only |
| 导出合规 | presets + export_tool check | PNG 尺寸/DPI、PDF 内嵌字体 |

## 7. 适用场景与边界

- **适用**：示意图、机制图、流程图、数据表驱动图表；现有图的保源重建/编辑；论文/答辩/基金本子的图稿。
- **不适用**：统计检验与方法选择、海报/封面版式、艺术插画与美化、正文写作。
- **限制**：清单与生成器只做结构与可溯源性的机械校验，不做科学真伪的语义判定；最终科学判断由模型/作者完成。对非常复杂的自由网络（>20 实体）或非规则排版，脚本布局是线性的，必要时按 `order` 手动微调或交给专业排版工具。

## 8. 失败处理与自查

- `manifest_check` 报错 = 清单有硬伤（无来源标签、图例/数据不符、端点不存在），先改清单。
- `export_tool render` 返回 `partial` = 渲染后端缺失，换 office-renderer 或 browser-automation。
- 任何无法核实的元素标 `UNVERIFIED` 并写入 `result.json.uncertainty`；材料缺失/失败如实写 `status`，禁止伪造成功。

## 9. 分享与复用

配色（色盲安全）、期刊导出预设、清单 Schema、生成/校验/导出脚本均可独立复用；`examples/` 是接口演示，标记为示例而非正式案例答案。
