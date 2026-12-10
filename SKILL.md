---
name: scientific-figure
description: 从科研材料（论文文字、图、数据表）生成或编辑可核验的科研示意图、机制图、流程图与数据驱动图表。产出分层可编辑 SVG 源文件与合规 PNG/PDF 导出件，并生成逐元素可溯源的实体-关系清单和数据映射清单。当任务要求依据来源材料绘制或修改科研图稿、且成品必须可编辑、可对来源复核时使用本 Skill；不要用它做统计方法选择、海报版式或图像美化。
---

# 科研示意图生成与编辑（scientific-figure）

本 Skill 走通「材料 → 图稿 → 导出」的完整链路，核心产物是**可编辑的矢量源文件**和**可追溯到来源的清单**，而不是一张不可编辑的位图。

## 0. 触发条件与范围

**使用本 Skill 的时机**：输入是论文 PDF、文字段落、现有图（位图/矢量）、数据表或草图，要求输出示意图、机制图、流程图或图表，并且要求成品能继续编辑、能对回来源复核。

**不负责**：统计方法选择与显著性检验、海报/封面版式设计、艺术插画与图像美化、论文正文写作。

**运行环境**：默认在 Linux 容器中，Python 3 + NumPy + matplotlib 可用；另有 pdf-text / pdf-render / OCR、office-renderer（LibreOffice）、browser-automation、latex-compiler、font-discovery 等工具。本 SKILL 目录下的脚本用标准库 + matplotlib，不依赖 PyYAML/cairosvg。

## 1. 三条铁律（违反即错）

1. **不编造**：图上的每一个实体、关系、箭头方向、数值、单位、颜色分类，都必须能追溯到来源材料。来源里没有的基因名、浓度、时间点、单位，一律不画；拿不准就标记 `UNVERIFIED` 并在 `uncertainty` 里说明，或直接省略。
2. **语义优先于美观**：抑制画成激活、上下游颠倒、包含关系画成并列，都是硬错误。先确定关系类型和方向，再谈布局。
3. **交付可编辑源 + 导出件**：每个图都要有可编辑的 SVG 源文件（文字可选、图层可分），以及 PNG 预览和 PDF 矢量导出。禁止只给位图。

## 2. 总体流程（严格按序执行）

```
读取输入 → 抽取来源文本 → 写实体-关系/数据清单 → 校验清单 → 生成图 → 导出/检查 → 写 result.json
```

每一步都落盘到工作目录，任何一步失败都要留下诚实的部分结果，不要假装成功。

## 3. 分步工作流

### 3.1 读取输入（`/app/work`）

- 读 `/input/case.json` 和 `/input/task.md`。记录 `case_id`、任务要求的图型、目标格式、尺寸与分辨率。
- 找到材料文件（论文 PDF、图、CSV/XLSX 表等）。**读真实文件**，不要依据文件名或标签臆测内容。
- 如果 `case.json` 里声明了 `output_contract` / `expected_output` 字段，原样保存，后面要写回 `result.json`。
- 全部工作写入 `/app/work/`，最终成果写入 `/app/output/`。

### 3.2 抽取来源文本（`work/source_text.txt`）

- PDF：先用 pdf-text 工具抽取文本层；无文本层时用 pdf-render 出页图 + OCR。
- 图：pdf-render / 截图后用 OCR 读出所有文字标签、箭头、图例项。
- 数据表：保留表头、行、单位、来源页/行号。
- 把**逐字**文本存到 `work/source_text.txt`（这是后续反幻觉校验的依据）。

### 3.3 写清单（`work/fig.json`）

清单是唯一事实来源。生成器只画清单里声明的内容。格式见 `templates/manifest_schema.json`，核心字段：

```json
{
  "figure": {"id", "title", "kind", "width_cm", "height_cm", "source"},
  "entities": [{"id", "label", "type", "source"}],
  "relations": [{"id", "from", "to", "type", "direction", "label", "source"}],
  "groups":   [{"id", "label", "contains", "source"}],
  "data":     {"chart_type", "unit", "columns", "rows", "legend", "source"},
  "layout":   {"arrangement", "order"}
}
```

写作规则：

- **`kind`** ∈ `schematic | mechanism | flowchart | chart`。
- **`entities[].label`**：显示名，可为规范写法；若与原文逐字写法不同，必须加 `source_term`（原文逐字词）。例如 `label: "p53 (nuclear)"` + `source_term: "nuclear P53"`。`source` 写原句/单元格 + 位置。标签来自图片 OCR 加 `"from_figure": true`，来自数据表单元格加 `"from_data": true`。
- **`relations[].type`** 只允许：`activation | inhibition | binding | transformation | transport | causal | temporal | part_of | contains | sequence`。`from`→`to` 表示方向：`activation` 是「from 激活 to」，箭头指向 `to`。`source` 必须写**同时提到两个端点实体**的完整原句。
- **多输入反应（A+B→C）**：写两条关系 `A→C`、`B→C`（都用同一句 `source`），不要漏掉任一输入。
- **`direction`**：`->`（激活/因果/转化/转运）、`-|`（抑制）、`--`（结合/并列）、`<->`（双向）。
- **`groups[].contains`**：表示「包含/属于」关系，用于层级与分组边界；不要用它表达并列。
- **`data`**（图表）：`columns` 至少两列；`rows` 每一行带值；`unit` 必填；`legend` 的 `category` 集合必须与数据列的分类**一一对应**，颜色数量 = 分类数量，禁止同图同色不同类。

### 3.4 校验清单（防幻觉）

```bash
python SKILL_DIR/scripts/manifest_check.py \
  --manifest work/fig.json --text work/source_text.txt --strict
```

它会检查：标签是否在抽取文本中逐字出现（否则报错）、箭头端点是否存在、关系类型是否在词表内、图例与数据分类是否一致、数值是否带单位。**报错必须先修清单，不许带错生成。**

### 3.5 生成图

```bash
# 示意图 / 机制图 / 流程图 → 分层可编辑 SVG
python SKILL_DIR/scripts/fig_gen.py --manifest work/fig.json --out /app/output

# 图表 → SVG(文字可选)+PNG(300dpi)+PDF(内嵌字体)+CSV
python SKILL_DIR/scripts/fig_gen.py --manifest work/fig.json --out /app/output
```

- 示意图按关系图做**分层布局**（拓扑分层）：链式与分支自动排布，实体不重叠；生成命名图层 `layer-background / layer-groups / layer-relations / layer-entities / layer-labels / layer-legend / layer-title`，每个实体在 `entity-<id>` 分组内，文字为真实 `<text>`。非连续分组会退化为成员单独描边并给出 warning。
- 图表用 matplotlib 一次出 SVG/PNG/PDF，保证三者一致；单值列按类别配色（用清单 legend），多值列按系列配色。

### 3.6 渲染与导出检查

示意图的 SVG 需要转 PNG/PDF（图表已由 matplotlib 直接产出）：

```bash
python SKILL_DIR/scripts/export_tool.py render \
  /app/output/<fig>.svg --out /app/output --dpi 600 --formats png,pdf
```

渲染后端按序尝试 cairosvg → svglib → LibreOffice(`soffice`) → Inkscape → 无头 Chromium。若返回 `partial`，改用运行环境提供的 office-renderer（`soffice --headless --convert-to png,pdf ...`）或 browser-automation（对 SVG 高倍率截图）。仍失败则如实记录。

导出合规检查（`check` 校验的是**真实证据**，不是「文件存在」）：

```bash
python SKILL_DIR/scripts/export_tool.py check /app/output/<fig>.svg --manifest work/fig.json
python SKILL_DIR/scripts/export_tool.py check /app/output/<fig>.png --target 8.6x6.0
python SKILL_DIR/scripts/export_tool.py check /app/output/<fig>.pdf
```

- SVG：必须有 `<text>`（文字可编辑）；无残留占位文案（TODO/{{/label/空文本）；实体框不重叠、不越界、关系线不穿过无关实体框；与清单比对实体数量与标签是否真在页上。
- PNG：物理尺寸与目标 cm 对应、分辨率 ≥ 目标 dpi、**非白像素占比 > 0**（空图不通过）。
- PDF：字体内嵌（TrueType/Type1/Type0/CID）且含绘图/文字内容（空白页不通过）。
- 期刊预设见 `templates/presets.json`，配色见 `templates/palette.json`（默认色盲安全 `tol_bright`）。

### 3.7 写结果（`/app/output/result.json`）

```json
{
  "case_id": "<来自 /input/case.json>",
  "status": "success | partial | failed",
  "figure_id": "fig1", "kind": "mechanism",
  "inputs": {"case": "/input/case.json", "materials": ["..."]},
  "artifacts": {
    "editable_source": "fig1.svg",
    "exports": {"svg": "fig1.svg", "png": "fig1.png", "pdf": "fig1.pdf"}
  },
  "manifest": "fig.json",
  "checks": {"manifest_check": "...", "export_check": "..."},
  "provenance": [{"element": "E1", "label": "...", "source": "原句/单元格+位置"}],
  "uncertainty": ["哪些无法核实，及原因"],
  "change_records": [{"version": 1, "change": "...", "reason": "..."}],
  "limits": "部分结果说明",
  "<case.json 中声明的 output_contract 字段>": "<原样回填>"
}
```

- 必须包含 `case_id` 与「原始 output_contract 的全部字段」。
- `status` 诚实：材料缺失/无法判断/运行失败分别说明，不得伪造成功。
- `provenance` 是「图面可核验」的关键：逐元素写来源与位置。

## 4. 图型专项指引

### 4.1 关系 / 机制示意图（schematic / mechanism）

1. 先列实体（蛋白质/基因/细胞/分子/状态…），再列关系与方向。
2. 用 `groups` 表达「膜内/膜外」「复合物包含亚基」「通路阶段」等包含/层级关系；并列节点不加分组。
3. 方向校验：对每条激活/抑制，回到原句确认主语（from）与宾语（to），反转即为错。
4. 抑制用 `-|`（T 形端），激活/因果用 `->`，结合用 `--`，双向用 `<->`。

### 4.2 流程图（flowchart）

- 用 `temporal` / `sequence` 表达步骤先后；步骤间单向箭头，禁止反向成环除非来源明确。
- 条件分支用 `direction: "->"` + 在 `label` 写来源原句里的条件，不要自创判定词。

### 4.3 数据驱动图表（chart）

- 数据从真实表/CSV 逐格抄入 `data.rows`，`unit` 必填。
- `legend` 的 category 必须与数据分类集合严格相等；颜色来自 `templates/palette.json`，分类数 = 颜色数。
- 生成后检查：图例项数 == 分类数、坐标轴标签含单位、无来源外的新数据点。
- 同一数据改动后重跑 `fig_gen.py` 即可重绘（数据映射与配色由清单驱动）。

### 4.4 现有图重建 / 编辑（source-preserving edit）

- 目标是把位图改成可编辑矢量并保留内容，不是重新创作。
- 用 OCR 读出全部标签、图例、坐标轴数值，逐字写入清单并标 `"from_figure": true`。
- 保留原图的分区、层级、箭头方向；无法辨认的标签写 `UNVERIFIED` 并在 `uncertainty` 说明。
- 重建后把「原图 vs 新 SVG」的对应关系写进 `provenance`。

## 5. 异常与失败处理

| 情况 | 处理 |
|-|-|
| 来源缺失（无文本层、OCR 失败） | 在 `uncertainty` 说明，标 `UNVERIFIED`，不编造；仍尽量给出可编辑骨架 |
| 描述矛盾（两处说法冲突） | 保留两处原句，在 `uncertainty` 记录冲突，选择更贴近图任务的解释并注明 |
| 图例与数据不符 | 以数据表为准修 `legend`，报错重跑，不硬画 |
| 字体缺失 | SVG 用 `font-family` 回退链（DejaVu Sans, Arial, sans-serif）；PDF 强制 `pdf.fonttype=42` 内嵌 |
| 导出失败 | 换渲染后端（soffice/Inkscape/无头浏览器）；仍失败则只交 SVG 并在 `limits` 说明 |
| 预算将尽 | 立即落盘当前 `fig.json`、SVG 与半成品 `result.json`（status=partial），不要为完美重画 |

## 6. 预算纪律

- 预算：约 64 次模型请求、900 秒、单次回复 16384 token（含思考）。**不要逐像素生成图**：把判断浓缩进清单，让脚本确定性绘图，一次到位。
- 先校验清单再生成，避免为改一个标签反复整图重画。
- 每个案例尽早保存第一版可交付结果，再逐步改进。

## 7. 最小调用示例

见 `examples/`（`example_manifest.json` + `example_source.txt`）。调用：

```bash
python SKILL_DIR/scripts/manifest_check.py --manifest examples/example_manifest.json --text examples/example_source.txt
python SKILL_DIR/scripts/fig_gen.py --manifest examples/example_manifest.json --out /tmp/example
```

`examples/` 是接口演示，标记为示例，不是正式案例答案。
