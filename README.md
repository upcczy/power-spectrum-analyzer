# 平均功率谱分析器

面向 Windows 10/11、64 位的本地离线桌面应用。已在本机 Windows 11（175% 显示缩放）检查；Windows 10 尚未实机验证。导入平均功率谱，完成反射峰位置、空间频率、特征间距和峰间夹角测量，并保存标注图与测量记录。

## 启动

从 [Releases](https://github.com/upcczy/power-spectrum-analyzer/releases) 下载 Windows x64 程序 ZIP，完整解压到本地文件夹，再双击其中的 `PowerSpectrumAnalyzer.exe`。

发布文件夹必须整体保留，不能只把 EXE 从 `_internal` 文件夹旁边单独移走。使用发布版不需要另外安装 Python、连接服务器或使用 Codex。

## 第一次使用

1. 点击“打开 MRC”，选择 `.mrc/.mrcs`；同名配套 `.cs` 会自动关联。需要使用其他名称的 CS 时点击“关联 CS…”，或把 MRC 和 CS 一起拖进窗口。
2. 查看当前谱图、帧号和标定来源。APS 类型 CS 中的 `power_spectra/sample_spacing_inverse_A` 是倒空间标定，单位为 Å⁻¹/像素。没有 CS 时，请填写真实的倒空间采样间隔；MRC 头部的实空间像素大小不会被当作这个数值。
3. 使用“设置原点”确认零频中心。谱图保持 1:1 等比例，滚轮缩放，浏览工具用于平移。“反射区域”放大当前参数指定的弧峰区，“全图”返回完整谱图。
4. 使用“加峰”在反射位置点选。可开启局部最高像素吸附，也可以拖动已有峰标记。峰表显示原始坐标、空间频率和特征间距。
5. 在峰表中选择两个峰，查看谱中心到这两个峰的向量夹角；图上同步标注。
6. 若要进行成对弧峰拟合，在“弧峰分析”中检查信号环带、两个背景带和左右角窗口，选择“局部峰拟合”“弧段强度重心”或“最高像素”，再点击“运行分析”。原始曲线和平滑曲线可对照查看。左侧参数可滚动，中央与右侧分隔线可拖动调整。
7. 保存项目 JSON，或导出 PNG/SVG 标注图、CSV 数值。项目记录源文件路径和测量设置，重新打开时仍需要原始文件。

## 数据与角度约定

- 源文件只读；导出文件单独保存。
- 图像坐标从 0 开始：x 向右，y 向下。频率分量 f_z 以上方为正。
- 空间频率采用 cycles/Å：`f = 像素偏移 × 倒空间采样间隔`；特征间距 `d = 1 / |f|`。
- 测量的是反射向量之间的夹角；软件不会将其自动命名为 helical twist 或内外片层夹角。
- 只改变显示对比度不会改变参与测量的原始强度。
- 功率谱不含原始相位；软件不从峰对直接判断绝对手性。

## 三种弧峰测法

- **局部峰位拟合**：将环带信号径向累加为角向曲线，扣除背景、做可设置宽度的高斯平滑，然后在局部峰顶附近拟合二次曲线。
- **弧段强度重心**：计算指定角窗口内的强度加权平均方向。
- **原始最高像素**：在选定二维反射区域内取最高强度像素。

它们是不同的估计量。特别是宽弧、不对称弧或有背景时，不应在不同类别之间混用测法。显示结果的数位不表示已经获得相同大小的统计误差。

## 从源代码运行

在项目根目录使用 PowerShell 和 Python 3.12：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

开发验证与 Windows 打包：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:QT_QPA_PLATFORM = 'offscreen'
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:QT_QPA_PLATFORM
.\build_windows.ps1
```

测试使用合成信号和临时文件，不需要实验数据。打包结果位于 `dist\PowerSpectrumAnalyzer`，发布时应保留整个文件夹。`requirements-lock.txt` 记录已有构建环境的版本，可用于比对依赖。

依赖采用 PySide6 Essentials、PyQtGraph、NumPy、SciPy、mrcfile、Matplotlib 和 Pillow。本程序没有复制 PyHI 中未明确许可的源代码；数值流程由本项目实现。

异常日志写入 `%LOCALAPPDATA%\APSPeakAnalyzer\app.log`。

开发方法来源、数值验证范围与打包说明见 `IMPLEMENTATION_NOTES.md`。
