# OOXML 三层母版继承、AABB 防重叠与多级渲染核验指南

## 1. 三层 `<a:xfrm>` 解析与原生 `<p:ph>` 占位符继承

当 `/input` 提供 `.pptx` 或 `.potx` 模板（或起始演示稿）时，`scripts/deck_foundry/template_resolver.py` 与 `scripts/deck_foundry/slide_builder.py` 直接基于 PresentationML ZIP XML 执行原生继承：

1. **三层几何回溯**：逐个解析 `slide -> slideLayout -> slideMaster` 的 `<p:ph type="..." idx="..."/>` 坐标 `<a:xfrm>`，同步读取 `ppt/theme/theme*.xml` 的 `clrScheme`/`fontScheme` 与母版 `p:clrMap` 映射表。
2. **语义版式精准匹配**：封面选用含 `ctrTitle`/`title` + `subTitle` 的封面版式；正文页优先选用横向顶部标题的 `Title and Content` / `Two Content` 版式，**严禁把 `Title Slide` 或竖排文字版式分配给正文页**。
3. **零裸文本框（`bare_txbox == 0`）**：标题、副标题、正文与页脚全部写入原生 `<p:ph>` 占位符，不再用空白版式铺裸文本框覆盖母版；处理 `.potx` 模板时自动将 `[Content_Types].xml` 主类型改写为 `presentationml.presentation.main+xml`。
4. **16:9 宽屏尺寸清理**：当画布宽高比 `>= 1.65` 时自动修正 `<p:sldSz>`，彻底清除旧模板残留的 `type="screen4x3"` 属性冲突。
5. **跨平台字体声明**：主题 `majorFont`/`minorFont` 完整声明 `latin`/`ea`/`cs` 与 `Hans`/`Hant`/`Jpan`/`Hang` 脚本回退，每个文本 `<a:rPr>` 显式携带 `<a:latin>`/`<a:ea>`/`<a:cs>`。

## 2. 中英视觉宽排版、2D AABB 排斥求解与 WCAG 2.1 对比度

- **中英混合折行估算与字号阶梯**：`TypographyEngine` 按 CJK `1.02 em`、大写拉丁 `0.64 em`、小写与数字 `0.52 em` 估算真实折行高度，依阶梯 `26 -> 22 -> 18 -> 16 -> 14 -> 13 pt` 自动匹配；若正文超出容器高度或单页要点超过 4 条（回顾页 8 条），自动拆分为续页 `〔续 k/m〕`，**绝不将字号压到 `13 pt` 以下或从词中硬截断**。
- **2D AABB 零重叠排斥器**：`GeometrySolver` 对标题、正文、右侧图/表媒体区与页脚执行安全画布钳制与迭代排斥，确保任意两形状重叠率 `<= 0.5%` 且全部位于页边距与页脚上方安全区域内；论文提取图按 `contain` 锁定纵横比嵌入，绝不拉伸变形。
- **WCAG 2.1 硬对比度兜底**：按相对亮度公式计算前景文字色与解析后背景色对比度，强制普通文本达到 `>= 4.5:1`；若模板主题前景色对比度不足，自动修正为高对比度墨色（亮底 `#0F172A` / 暗底 `#F8FAFC`）。
- **自然讲稿保护与物理隔离**：`SpeakerNotesPolicy` 仅在备注缺失或明显复读正文（散文重合 `>= 0.55` 或 4-gram `>= 0.55`）时自动合成贴合本页章节与图表的过渡及 Q&A 提示；**绝不因专业术语重合而覆盖作者已撰写的优质自然讲稿**。

## 3. 多级渲染链路与终审后 SHA-256 全链路同步

- **分层矢量 + 三级位图渲染**：`scripts/deck_foundry/preview_exporter.py` 始终写出带 `data-source-paragraph` 属性的 4 层 `slides/slide-NN.svg`，并按 **Tier 1（LibreOffice headless + PyMuPDF/pdftoppm）→ Tier 2（Pillow XML 渲染器）→ Tier 3（纯标准库 zlib PNG 光栅器）** 依次渲染 `slides/slide-NN.png` 与 `previews/slide_NN.png`，逐页做非空白像素方差回读检查；无 LibreOffice 时如实登记 `unavailable_in_runtime` 及尝试记录，绝不伪造软件状态。
- **终审后 SHA-256 比特级同步**：在最终 `deck.pptx` 落盘后再统一计算一次 `sha256` 与 `bytes`，同步写入 `template-application.json`、`slide-export-checks.json`、`slide-evidence-map.json`、`run-review.md` 与 `result.json`。
